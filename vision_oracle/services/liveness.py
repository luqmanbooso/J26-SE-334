"""Is the app still answering right after an action? (FR3, frozen screens)

Asking Android to dump an app's activities needs the app's main thread, so a blocked app cannot
reply. On the OnePlus 3T a healthy demo app replied in about 0.2 s.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from PIL import Image

from vision_oracle.local_vision_oracle.freeze_detector import TemporalFreezeDetector

logger = logging.getLogger("vision_oracle.liveness")

ALIVE_CHECK_LIMIT_S = 3  # the check gives up here, so a blocked app does not hold C2 back for long
_PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+")


def check_frozen(device: Any, package: Optional[str], screenshot: Image.Image) -> Optional[Dict[str, Any]]:
    """Ask the app to answer; if it does not, see whether the screen moved in the meantime.

    Returns None when the question could not be asked.
    """
    if not package or not _PACKAGE.fullmatch(package):
        return None
    try:
        # Timed on the phone, so a slow cable or a wait for the adb lock does not count.
        times = re.fullmatch(r"\s*(\d{13})\s+(\d{13})\s*", device.shell(
            f"s=$(date +%s%3N); dumpsys -t {ALIVE_CHECK_LIMIT_S} activity {package} >/dev/null 2>&1; "
            "e=$(date +%s%3N); echo $s $e"))
        if not times:
            return None
        blocked_s = (int(times[2]) - int(times[1])) / 1000.0
        check: Dict[str, Any] = {"source": "c3_alive_check", "blocked_s": round(blocked_s, 2), "frozen": False}
        detector = TemporalFreezeDetector()
        if blocked_s < detector.stalled_time_threshold_s:
            return check
        result = detector.detect_freeze(
            previous_image=screenshot.convert("RGB"), current_image=device.screencap(as_pil=True).convert("RGB"),
            time_delta_s=blocked_s)
        check.update(frozen=result.is_frozen, pixel_difference=round(result.pixel_difference_ratio, 5))
        return check
    except Exception as error:
        logger.warning("Alive check skipped for %s: %s", package, error)
        return None
