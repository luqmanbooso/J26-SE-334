import re
import time
from typing import Dict, Any, Optional, Set
from core.base import BaseStressor, injection
from core.adb_client import ADBClient
from core.event_logger import EventLogger

class ContextStressor(BaseStressor):
    """Controls environment context: display orientation, dark mode theme, locale, font scale, brightness, and GPS."""

    _LOCALE_TAG = re.compile(r"^[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})*$")

    def __init__(self, adb: ADBClient, logger: EventLogger):
        super().__init__(adb, logger, category="ENVIRONMENT_CONTEXT")
        self._original_device_locale: Optional[str] = None
        self._app_locale_packages: Set[str] = set()
        # A physical phone is somebody's own: revert() puts back what it had before C1 changed it.
        # Emulators keep the fixed nominal reset, so every experiment starts from the same baseline.
        self._originals: Dict[str, str] = {}

    def _remember(self, *names: str) -> None:
        """Saves the phone's own value of each system setting before C1 first changes it."""
        missing = [n for n in names if n not in self._originals]
        if not missing or not self._is_physical():
            return
        cmds = ["cmd uimode night" if n == "night" else f"settings get system {n}" for n in missing]
        lines = [ln.strip() for ln in (self.adb.run_shell("; ".join(cmds)) or "").splitlines() if ln.strip()]
        if len(lines) == len(missing):
            self._originals.update({n: ln.split(":", 1)[-1].strip() for n, ln in zip(missing, lines)})

    def _restore_originals(self) -> None:
        # Brightness before its mode: writing the level can switch automatic brightness off.
        for name in ("user_rotation", "accelerometer_rotation", "night", "font_scale",
                     "screen_brightness", "screen_brightness_mode"):
            if name not in self._originals:
                continue
            value = self._originals[name]
            if name == "night":
                self.adb.run_shell(f"cmd uimode night {value}")
            elif value == "null":
                self.adb.run_shell(f"settings delete system {name}")
            else:
                self.adb.run_shell(f"settings put system {name} {value}")
        self._ensure_font_scale(self._originals.get("font_scale", ""))
        self._originals.clear()

    def _record_setting(self, category: str, action: str, params: Dict[str, Any], output: Any, key: str) -> bool:
        """Logs a settings change as FAILED when the device refused it."""
        error = self.rejection(output)
        if error:
            self.current_state.pop(key, None)
            params = {**params, "error": error}
        self.logger.record(category, action, params, status="FAILED" if error else "APPLIED")
        return error is None

    def apply(self, **kwargs) -> bool:
        """Applies environment context settings."""
        if "orientation" in kwargs:
            self.set_orientation(kwargs["orientation"])
        if "dark_mode" in kwargs:
            self.set_dark_mode(kwargs["dark_mode"])
        if "font_scale" in kwargs:
            self.set_font_scale(kwargs["font_scale"])
        if "locale" in kwargs:
            self.set_locale(kwargs["locale"], kwargs.get("package_name"))
        if "brightness" in kwargs:
            self.set_brightness(int(kwargs["brightness"]))
        if "gps" in kwargs:
            lat, lon = kwargs["gps"]
            self.set_gps_location(lat, lon)
        return True

    @injection
    def set_orientation(self, mode: Any = "portrait") -> bool:
        """Modes: 'portrait' (0), 'landscape' (1), 'reverse_landscape' (3), or ints 0, 1, 3."""
        if str(mode).strip() in ("1", "landscape"):
            rot_val = "1"
            clean_mode = "landscape"
        elif str(mode).strip() in ("3", "reverse_landscape"):
            rot_val = "3"
            clean_mode = "reverse_landscape"
        else:
            rot_val = "0"
            clean_mode = "portrait"
        self.current_state["orientation"] = clean_mode
        # Grant shell permission to mutate system settings on physical hardware
        self.adb.run_shell("appops set com.android.shell WRITE_SETTINGS allow")
        self._remember("accelerometer_rotation", "user_rotation")
        self.adb.run_shell("settings put system accelerometer_rotation 0")
        out = self.adb.run_shell(f"settings put system user_rotation {rot_val}")
        return self._record_setting("CONTEXT_ORIENTATION", "ORIENTATION_CHANGED",
                                    {"mode": clean_mode, "rotation_val": rot_val}, out, "orientation")

    @injection
    def set_dark_mode(self, enabled: bool = True) -> bool:
        """Toggles Android system night mode (Dark Theme)."""
        val = "yes" if enabled else "no"
        self.current_state["dark_mode"] = enabled
        self._remember("night")
        out = self.adb.run_shell(f"cmd uimode night {val}")
        return self._record_setting("CONTEXT_THEME", "DARK_MODE_TOGGLED", {"dark_mode": enabled}, out, "dark_mode")

    @injection
    def set_font_scale(self, scale: float = 1.3) -> bool:
        """Sets system accessibility font scale to test dynamic layout collisions and truncation."""
        self.current_state["font_scale"] = scale
        self._remember("font_scale")
        out = self.adb.run_shell(f"settings put system font_scale {scale}")
        return self._record_setting("CONTEXT_DISPLAY", "FONT_SCALE_CHANGED", {"font_scale": scale}, out, "font_scale")

    @injection
    def set_locale(self, locale: str = "ar-EG", package_name: Optional[str] = None) -> bool:
        """Switches language/region to a BCP 47 tag (e.g. 'ar-EG' for RTL, 'de-DE' for long strings).

        With package_name, sets that app's locale (`cmd locale set-app-locales`, Android 13+).
        Without it, sets the device locale (`cmd locale set-device-locale`, Android 16+).
        Neither needs root. The result is read back from the device; returns True on success.
        """
        tag = str(locale or "").strip().replace("_", "-")
        params: Dict[str, Any] = {"locale": tag, "scope": "app" if package_name else "device"}
        if package_name:
            params["package"] = package_name
        if not self._LOCALE_TAG.match(tag):
            params["error"] = "invalid BCP 47 language tag"
            self.logger.record("CONTEXT_LOCALE", "LOCALE_CHANGED", params, status="FAILED")
            return False

        if self.adb.is_simulated:
            self.current_state["locale"] = tag
            self.logger.record("CONTEXT_LOCALE", "LOCALE_CHANGED", params)
            return True

        if package_name:
            self.adb.run_shell(f"cmd locale set-app-locales {package_name} --locales {tag}")
            readback = self.adb.run_shell(f"cmd locale get-app-locales {package_name}")
            ok = f"[{tag}]".lower() in readback.lower() or f"[{tag},".lower() in readback.lower()
            if ok:
                self._app_locale_packages.add(package_name)
        else:
            if self._original_device_locale is None:
                current = self.adb.run_shell("cmd locale get-device-locale").strip()
                if self._LOCALE_TAG.match(current):
                    self._original_device_locale = current
            font_before = self.adb.run_shell("settings get system font_scale").strip()
            self.adb.run_shell(f"cmd locale set-device-locale {tag}")
            readback = self.adb.run_shell("cmd locale get-device-locale").strip()
            self._ensure_font_scale(font_before)
            ok = readback.lower() == tag.lower()
            if not ok:
                params["hint"] = "device-wide locale needs Android 16+; pass package_name to set one app's locale (Android 13+)"
        params["readback"] = readback[:120]
        if ok:
            self.current_state["locale"] = tag
            self.is_active = True
        self.logger.record("CONTEXT_LOCALE", "LOCALE_CHANGED", params, status="APPLIED" if ok else "FAILED")
        return ok

    def _ensure_font_scale(self, value: str, attempts: int = 3) -> None:
        """A device-locale change pushes the whole cached Configuration, so a font_scale written
        just before it can be overwritten with the stale value (seen on Android 16). Re-apply
        until the setting reads back as intended."""
        if not value or value == "null" or getattr(self.adb, "is_simulated", True):
            return
        for _ in range(attempts):
            time.sleep(0.4)
            if self.adb.run_shell("settings get system font_scale").strip() == value:
                return
            self.adb.run_shell(f"settings put system font_scale {value}")

    def revert_locale(self) -> None:
        """Restores the original device locale and clears per-app locale overrides set by C1."""
        if self.adb.is_simulated:
            self.current_state.pop("locale", None)
            return
        if self._original_device_locale:
            self.adb.run_shell(f"cmd locale set-device-locale {self._original_device_locale}")
            self._original_device_locale = None
        for pkg in sorted(self._app_locale_packages):
            self.adb.run_shell(f"cmd locale set-app-locales {pkg}")
        self._app_locale_packages.clear()
        self.current_state.pop("locale", None)

    @injection
    def set_brightness(self, level: int = 20) -> bool:
        """Sets display brightness (0-255) via ADB settings."""
        clamped = max(0, min(255, int(level)))
        self.current_state["brightness"] = clamped
        self.adb.run_shell("appops set com.android.shell WRITE_SETTINGS allow")
        self._remember("screen_brightness", "screen_brightness_mode")
        self.adb.run_shell("settings put system screen_brightness_mode 0")
        out = self.adb.run_shell(f"settings put system screen_brightness {clamped}")
        return self._record_setting("CONTEXT_DISPLAY", "BRIGHTNESS_CHANGED", {"brightness": clamped}, out, "brightness")

    @injection
    def set_gps_location(self, latitude: float, longitude: float) -> bool:
        """Sets mock GPS coordinates on an emulator via geo fix. A phone needs a mock-location app, so
        there it is recorded as FAILED and returns False."""
        is_emu = bool(self.adb.device_id and ADBClient.is_emulator_serial(self.adb.device_id))
        meta = {"lat": latitude, "lon": longitude}
        if is_emu or self.adb.is_simulated:
            self.current_state["gps"] = {"lat": latitude, "lon": longitude}
            self.adb.run_emulator_cmd(f"geo fix {longitude} {latitude}")
            self.logger.record("CONTEXT_LOCATION", "GPS_COORDINATES_SHIFTED", meta)
            return True
        meta["error"] = "GPS spoofing needs an emulator; a phone requires a mock-location app"
        self.logger.record("CONTEXT_LOCATION", "GPS_COORDINATES_SHIFTED", meta, status="FAILED")
        return False

    @injection
    def revert(self) -> bool:
        """Restores a phone's own settings, or the standard defaults on an emulator."""
        self.adb.run_shell("appops set com.android.shell WRITE_SETTINGS allow")
        # Locale first: changing it rewrites the configuration and could undo the font reset below.
        self.revert_locale()
        if self._is_physical():
            self._restore_originals()
        else:
            self.adb.run_shell("settings put system user_rotation 0")
            self.adb.run_shell("settings put system accelerometer_rotation 1")
            self.adb.run_shell("cmd uimode night no")
            self.adb.run_shell("settings put system font_scale 1.0")
            self.adb.run_shell("settings put system screen_brightness_mode 1")
            self.adb.run_shell("settings put system screen_brightness 128")
            self._ensure_font_scale("1.0")
        self.is_active = False
        self.current_state.clear()
        self.logger.record("CONTEXT", "CONTEXT_RESET_DEFAULTS", {})
        return True

    def reset(self) -> None:
        """Alias for revert() for backwards compatibility."""
        self.revert()
