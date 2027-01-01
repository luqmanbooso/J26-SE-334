"""F-Droid app corpus, C1 stress scenarios and the paired t-test helper."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple


FDROID_CORPUS_25: List[Dict[str, str]] = [
    {"package": "org.fdroid.fdroid", "name": "F-Droid Client", "category": "package_manager"},
    {"package": "de.k3b.android.androFotoFinder", "name": "APhotoManager", "category": "media_gallery"},
    {"package": "codes.swistak.batterymonitor", "name": "BatteryMonitor", "category": "diagnostics"},
    {"package": "com.ichi2.anki", "name": "AnkiDroid", "category": "education_sqlite"},
    {"package": "com.fsck.k9", "name": "K-9 Mail", "category": "network_sync"},
    {"package": "de.danoeh.antennapod", "name": "AntennaPod", "category": "media_streaming"},
    {"package": "de.dennisguse.opentracks", "name": "OpenTracks", "category": "location_sensor"},
    {"package": "com.github.libretube", "name": "LibreTube", "category": "media_streaming"},
    {"package": "org.videolan.vlc", "name": "VLC for Android", "category": "media_player"},
    {"package": "com.nextcloud.client", "name": "Nextcloud", "category": "network_sync"},
    {"package": "org.tasks", "name": "Tasks.org", "category": "database_sync"},
    {"package": "com.ichi2.async.sync", "name": "Anki Sync Service", "category": "network_sync"},
    {"package": "org.schabi.newpipe", "name": "NewPipe", "category": "media_streaming"},
    {"package": "dev.ukanth.ufirewall", "name": "AFWall+", "category": "network_utility"},
    {"package": "org.koreader.launcher", "name": "KOReader", "category": "document_reader"},
    {"package": "com.beemdevelopment.aegis", "name": "Aegis Authenticator", "category": "security"},
    {"package": "org.briarproject.briar.android", "name": "Briar", "category": "p2p_messaging"},
    {"package": "im.vector.app", "name": "Element", "category": "matrix_sync"},
    {"package": "net.osmand.plus", "name": "OsmAnd~", "category": "navigation_gps"},
    {"package": "com.simplemobiletools.gallery.pro", "name": "Simple Gallery", "category": "media_gallery"},
    {"package": "com.termux", "name": "Termux", "category": "terminal"},
    {"package": "com.foobnix.pro.pdf.reader", "name": "Librera Reader", "category": "document_reader"},
    {"package": "org.streetcomplete.streetcomplete", "name": "StreetComplete", "category": "map_sync"},
    {"package": "com.owncloud.android", "name": "ownCloud", "category": "network_sync"},
    {"package": "org.mozilla.fennec_fdroid", "name": "Fennec F-Droid", "category": "browser"},
]


# Stress scenarios written by the C1 author: which stressor to try on which app, and the kind of
# failure it is meant to provoke. They are hypotheses to test. They are NOT entries of the Themis
# benchmark (Su et al., ESEC/FSE 2021); those are replayed by evaluation/themis_replay_experiment.py.
STRESS_SCENARIOS: List[Dict[str, Any]] = [
    {"id": f"SCN-{i:02d}", "app_name": name, "package": pkg, "bug_type": bug, "trigger": trig}
    for i, (name, pkg, bug, trig) in enumerate([
        ("AnkiDroid", "com.ichi2.anki", "SQLITE_DISK_LOCK", "battery_low"),
        ("K-9 Mail", "com.fsck.k9", "SOCKET_TIMEOUT", "packet_loss"),
        ("AntennaPod", "de.danoeh.antennapod", "CONCURRENT_MEDIA_RACE", "incoming_call"),
        ("OpenTracks", "de.dennisguse.opentracks", "LMK_OOM_KILLED", "ram_pressure"),
        ("LibreTube", "com.github.libretube", "ANR_THREAD_STARVATION", "thermal_critical"),
        ("ownCloud", "com.owncloud.android", "NETWORK_HANDOFF_CRASH", "wifi_to_cellular"),
        ("Nextcloud", "com.nextcloud.client", "CHUNK_UPLOAD_NPE", "dns_failure"),
        ("NewPipe", "org.schabi.newpipe", "UI_ORIENTATION_RESET", "orientation_flip"),
        ("OsmAnd~", "net.osmand.plus", "GPS_PROVIDER_NULL", "geo_jump"),
        ("AFWall+", "dev.ukanth.ufirewall", "DOZE_WAKE_TIMEOUT", "doze_idle"),
        ("WordPress", "org.wordpress.android", "STATE_SAVE_FRAGMENT_NPE", "app_background"),
        ("Commons", "fr.free.nrw.commons", "FONT_SCALE_OVERFLOW", "accessibility_zoom"),
        ("Amaze", "com.amaze.filemanager", "IO_BUFFER_STARVATION", "disk_io"),
    ], start=1)
]


def _t_sf_two_sided(t: float, df: int) -> float:
    """P(|T| >= t) for Student's t: the regularised incomplete beta I_x(df/2, 1/2), x = df/(df+t^2)."""
    x = df / (df + t * t)
    if x >= 1.0:
        return 1.0
    a, b = df / 2.0, 0.5
    swap = x >= (a + 1.0) / (a + b + 2.0)          # the continued fraction converges fast below this
    if swap:
        a, b, x = b, a, 1.0 - x
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                     + a * math.log(x) + b * math.log1p(-x)) / a
    tiny = 1e-300
    c, d = 1.0, 1.0 / max(tiny, 1.0 - (a + b) * x / (a + 1.0))
    h = d
    for m in range(1, 300):                        # Lentz's method
        for num in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                    -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1.0 / (1.0 + num * d or tiny)
            c = 1.0 + num / c or tiny
            h *= c * d
        if abs(c * d - 1.0) < 1e-14:
            break
    p = front * h
    return 1.0 - p if swap else p


def paired_t_test(before: List[float], after: List[float]) -> Tuple[float, float]:
    """Two-sided paired Student t-test: (|t|, p) with n - 1 degrees of freedom."""
    n = min(len(before), len(after))
    if n < 2:
        return 0.0, 1.0
    diffs = [float(b) - float(a) for a, b in zip(before[:n], after[:n])]
    mean_d = sum(diffs) / n
    std_d = math.sqrt(sum((d - mean_d) ** 2 for d in diffs) / (n - 1))
    if std_d == 0.0:   # t is undefined without spread; report "no evidence" rather than infinity
        return 0.0, 1.0
    t_stat = abs(mean_d) / (std_d / math.sqrt(n))
    p_val = _t_sf_two_sided(t_stat, n - 1)
    return round(t_stat, 3), float(f"{max(0.0, min(1.0, p_val)):.3e}")
