import os
import struct
import zipfile
from typing import Dict, Any, List, Tuple


def _read_string_pool(data: bytes, base: int) -> List[str]:
    count, _styles, flags, strings_start = struct.unpack_from("<IIII", data, base + 8)
    utf8 = bool(flags & 0x100)
    out = []
    for i in range(count):
        p = base + strings_start + struct.unpack_from("<I", data, base + 28 + 4 * i)[0]
        if utf8:
            p += 2 if data[p] & 0x80 else 1                       # length in characters, unused
            n = data[p]; p += 1
            if n & 0x80:
                n = ((n & 0x7F) << 8) | data[p]; p += 1
            out.append(data[p:p + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", data, p)[0]; p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, p)[0]; p += 2
            out.append(data[p:p + 2 * n].decode("utf-16le", "replace"))
    return out


def _manifest_elements(data: bytes) -> List[Tuple[str, Dict[str, Any]]]:
    """Start tags of a binary AndroidManifest.xml, in document order, as (tag, attributes)."""
    strings: List[str] = []
    elements = []
    pos = struct.unpack_from("<H", data, 2)[0]
    while pos + 8 <= len(data):
        ctype, header, size = struct.unpack_from("<HHI", data, pos)
        if size < 8:
            break
        if ctype == 0x0001:                                       # string pool
            strings = _read_string_pool(data, pos)
        elif ctype == 0x0102:                                     # start element
            ext = pos + header
            name, attr_start, attr_size, attr_count = struct.unpack_from("<IHHH", data, ext + 4)
            attrs: Dict[str, Any] = {}
            for i in range(attr_count):
                _ns, key, raw, _sz, _r, vtype, value = struct.unpack_from(
                    "<IIIHBBI", data, ext + attr_start + i * attr_size)
                if vtype == 0x03:
                    attrs[strings[key]] = strings[value]
                elif raw != 0xFFFFFFFF:
                    attrs[strings[key]] = strings[raw]
                else:
                    attrs[strings[key]] = value
            elements.append((strings[name], attrs))
        pos += size
    return elements


def read_manifest(manifest: bytes) -> Dict[str, Any]:
    """Package, version, target SDK, activities, permissions and launcher activity of a binary manifest."""
    info: Dict[str, Any] = {"package": "", "version": None, "target_sdk": None, "launcher": None,
                            "activities": [], "permissions": []}
    current, is_main, alias, alias_launcher = None, False, False, None
    for tag, a in _manifest_elements(manifest):
        name = str(a.get("name", ""))
        if tag == "manifest":
            info["package"] = str(a.get("package", ""))
            info["version"] = a.get("versionName")
        elif tag == "uses-sdk":
            info["target_sdk"] = a.get("targetSdkVersion")
        elif tag == "uses-permission" and name:
            info["permissions"].append(name)
        elif tag in ("activity", "activity-alias") and name:
            current = info["package"] + name if name.startswith(".") else (name if "." in name else f"{info['package']}.{name}")
            alias = tag == "activity-alias"
            if tag == "activity":
                info["activities"].append(current)
            if a.get("enabled") == 0:      # e.g. alternative launcher icons, switched off by default
                current = None
        elif tag in ("service", "receiver", "provider"):
            current = None
        elif tag == "intent-filter":
            is_main = False
        elif tag == "action" and name == "android.intent.action.MAIN":
            is_main = True
        elif tag == "category" and name == "android.intent.category.LAUNCHER" and is_main and current:
            if alias:
                alias_launcher = alias_launcher or current
            else:
                info["launcher"] = info["launcher"] or current
    info["launcher"] = info["launcher"] or alias_launcher   # some apps launch only through an alias
    return info

def parse_apk_metadata(apk_path: str) -> Dict[str, Any]:
    """Inspects an APK zipfile and extracts package name, version, and activities."""
    if not os.path.exists(apk_path):
        return {
            "apk_name": os.path.basename(apk_path),
            "package_name": "",
            "app_name": "Target App",
            "version": "1.0.0",
            "activities": [],
            "app_type": "generic"
        }

    filename = os.path.basename(apk_path)
    file_size_mb = round(os.path.getsize(apk_path) / (1024 * 1024), 2)
    package_name = ""
    version = "1.0.0"
    activities = []

    dex_count = 1
    permissions = []
    launcher = None
    target_sdk = None

    try:
        with zipfile.ZipFile(apk_path) as z:
            namelist = z.namelist()
            dex_files = [n for n in namelist if n.endswith(".dex")]
            if dex_files:
                dex_count = len(dex_files)

            if "AndroidManifest.xml" in namelist:
                info = read_manifest(z.read("AndroidManifest.xml"))
                package_name = info["package"]
                version = str(info["version"] or version)
                activities = sorted(set(info["activities"]))
                permissions = sorted(set(info["permissions"]))
                launcher, target_sdk = info["launcher"], info["target_sdk"]
    except Exception as e:
        print(f"[APK Parser Error] {e}")

    # Fallback package name if manifest parse was incomplete
    if not package_name:
        clean_name = os.path.splitext(filename)[0].lower().replace(" ", ".").replace("-", ".")
        package_name = f"com.target.{clean_name}" if not clean_name.startswith("com.") else clean_name

    # Derive human-friendly app label and category
    lower_pkg = package_name.lower()
    lower_file = filename.lower()

    if any(k in lower_pkg or k in lower_file for k in ["photo", "foto", "gallery", "image", "camera"]):
        app_name = "APhotoManager" if ("photomanager" in lower_file or "androfoto" in lower_pkg) else "Photo Gallery"
        app_type = "photo_manager"
    elif any(k in lower_pkg or k in lower_file for k in ["pay", "checkout", "wallet", "shop", "cart"]):
        app_name = "SwiftPay Mobile" if "swiftpay" in lower_file else "Payment Checkout"
        app_type = "ecommerce"
    elif any(k in lower_pkg or k in lower_file for k in ["transit", "map", "ride", "geo"]):
        app_name = "TransitGo Maps"
        app_type = "navigation"
    else:
        app_name = os.path.splitext(filename)[0].split("-")[0].capitalize()
        app_type = "generic"

    main_act = launcher or (activities[0] if activities else None)

    return {
        "apk_name": filename,
        "size_mb": file_size_mb,
        "package_name": package_name,
        "app_name": app_name,
        "version": version,
        "activities": activities,
        "permissions": permissions,
        "dex_count": dex_count,
        "target_sdk": target_sdk,
        "app_type": app_type,
        "main_activity": main_act
    }
