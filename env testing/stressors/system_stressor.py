import math
import re
import threading
import time
from typing import Optional, Dict, Any, List
from core.base import BaseStressor, injection
from core.adb_client import ADBClient
from core.event_logger import EventLogger

class SystemStressor(BaseStressor):
    """Injects device hardware stress: CPU starvation, RAM/LMK memory pressure, Disk I/O, battery, and thermal throttling."""

    # Device-side helpers live in /data/local/tmp (writable by the adb shell user without root).
    CPU_SENTINEL = "/data/local/tmp/heart_cpu_on"
    CPU_WORKER = "/data/local/tmp/heart_cpu_worker.sh"
    RAM_HOLDER = "/data/local/tmp/heart_ram_holder.sh"
    # Hard safety TTL so device workers can never outlive a crashed host. get_state()
    # clears the matching state once it passes, so C1 never reports stress that stopped.
    DEFAULT_STRESS_TTL_SEC = 3600
    RAM_CHUNK_MB = 64
    RAM_SAFETY_FLOOR_MB = 200   # never push MemAvailable below this (keeps system_server alive)
    # Lifetime marker for RAM holders; distinctive so revert can kill exactly these sleeps.
    RAM_HOLD_SLEEP = "3599.7"
    VALID_TRIM_LEVELS = (
        "HIDDEN", "RUNNING_MODERATE", "BACKGROUND", "RUNNING_LOW",
        "MODERATE", "RUNNING_CRITICAL", "COMPLETE",
    )

    def __init__(self, adb: ADBClient, logger: EventLogger):
        super().__init__(adb, logger, category="DEVICE_SYSTEM")
        self.cpu_stress_pids: List[str] = []
        self._cpu_worker_threads: List[threading.Thread] = []
        self._stop_cpu_flag = threading.Event()
        self._cached_cores: Optional[int] = None
        self.io_stress_file = "/data/local/tmp/heart_io_stress"
        self._scripts_installed = False
        self._ram_generation = 0  # bumped on every RAM change; a stale top-up thread stops

    def apply(self, **kwargs) -> bool:
        """Applies compound system stress from parameters."""
        cpu = kwargs.get("cpu_pct")
        ram = kwargs.get("ram_pct")
        thermal = kwargs.get("thermal_state")
        battery = kwargs.get("battery_level")

        if cpu is not None:
            self.set_cpu_load(cpu)
        if ram is not None:
            self.set_ram_pressure(ram, kwargs.get("target_package"))
        if thermal is not None:
            self.set_thermal_state(thermal)
        if battery is not None:
            self.set_battery(battery, unplugged=kwargs.get("unplugged", True))
        return True

    @staticmethod
    def _kill_matching(*patterns: str) -> str:
        """Shell snippet that SIGKILLs processes whose command line matches each pattern.

        Uses `kill $(pgrep -f ...)`, not `pkill -f`: toybox 0.8.12 `pkill -f` (Android 16)
        kills the calling shell even when nothing matches, which aborts the rest of a
        one-off `adb shell` command. Each pattern brackets its first letter so pgrep
        cannot match the shell running this snippet.
        """
        return " ".join(
            f"for p in $(pgrep -f '{pat}'); do kill -9 $p 2>/dev/null; done;" for pat in patterns
        )

    def _install_device_scripts(self) -> None:
        """Writes the CPU worker and RAM holder shell scripts to the device once per session."""
        if self._scripts_installed or self.adb.is_simulated:
            return
        # Every spinner polls the sentinel itself, so removing it stops all load even if a
        # worker is killed mid-cycle (a nested `timeout` orphaned that way never fires).
        cpu_lines = [
            "#!/system/bin/sh",
            "# HEART C1 CPU worker. $1=busy seconds per 100 ms cycle (0 = spin a full core), $2=idle seconds.",
            f"S={self.CPU_SENTINEL}",
            'if [ "$1" = "0" ]; then',
            "  while [ -f $S ]; do :; done",
            "else",
            "  while [ -f $S ]; do",
            "    ( while [ -f $S ]; do :; done ) &",
            "    P=$!; sleep $1; kill -9 $P 2>/dev/null; wait $P 2>/dev/null; sleep $2",
            "  done",
            "fi",
        ]
        ram_lines = [
            "#!/system/bin/sh",
            "# HEART C1 RAM holder. dd fills a $1 MiB buffer with incompressible data, then blocks",
            "# writing to a sleep that never reads, which keeps the buffer resident until killed.",
            f"dd if=/dev/urandom bs=$1M count=1 2>/dev/null | sleep {self.RAM_HOLD_SLEEP}",
        ]
        for path, lines in ((self.CPU_WORKER, cpu_lines), (self.RAM_HOLDER, ram_lines)):
            quoted = " ".join("'" + ln.replace("'", "'\\''") + "'" for ln in lines)
            self.adb.run_shell(f"printf '%s\\n' {quoted} > {path}; chmod 755 {path}")
        self._scripts_installed = True

    def get_state(self) -> Dict[str, Any]:
        """Returns current state, first dropping CPU/RAM stress whose device-side TTL has elapsed."""
        now = time.time()
        for key, fields in (("cpu_expires_at", ("cpu_pct", "cpu_workers")),
                            ("ram_expires_at", ("ram_pct", "ram_held_mb"))):
            exp = self.current_state.get(key)
            if exp is not None and now >= exp:
                for f in fields + (key,):
                    self.current_state.pop(f, None)
                self.logger.record("SYSTEM", "STRESS_TTL_EXPIRED", {"expired": key.replace("_expires_at", "")})
        self.is_active = bool(self.current_state)
        return super().get_state()

    def _cpu_cores(self) -> int:
        if self._cached_cores is None:
            try:
                # Plain `nproc` can leave out cores the vendor has parked (6 of 8 on a Xiaomi phone), so
                # an 85% target reached only 71% of the device; the load is a share of all cores.
                core_out = self.adb.run_shell("nproc --all 2>/dev/null || nproc").strip()
                self._cached_cores = int(core_out) if core_out.isdigit() and int(core_out) > 0 else 4
            except Exception:
                self._cached_cores = 4
        return self._cached_cores

    @staticmethod
    def plan_cpu_workers(cores: int, target_pct: int) -> Dict[str, Any]:
        """Splits a whole-device CPU target into full spinners plus one duty-cycled worker.

        e.g. 85% of 4 cores = 3.4 cores -> 3 spinning workers + 1 worker busy 40 ms of every 100 ms.
        """
        demand = cores * max(0, min(100, target_pct)) / 100.0
        full = int(math.floor(demand))
        frac = round(demand - full, 2)
        if full >= cores:
            full, frac = cores, 0.0
        return {"full_workers": full, "duty_fraction": frac, "cores": cores}

    @injection
    def set_cpu_load(self, target_pct: int = 85, duration_sec: Optional[float] = None) -> None:
        """Adds a CPU load of target_pct (10-98%) of the whole device until cleared, or clears it when <= 0.

        The load comes on top of whatever the device is already doing, so total utilisation is
        higher than target_pct on a busy device. Background load is not subtracted: a short burst
        at injection time would leave the device under-stressed once it ended.

        Workers run at nice 19 so system_server, surfaceflinger and adbd still get scheduled.
        They stop when revert/clear removes the sentinel file, or after duration_sec
        (default DEFAULT_STRESS_TTL_SEC) as a safety net.
        """
        self.revert_cpu()
        if target_pct <= 0:
            self.is_active = bool(self.current_state)
            self.logger.record("SYSTEM_CPU", "CPU_LOAD_CLEARED", {"target_cpu_pct": 0})
            return
        target_pct = max(10, min(98, int(target_pct)))
        ttl = float(duration_sec) if duration_sec else float(self.DEFAULT_STRESS_TTL_SEC)
        self.current_state["cpu_pct"] = target_pct
        self.current_state["cpu_expires_at"] = time.time() + ttl
        self.is_active = True
        plan: Dict[str, Any] = {}

        if not self.adb.is_simulated:
            self._install_device_scripts()
            plan = self.plan_cpu_workers(self._cpu_cores(), target_pct)
            ttl_s = int(math.ceil(ttl))
            # Give any worker that survived revert_cpu's pkill time to see the sentinel gone.
            launch = ["sleep 0.3", f"touch {self.CPU_SENTINEL}"]
            for _ in range(plan["full_workers"]):
                launch.append(f"(nice -n 19 timeout {ttl_s} sh {self.CPU_WORKER} 0 >/dev/null 2>&1 </dev/null &)")
            if plan["duty_fraction"] >= 0.05:
                busy = round(0.1 * plan["duty_fraction"], 3)
                idle = round(0.1 - busy, 3)
                launch.append(f"(nice -n 19 timeout {ttl_s} sh {self.CPU_WORKER} {busy} {idle} >/dev/null 2>&1 </dev/null &)")
            self.adb.run_shell("; ".join(launch))
            self.current_state["cpu_workers"] = plan
        else:
            self.adb.simulated_state["cpu_stress_active"] = True
            # Simulation only: a host thread stands in for device load so offline runs still
            # show CPU activity. On a real device the load is generated on the device itself.
            self._stop_cpu_flag.clear()
            stop_ev = self._stop_cpu_flag

            def _cpu_burner():
                active_ratio = min(0.7, target_pct / 100.0)
                cycle = 0.05
                sleep_sec = cycle * (1.0 - active_ratio) + 0.005
                while not stop_ev.is_set():
                    t_end = time.time() + (cycle * active_ratio)
                    while time.time() < t_end and not stop_ev.is_set():
                        _ = 3.14159 * 2.71828
                    if stop_ev.wait(timeout=sleep_sec):
                        break

            t = threading.Thread(target=_cpu_burner, daemon=True)
            t.start()
            self._cpu_worker_threads.append(t)

        self.logger.record("SYSTEM_CPU", "CPU_LOAD_INJECTED", {
            "target_cpu_pct": target_pct, "ttl_sec": ttl, **({"plan": plan} if plan else {}),
        })

    def revert_cpu(self) -> None:
        """Terminates active CPU workers (device sentinel + kill, host simulation threads)."""
        self._stop_cpu_flag.set()
        for t in self._cpu_worker_threads:
            if t.is_alive():
                t.join(timeout=0.5)
        self._cpu_worker_threads.clear()

        if self.cpu_stress_pids:
            for pid in self.cpu_stress_pids:
                try:
                    self.adb.run_shell(f"kill -9 {pid}")
                except Exception:
                    pass
            self.cpu_stress_pids.clear()

        if not self.adb.is_simulated:
            try:
                self.adb.run_shell(self._KILL_CPU)
            except Exception:
                pass
        else:
            self.adb.simulated_state["cpu_stress_active"] = False

        for key in ("cpu_pct", "cpu_expires_at", "cpu_workers"):
            self.current_state.pop(key, None)

    @classmethod
    def normalize_trim_level(cls, level: Optional[str]) -> Optional[str]:
        """Maps 'TRIM_MEMORY_RUNNING_LOW' / 'running_low' to the bare level `am send-trim-memory` accepts."""
        if not level:
            return None
        clean = str(level).strip().upper()
        if clean.startswith("TRIM_MEMORY_"):
            clean = clean[len("TRIM_MEMORY_"):]
        return clean if clean in cls.VALID_TRIM_LEVELS else None

    def _read_meminfo_kb(self) -> Dict[str, int]:
        out = self.adb.run_shell("grep -E '^(MemTotal|MemAvailable):' /proc/meminfo")
        vals = {}
        for name in ("MemTotal", "MemAvailable"):
            m = re.search(rf"{name}:\s+(\d+)", out or "")
            if m:
                vals[name] = int(m.group(1))
        return vals

    def revert_ram(self) -> None:
        """Releases memory held by RAM pressure holders."""
        self._ram_generation += 1
        if not self.adb.is_simulated:
            try:
                self.adb.run_shell(self._KILL_RAM)
            except Exception:
                pass
        for key in ("ram_pct", "ram_held_mb", "ram_expires_at", "ram_used_pct_reached"):
            self.current_state.pop(key, None)

    RAM_TOPUP_ROUNDS = 5
    RAM_TOPUP_SETTLE_SEC = 2.0
    RAM_HOLD_CHECK_SEC = 5.0   # afterwards: how often the pressure is checked and topped up again

    def _launch_ram_holders(self, chunks: int) -> None:
        if chunks > 0:
            self.adb.run_shell(" ".join(
                f"(sh {self.RAM_HOLDER} {self.RAM_CHUNK_MB} >/dev/null 2>&1 </dev/null &);" for _ in range(chunks)))

    def _ram_deficit_chunks(self, mem: Dict[str, int], pressure_pct: int) -> int:
        target_avail_kb = mem["MemTotal"] * (100 - pressure_pct) / 100.0
        floor_kb = self.RAM_SAFETY_FLOOR_MB * 1024
        alloc_kb = max(0.0, min(mem["MemAvailable"] - target_avail_kb, mem["MemAvailable"] - floor_kb))
        return int(alloc_kb // (self.RAM_CHUNK_MB * 1024))

    def _ram_topup(self, generation: int, pressure_pct: int) -> None:
        """Closed loop: the kernel answers the first allocation partly by swapping other memory out,
        so MemAvailable falls less than C1 allocated. Re-read and top up until the target (or the
        safety floor) is reached. Then hold it: Android keeps freeing memory by killing and
        compressing apps, which let an 85% target drift to about 81%. Stops as soon as the RAM
        stress is changed, cleared or expires."""
        for _ in range(self.RAM_TOPUP_ROUNDS):
            time.sleep(self.RAM_TOPUP_SETTLE_SEC)
            if generation != self._ram_generation:
                return
            mem = self._read_meminfo_kb()
            if "MemTotal" not in mem or "MemAvailable" not in mem:
                return
            chunks = self._ram_deficit_chunks(mem, pressure_pct)
            if chunks <= 0 or generation != self._ram_generation:
                break
            self._launch_ram_holders(chunks)
            self.current_state["ram_held_mb"] = self.current_state.get("ram_held_mb", 0) + chunks * self.RAM_CHUNK_MB
        else:
            mem = self._read_meminfo_kb()
        if generation == self._ram_generation and "MemTotal" in mem:
            self.current_state["ram_used_pct_reached"] = round(100.0 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 1)
        while True:
            time.sleep(self.RAM_HOLD_CHECK_SEC)
            if generation != self._ram_generation or time.time() >= self.current_state.get("ram_expires_at", 0):
                return
            mem = self._read_meminfo_kb()
            if "MemTotal" not in mem or "MemAvailable" not in mem:
                continue
            chunks = self._ram_deficit_chunks(mem, pressure_pct)
            if chunks > 0 and generation == self._ram_generation:
                self._launch_ram_holders(chunks)
                self.current_state["ram_held_mb"] = self.current_state.get("ram_held_mb", 0) + chunks * self.RAM_CHUNK_MB

    @injection
    def set_ram_pressure(self, pressure_pct: int = 80, target_package: Optional[str] = None,
                         trim_level: Optional[str] = None, duration_sec: Optional[float] = None) -> None:
        """Drives device memory use to pressure_pct of MemTotal and sends the matching trim-memory signal.

        Memory is really allocated on the device: 64 MiB holders of incompressible data
        (so zram cannot shrink them), sized so MemAvailable falls to (100 - pct)% of
        MemTotal but never below RAM_SAFETY_FLOOR_MB. 0 releases it.
        """
        self.revert_ram()
        pressure_pct = max(0, min(100, int(pressure_pct)))
        target = target_package or "com.android.settings"
        if pressure_pct <= 0:
            self.is_active = bool(self.current_state)
            self.logger.record("SYSTEM_RAM", "RAM_PRESSURE_CLEARED", {"ram_pct": 0})
            return

        level = self.normalize_trim_level(trim_level)
        if level is None:
            if pressure_pct >= 85:
                level = "RUNNING_CRITICAL"
            elif pressure_pct >= 60:
                level = "RUNNING_LOW"
            else:
                level = "RUNNING_MODERATE"

        ttl = float(duration_sec) if duration_sec else float(self.DEFAULT_STRESS_TTL_SEC)
        self.current_state["ram_pct"] = pressure_pct
        self.current_state["ram_expires_at"] = time.time() + ttl
        self.is_active = True
        params: Dict[str, Any] = {"ram_pct": pressure_pct, "trim_level": level, "target_package": target}

        if not self.adb.is_simulated:
            self._install_device_scripts()
            mem = self._read_meminfo_kb()
            held_mb = 0
            if "MemTotal" in mem and "MemAvailable" in mem:
                chunks = self._ram_deficit_chunks(mem, pressure_pct)
                self._launch_ram_holders(chunks)
                held_mb = chunks * self.RAM_CHUNK_MB
                threading.Thread(target=self._ram_topup, args=(self._ram_generation, pressure_pct),
                                 daemon=True, name="c1-ram-topup").start()
                params.update({
                    "mem_total_mb": mem["MemTotal"] // 1024,
                    "mem_available_before_mb": mem["MemAvailable"] // 1024,
                    "allocated_mb": held_mb,
                })
            else:
                params["allocation_note"] = "meminfo_unreadable_trim_signal_only"
            self.current_state["ram_held_mb"] = held_mb
            # Trim-memory signal tells the target app the system is under pressure (non-blocking).
            threading.Thread(target=self.adb.run_shell, args=(f"am send-trim-memory {target} {level}",), daemon=True).start()
        else:
            self.adb.simulated_state["ram_pct"] = pressure_pct

        self.logger.record("SYSTEM_RAM", "LMK_MEMORY_PRESSURE", params)

    @injection
    def inject_memory_pressure(self, trim_level: str = "RUNNING_LOW", target_package: Optional[str] = None) -> None:
        """Broadcasts an Android trim-memory signal to one app (no allocation)."""
        target = target_package or "com.android.settings"
        level = self.normalize_trim_level(trim_level)
        if level is None:
            self.logger.record("SYSTEM_RAM", "LMK_TRIM_BROADCAST", {
                "trim_level": trim_level, "target_package": target,
                "error": f"unknown trim level; use one of {', '.join(self.VALID_TRIM_LEVELS)}",
            }, status="FAILED")
            return
        threading.Thread(target=self.adb.run_shell, args=(f"am send-trim-memory {target} {level}",), daemon=True).start()
        self.logger.record("SYSTEM_RAM", "LMK_TRIM_BROADCAST", {
            "trim_level": level,
            "target_package": target
        })

    @injection
    def inject_disk_io_bottleneck(self, duration_mb: int = 30) -> None:
        """Saturates storage I/O by writing duration_mb MiB with fsync in the background (non-blocking)."""
        mb = max(1, int(duration_mb))
        cmd = (f"(dd if=/dev/zero of={self.io_stress_file} bs=1M count={mb} conv=fsync 2>/dev/null; "
               f"rm -f {self.io_stress_file}) >/dev/null 2>&1 </dev/null &")
        self.adb.run_shell(cmd)
        self.logger.record("SYSTEM_IO", "DISK_IO_BOTTLENECK", {"bytes_mb": mb})

    @injection
    def set_battery(self, level: int = 5, unplugged: bool = True) -> None:
        """Forces simulated battery level and charging state on live hardware or AVD."""
        self.current_state["battery_level"] = level
        self.current_state["battery_unplugged"] = unplugged

        if not self.adb.is_simulated:
            is_emu = bool(self.adb.device_id and ADBClient.is_emulator_serial(self.adb.device_id))
            safe_level = max(3, level) if not is_emu else max(2, level)
            if unplugged:
                self.adb.run_shell(f"dumpsys battery unplug; dumpsys battery set status 3; dumpsys battery set level {safe_level}")
            else:
                self.adb.run_shell(f"dumpsys battery reset; dumpsys battery set level {safe_level}")
        else:
            self.adb.simulated_state["battery_level"] = level
            self.adb.simulated_state["battery_unplugged"] = unplugged

        self.logger.record("SYSTEM_POWER", "BATTERY_PRESSURE", {"level": level, "unplugged": unplugged})

    @injection
    def set_thermal_state(self, state: Any = "Warn") -> None:
        """Triggers thermal throttling profiles: 'Normal' (35°C), 'Warn' (55°C), 'Critical' (80°C)."""
        temp_map = {
            "Nominal": 30.0,
            "Normal": 32.0,
            "Fair": 45.0,
            "Moderate": 50.0,
            "Warn": 55.0,
            "Serious": 65.0,
            "Severe": 65.0,
            "Critical": 80.0
        }
        thermal_code_map = {
            "Nominal": 0,
            "Normal": 0,
            "Fair": 1,
            "Moderate": 2,
            "Warn": 2,
            "Serious": 3,
            "Severe": 3,
            "Critical": 4
        }
        int_to_str = {0: "Normal", 1: "Fair", 2: "Moderate", 3: "Serious", 4: "Critical"}
        if isinstance(state, (int, float)):
            state = int_to_str.get(int(state), "Warn")

        temp_c = temp_map.get(str(state), 55.0)
        raw_temp = int(temp_c * 10)
        th_code = thermal_code_map.get(str(state), 2)

        self.current_state["thermal_state"] = state
        if not self.adb.is_simulated:
            # Keep battery temp <= 55.0C on both hardware and API 36 AVDs to avoid OS thermalshutdown poweroff
            safe_temp_c = min(55.0, temp_c)
            extra = "; dumpsys battery set status 3" if str(state) not in ("Nominal", "Normal") else ""
            self.adb.run_shell(f"dumpsys battery set temp {int(safe_temp_c * 10)}; cmd thermalservice override-status {th_code}{extra}")
        else:
            self.adb.simulated_state["battery_temp"] = raw_temp

        self.logger.record("SYSTEM_THERMAL", "THERMAL_THROTTLE_PROFILE", {
            "state": state,
            "simulated_temp_c": temp_c
        })

    @injection
    def revert(self) -> bool:
        """Restores device hardware to nominal operating conditions."""
        self.revert_cpu()
        self.revert_ram()
        if not self.adb.is_simulated:
            self.adb.run_shell(
                self._kill_matching('[h]eart_io_stress') + f" rm -f {self.io_stress_file}; "
                f"dumpsys battery reset; cmd thermalservice reset; true"
            )
        else:
            self.adb.simulated_state["cpu_stress_active"] = False
            self.adb.simulated_state["battery_level"] = 100
            self.adb.simulated_state["battery_unplugged"] = False
        self.is_active = False
        self.current_state.clear()
        self.logger.record("SYSTEM_HARDWARE", "SYSTEM_RESET_NOMINAL", {})
        return True

    @injection
    def reset_battery(self) -> None:
        """Resets battery state to nominal charging baseline."""
        self.adb.run_shell("dumpsys battery reset")
        self.current_state.pop("battery_level", None)
        self.current_state.pop("battery_unplugged", None)
        if self.adb.is_simulated:
            self.adb.simulated_state["battery_level"] = 100
            self.adb.simulated_state["battery_unplugged"] = False
        self.logger.record("SYSTEM_POWER", "BATTERY_RESET", {})

    def reset(self) -> None:
        """Alias for revert() for backwards compatibility."""
        self.revert()


SystemStressor._KILL_CPU = (
    "rm -f /data/local/tmp/heart_cpu_on; "
    + SystemStressor._kill_matching("[h]eart_cpu_worker", "[w]hile true", "[w]hile :; do :; done")
    + " true"
)
SystemStressor._KILL_RAM = (
    SystemStressor._kill_matching("[h]eart_ram_holder", "[d]d if=/dev/urandom bs=", "[s]leep 3599.7") + " true"
)
