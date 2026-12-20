import glob
import os
import shutil
import socket
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple


class LightweightAVDManager:
    """Manages fast, low-RAM, headless Android Emulator boot & recovery on any PC."""

    def __init__(self, avd_root: Optional[str] = None):
        self.avd_root = avd_root or os.path.expanduser("~/.android/avd")
        self.proc: Optional[subprocess.Popen] = None
        self.active_avd: Optional[str] = None
        self.last_profile: Dict = {}
        self.last_log_path: Optional[str] = None
        self._log_handle = None

    def compute_lightweight_profile(self, headless: bool = True) -> Dict:
        """Selects adaptive RAM/CPU/GPU budget so 8GB/16GB PCs stay smooth and responsive."""
        total_gb = 16.0
        free_gb = 4.0
        try:
            import psutil  # type: ignore

            vm = psutil.virtual_memory()
            total_gb = vm.total / (1024.0 ** 3)
            free_gb = vm.available / (1024.0 ** 3)
        except Exception:
            pass

        if total_gb <= 9.0 or free_gb < 3.0:
            ram_mb = 1536
        else:
            ram_mb = 2048

        cpu_count = os.cpu_count() or 4
        cores = min(4, max(2, cpu_count // 4))

        if headless:
            gpu = "auto-no-window"
        else:
            gpu = "auto"

        return {
            "ram_mb": ram_mb,
            "cores": cores,
            "gpu": gpu,
            "headless": bool(headless),
            "host_total_gb": round(total_gb, 1),
            "host_free_gb": round(free_gb, 1),
        }

    def list_avds(self, emu_bin: str) -> List[str]:
        try:
            res = subprocess.run([emu_bin, "-list-avds"], capture_output=True, text=True, timeout=6)
            return [ln.strip() for ln in res.stdout.splitlines() if ln.strip() and not ln.startswith("INFO")]
        except Exception:
            return []

    @staticmethod
    def pick_best_avd(avd_list: List[str]) -> Optional[str]:
        if not avd_list:
            return None
        for preferred in ("HEART_Light_AVD", "Medium_Phone_API_36.1", "Medium_Phone", "Pixel_9_Pro"):
            if preferred in avd_list:
                return preferred
        return avd_list[0]

    def optimize_booted_emulator(self, adb_bin: str, serial: str) -> bool:
        """Applies lightweight display resolution & zero-animation tuning to emulators ONLY."""
        s = str(serial or "")
        if not (s.startswith("emulator-") or s in ("127.0.0.1:5555", "localhost:5555")):
            return False
        time.sleep(1.0)
        already_sized = False
        try:
            chk = subprocess.run(
                [adb_bin, "-s", s, "shell", "wm", "size"],
                capture_output=True,
                text=True,
                timeout=2.5,
            )
            if chk.returncode == 0 and "Override size: 720x1600" in chk.stdout:
                already_sized = True
        except Exception:
            pass
        cmds = []
        if not already_sized:
            cmds.extend([
                ("wm", "size", "720x1600"),
                ("wm", "density", "280"),
            ])
        cmds.extend([
            ("settings", "put", "global", "window_animation_scale", "0"),
            ("settings", "put", "global", "transition_animation_scale", "0"),
            ("settings", "put", "global", "animator_duration_scale", "0"),
            ("settings", "put", "system", "screen_off_timeout", "2147483647"),
        ])
        wm_ok = already_sized
        for args in cmds:
            try:
                res = subprocess.run(
                    [adb_bin, "-s", s, "shell", *args],
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                )
                if args[:2] == ("wm", "size") and res.returncode == 0:
                    wm_ok = True
            except Exception:
                pass
        return wm_ok

    def has_healthy_emulator(self, adb_bin: str) -> Optional[str]:
        """Returns serial of an already-booted responsive emulator, or None."""
        try:
            res = subprocess.run([adb_bin, "devices"], capture_output=True, text=True, timeout=4)
            cands: List[str] = []
            for line in res.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "device":
                    if parts[0].startswith("emulator-") or parts[0] in ("127.0.0.1:5555", "localhost:5555"):
                        cands.append(parts[0])
            # Prefer canonical emulator-* serial over 127.0.0.1:5555 when both are present
            cands.sort(key=lambda s: (0 if s.startswith("emulator-") else 1, s))
            for serial in cands:
                chk = subprocess.run(
                    [adb_bin, "-s", serial, "shell", "getprop", "sys.boot_completed"],
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                )
                if chk.returncode == 0 and chk.stdout.strip() == "1":
                    return serial
        except Exception:
            pass
        return None

    @staticmethod
    def is_port_listening(port: int = 5555, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
        """Fast check whether an emulator ADB port is listening locally."""
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True
        except Exception:
            return False

    def ensure_adb_sees_emulator(self, adb_bin: str, port: int = 5555) -> Optional[str]:
        """Re-attaches an emulator listening on port 5555 that is missing from adb devices."""
        healthy = self.has_healthy_emulator(adb_bin)
        if healthy:
            return healthy
        if not self.is_port_listening(port):
            return None
        # Fast non-destructive connect first (does not drop USB phones)
        try:
            subprocess.run([adb_bin, "connect", f"127.0.0.1:{int(port)}"], capture_output=True, timeout=4)
            for _ in range(4):
                time.sleep(0.5)
                healthy = self.has_healthy_emulator(adb_bin)
                if healthy:
                    return healthy
        except Exception:
            pass
        # Fallback: restart ADB daemon and reconnect
        try:
            subprocess.run([adb_bin, "kill-server"], capture_output=True, timeout=5)
            time.sleep(0.3)
            subprocess.run([adb_bin, "start-server"], capture_output=True, timeout=6)
            subprocess.run([adb_bin, "connect", f"127.0.0.1:{int(port)}"], capture_output=True, timeout=4)
            for _ in range(4):
                time.sleep(0.5)
                healthy = self.has_healthy_emulator(adb_bin)
                if healthy:
                    return healthy
        except Exception:
            pass
        return None

    def kill_zombie_emulators(self, adb_bin: str) -> bool:
        """Kills orphaned qemu/emulator processes when no healthy booted emulator exists."""
        if self.has_healthy_emulator(adb_bin):
            return False
        killed = False
        if sys.platform == "win32":
            for img in (
                "qemu-system-x86_64-headless.exe",
                "qemu-system-x86_64.exe",
                "qemu-system-i386.exe",
                "emulator.exe",
                "netsimd.exe",
            ):
                try:
                    r = subprocess.run(["taskkill", "/F", "/IM", img], capture_output=True, text=True, timeout=5)
                    if r.returncode == 0:
                        killed = True
                except Exception:
                    pass
        else:
            for pat in ("qemu-system-x86_64", "qemu-system-i386"):
                try:
                    r = subprocess.run(["pkill", "-9", "-f", pat], capture_output=True, timeout=4)
                    if r.returncode == 0:
                        killed = True
                except Exception:
                    pass
        if killed:
            time.sleep(0.6)
            try:
                subprocess.run([adb_bin, "kill-server"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "start-server"], capture_output=True, timeout=6)
            except Exception:
                pass
        return killed

    def clean_avd_locks(self, target_avd: str, purge_snapshot: bool = False) -> None:
        """Removes stale QEMU lock files while preserving Quick Boot snapshot unless requested."""
        candidates = {target_avd, target_avd.split("_API_")[0]}
        for name in candidates:
            avd_dir = os.path.join(self.avd_root, f"{name}.avd")
            if not os.path.isdir(avd_dir):
                continue
            for lock_path in glob.glob(os.path.join(avd_dir, "*.lock")):
                try:
                    if os.path.isdir(lock_path):
                        shutil.rmtree(lock_path, ignore_errors=True)
                    elif os.path.isfile(lock_path):
                        os.remove(lock_path)
                except Exception:
                    pass
            if purge_snapshot:
                snap_boot = os.path.join(avd_dir, "snapshots", "default_boot")
                try:
                    if os.path.isdir(snap_boot):
                        shutil.rmtree(snap_boot, ignore_errors=True)
                except Exception:
                    pass

    def build_launch_cmd(
        self,
        emu_bin: str,
        target_avd: str,
        profile: Dict,
        cold_boot: bool = False,
        gpu_override: Optional[str] = None,
    ) -> List[str]:
        """Builds an ultra-lightweight headless Android Emulator launch command."""
        gpu_mode = gpu_override or profile.get("gpu", "auto")
        cmd = [
            emu_bin,
            "-avd",
            target_avd,
            "-memory",
            str(int(profile.get("ram_mb", 1536))),
            "-cores",
            str(int(profile.get("cores", 2))),
            "-gpu",
            str(gpu_mode),
            "-no-audio",
            "-no-boot-anim",
            "-no-metrics",
        ]
        if profile.get("headless", True):
            cmd.append("-no-window")
        if cold_boot:
            cmd.append("-no-snapshot-load")
        return cmd

    def _close_log(self) -> None:
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except Exception:
                pass
            self._log_handle = None

    def _hide_emulator_console_windows_async(self, duration_s: float = 12.0) -> None:
        """Hides any visible console/Windows Terminal windows spawned by emulator/netsimd/qemu on Windows."""
        if sys.platform != "win32":
            return
        import threading

        def _guard():
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
                target_classes = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}
                target_tokens = ("android\\sdk\\emulator", "netsimd", "qemu-system-x86_64")

                def _cb(hwnd, _lparam):
                    try:
                        if not user32.IsWindowVisible(hwnd):
                            return True
                        cls_buf = ctypes.create_unicode_buffer(128)
                        user32.GetClassNameW(hwnd, cls_buf, 128)
                        if cls_buf.value not in target_classes:
                            return True
                        title_buf = ctypes.create_unicode_buffer(512)
                        user32.GetWindowTextW(hwnd, title_buf, 512)
                        t = title_buf.value.lower()
                        if any(tok in t for tok in target_tokens):
                            user32.ShowWindow(hwnd, 0)  # SW_HIDE
                    except Exception:
                        pass
                    return True

                cb = enum_proc_t(_cb)
                deadline = time.time() + float(duration_s)
                while time.time() < deadline:
                    user32.EnumWindows(cb, 0)
                    time.sleep(0.15)
            except Exception:
                pass

        threading.Thread(target=_guard, daemon=True).start()

    def launch(
        self,
        emu_bin: str,
        adb_bin: str,
        target_avd: Optional[str] = None,
        log_path: Optional[str] = None,
        headless: bool = True,
        cold_boot: bool = False,
        gpu_override: Optional[str] = None,
    ) -> Tuple[Optional[subprocess.Popen], Optional[str], Dict]:
        """Cleans locks, builds adaptive profile, and launches lightweight AVD with logging."""
        avd_list = self.list_avds(emu_bin)
        chosen = target_avd or self.pick_best_avd(avd_list)
        profile = self.compute_lightweight_profile(headless=headless)
        if gpu_override:
            profile["gpu"] = gpu_override
        self.last_profile = dict(profile)
        if not chosen:
            return None, None, profile

        self.kill_zombie_emulators(adb_bin)
        self.clean_avd_locks(chosen, purge_snapshot=cold_boot)

        cmd = self.build_launch_cmd(
            emu_bin=emu_bin,
            target_avd=chosen,
            profile=profile,
            cold_boot=cold_boot,
            gpu_override=gpu_override,
        )

        self._close_log()
        stdout_target = subprocess.DEVNULL
        if log_path:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            self._log_handle = open(log_path, "w", encoding="utf-8", errors="replace")
            self._log_handle.write(f"[AVD CMD] {' '.join(cmd)}\n")
            self._log_handle.flush()
            stdout_target = self._log_handle
            self.last_log_path = log_path

        popen_kwargs: Dict = dict(
            stdin=subprocess.DEVNULL,
            stdout=stdout_target,
            stderr=subprocess.STDOUT,
        )
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
            si.wShowWindow = 0  # SW_HIDE
            popen_kwargs["startupinfo"] = si
        self.proc = subprocess.Popen(cmd, **popen_kwargs)
        self._hide_emulator_console_windows_async(duration_s=12.0)
        self.active_avd = chosen
        return self.proc, chosen, profile

    def stop(self, adb_bin: Optional[str] = None) -> None:
        """Cleanly terminates the headless AVD spawned by this manager."""
        if self.proc is not None and self.proc.poll() is None:
            if adb_bin:
                try:
                    subprocess.run([adb_bin, "emu", "kill"], capture_output=True, timeout=4)
                except Exception:
                    pass
            try:
                self.proc.wait(timeout=4)
            except Exception:
                try:
                    self.proc.terminate()
                    self.proc.wait(timeout=2)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
        self.proc = None
        self.active_avd = None
        self._close_log()
