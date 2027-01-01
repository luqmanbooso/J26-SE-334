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
    def set_orientation(self, mode: Any = "portrait") -> None:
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
        self.adb.run_shell("settings put system accelerometer_rotation 0")
        self.adb.run_shell(f"settings put system user_rotation {rot_val}")
        self.logger.record("CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", {"mode": clean_mode, "rotation_val": rot_val})

    @injection
    def set_dark_mode(self, enabled: bool = True) -> None:
        """Toggles Android system night mode (Dark Theme)."""
        val = "yes" if enabled else "no"
        self.current_state["dark_mode"] = enabled
        self.adb.run_shell(f"cmd uimode night {val}")
        self.logger.record("CONTEXT_THEME", "DARK_MODE_TOGGLED", {"dark_mode": enabled})

    @injection
    def set_font_scale(self, scale: float = 1.3) -> None:
        """Sets system accessibility font scale to test dynamic layout collisions and truncation."""
        self.current_state["font_scale"] = scale
        self.adb.run_shell(f"settings put system font_scale {scale}")
        self.logger.record("CONTEXT_DISPLAY", "FONT_SCALE_CHANGED", {"font_scale": scale})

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
    def set_brightness(self, level: int = 20) -> None:
        """Sets display brightness (0-255) via ADB settings."""
        clamped = max(0, min(255, int(level)))
        self.current_state["brightness"] = clamped
        self.adb.run_shell("appops set com.android.shell WRITE_SETTINGS allow")
        self.adb.run_shell("settings put system screen_brightness_mode 0")
        self.adb.run_shell(f"settings put system screen_brightness {clamped}")
        self.logger.record("CONTEXT_DISPLAY", "BRIGHTNESS_CHANGED", {"brightness": clamped})

    @injection
    def set_gps_location(self, latitude: float, longitude: float) -> None:
        """Sets mock GPS coordinates on emulator via geo fix (gracefully skipped on non-rooted USB hardware)."""
        self.current_state["gps"] = {"lat": latitude, "lon": longitude}
        is_emu = bool(self.adb.device_id and ADBClient.is_emulator_serial(self.adb.device_id))
        meta = {"lat": latitude, "lon": longitude}
        if is_emu or self.adb.is_simulated:
            self.adb.run_emulator_cmd(f"geo fix {longitude} {latitude}")
        else:
            meta["physical_note"] = "emulator_geo_fix_skipped_use_mock_location_app"
        self.logger.record("CONTEXT_LOCATION", "GPS_COORDINATES_SHIFTED", meta)

    @injection
    def revert(self) -> bool:
        """Restores context settings back to standard system defaults."""
        self.adb.run_shell("appops set com.android.shell WRITE_SETTINGS allow")
        # Locale first: changing it rewrites the configuration and could undo the font reset below.
        self.revert_locale()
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
