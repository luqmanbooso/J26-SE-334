"""Draws and downloads the apps of the F-Droid round of unseen_crash_experiment.py.

Rule, fixed before any of these apps was run: from the F-Droid archive, each app's last release before 2020
that targets API 21-29, is 0.3-12 MB and has no native code or x86 code; no app that is in Themis or in the
project's corpus, and none whose categories are mainly background, system or account-bound (SKIP). The apps are
shuffled with SEED and the first COUNT with a launcher activity are taken. Every file is checked against the
SHA-256 in the index.

Needs D:/Datasets/F-Droid-archive/index-v2.json (https://f-droid.org/archive/index-v2.json).
Out:  apks in D:/Datasets/F-Droid-archive/apks, list in results/unseen_fdroid_apps.json
"""
import datetime
import glob
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.environ.get("FDROID_ARCHIVE", "D:/Datasets/F-Droid-archive")
LIST = os.path.join(ROOT, "results", "unseen_fdroid_apps.json")
SEED, COUNT = 2027, 100
SKIP = {"Internet", "Connectivity", "System", "Phone & SMS", "Theming", "Security"}


def badging(apk):
    aapt = sorted(glob.glob(os.path.join(os.environ["LOCALAPPDATA"], "Android", "Sdk", "build-tools", "*", "aapt.exe")))[-1]
    info = subprocess.run([aapt, "dump", "badging", apk], capture_output=True).stdout.decode("utf-8", "replace")
    pkg = re.search(r"package: name='([^']+)'", info)
    acts = [a for a in re.findall(r"launchable-activity: name='([^']+)'", info) if a and "leakcanary" not in a]
    return (pkg.group(1) if pkg else None), (acts[0] if acts else None)


def main():
    sys.path[:0] = [os.path.join(ROOT, "evaluation"), ROOT]
    from themis_replay_experiment import THEMIS_DIR
    known = {badging(a)[0] for a in glob.glob(os.path.join(THEMIS_DIR, "*", "*.apk"))}
    known |= {m["package"] for m in json.load(open(os.path.join(BASE, "..", "F-Droid", "manifest.json"), encoding="utf-8"))}
    roots = {".".join(p.split(".")[:3]) for p in known if p}      # also drops .debug and other variants
    packages = json.load(open(os.path.join(BASE, "index-v2.json"), encoding="utf-8"))["packages"]
    cut = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000
    pool = {}
    for p, x in packages.items():
        if SKIP & set(x["metadata"].get("categories", [])) or ".".join(p.split(".")[:3]) in roots:
            continue
        ok = []
        for v in x["versions"].values():
            m, sdk = v["manifest"], v["manifest"].get("usesSdk", {})
            if v["added"] < cut and 3e5 <= v["file"]["size"] <= 12e6 and 21 <= sdk.get("targetSdkVersion", 1) <= 29 \
                    and sdk.get("minSdkVersion", 1) <= 30 and (not m.get("nativecode") or {"x86", "x86_64"} & set(m["nativecode"])):
                ok.append(v)
        if ok:
            pool[p] = max(ok, key=lambda v: v["manifest"]["versionCode"])
    order = sorted(pool)
    random.Random(SEED).shuffle(order)
    os.makedirs(os.path.join(BASE, "apks"), exist_ok=True)
    apps, dropped = [], []
    for p in order:
        if len(apps) == COUNT:
            break
        f = pool[p]["file"]
        path = os.path.join(BASE, "apks", os.path.basename(f["name"]))
        for _ in range(3):
            if os.path.exists(path) and hashlib.sha256(open(path, "rb").read()).hexdigest() == f["sha256"]:
                break
            try:
                with urllib.request.urlopen("https://f-droid.org/archive" + f["name"], timeout=120) as r, open(path, "wb") as out:
                    out.write(r.read())
            except OSError:
                time.sleep(5)
        else:
            dropped.append({"package": p, "why": "download failed or checksum mismatch"})
            if os.path.exists(path):
                os.remove(path)
            continue
        pkg, act = badging(path)
        if pkg != p or not act:
            dropped.append({"package": p, "why": "no launcher activity"})
            continue
        apps.append({"file": os.path.basename(path), "pkg": p, "activity": act, "version": pool[p]["manifest"].get("versionName"),
                     "sha256": f["sha256"]})
        print(len(apps), p, flush=True)
    json.dump({"seed": SEED, "pool": len(pool), "apps": apps, "dropped": dropped}, open(LIST, "w", encoding="utf-8"), indent=1)
    print("pool", len(pool), "taken", len(apps), "dropped", dropped)


if __name__ == "__main__":
    main()
