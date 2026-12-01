"""Hard-negative mining for the v4 adapter (EXP-13 arm C).

A hard negative is a clean screen the current adapter wrongly flags. Adding
verified ones to training is the main lever on false alarms: on unseen apps the
v3 adapter flags 56.9% of screens assumed clean (EXP-20).

Three steps, the middle one on the GPU with the existing scorer:

1. ``select``: draw Rico screens the model has never used, from apps that are not
   in v3's validation or test splits or in the EXP-20 evaluation set, and write a
   LLaMA-Factory manifest labelled clean.
2. score with ``local_vision_oracle.contract_benchmark --score`` (unchanged).
3. ``mine``: keep the screens scored above the validation threshold, hardest
   first, as a manifest that ``label_review`` opens for a person to verify.

No screen is used for training until a person has confirmed it is clean. The
EXP-20 apps stay out so that set remains an untouched evaluation of v4.

    python -m local_vision_oracle.hard_negatives select --pool-dir D:/Dataset/rico_selected_dataset \\
        --provenance evidence/12_dataset_v3/dataset_v3_provenance.json \\
        --exclude-manifest evidence/17_unseen_rico_false_alarms/unseen_rico_1000_manifest.json \\
        --n 3000 --output evidence/19_hard_negatives/pool_manifest.json
    python -m local_vision_oracle.hard_negatives mine --scores evidence/19_hard_negatives/v3_pool_scores.json \\
        --threshold 0.30075 --output evidence/19_hard_negatives/candidates_manifest.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from local_vision_oracle.false_alarms import wilson_ci

DEFAULT_PROMPT = (
    "Inspect this Android screen for non-crash UI defects. Answer with JSON only: "
    '{"has_defect": true|false, "defect_type": "none|component_overlap|text_truncation|missing_component|'
    'data_binding_null", "bounding_box": [ymin, xmin, ymax, xmax] in 0-1000 or null}.'
)
CLEAN_ANSWER = json.dumps({"has_defect": False, "defect_type": "none", "bounding_box": None})
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")
_ID = re.compile(r"^(\d+)")


def rico_id(path: str) -> Optional[str]:
    """Rico screen id from a file name such as ``12637.jpg`` or ``11659_v3_overlap.jpg``."""
    m = _ID.match(Path(str(path).replace("\\", "/")).name)
    return m.group(1) if m else None


def app_from_json(json_path: Path) -> Optional[str]:
    """Package name from a Rico screen JSON's ``activity_name`` ("pkg/Activity")."""
    try:
        data = json.loads(Path(json_path).read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return None
    name = data.get("activity_name") if isinstance(data, dict) else None
    if not name or not isinstance(name, str):
        return None
    return name.split("/", 1)[0].strip() or None


def index_pool(pool_dirs: Sequence[str]) -> Dict[str, Tuple[str, Optional[str]]]:
    """Rico id -> (image path, app) for every image with a sibling JSON."""
    index: Dict[str, Tuple[str, Optional[str]]] = {}
    for d in pool_dirs:
        for img in sorted(Path(d).iterdir()):
            if img.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            rid = rico_id(img.name)
            js = img.with_suffix(".json")
            if rid is None or rid in index or not js.exists():
                continue
            index[rid] = (img.as_posix(), app_from_json(js))
    return index


def load_exclusions(provenance: Optional[str], exclude_manifests: Iterable[str],
                    index: Dict[str, Tuple[str, Optional[str]]]) -> Dict[str, Set[str]]:
    """Ids and apps that must not enter the pool.

    ``used_ids``: every Rico screen v3 used (clean or as a mutation source).
    ``eval_apps``: apps in v3 validation/test and in any excluded manifest (EXP-20).
    ``train_apps``: apps used only in v3 training.
    """
    used_ids: Set[str] = set()
    eval_apps: Set[str] = set()
    train_apps: Set[str] = set()
    if provenance:
        for row in json.loads(Path(provenance).read_text(encoding="utf-8")):
            if not str(row.get("source", "")).startswith("rico"):
                continue
            rid = rico_id(row["image"])
            if rid is None:
                continue
            used_ids.add(rid)
            app = index.get(rid, (None, None))[1]
            if app:
                (train_apps if row.get("split") == "train" else eval_apps).add(app)
    for manifest in exclude_manifests:
        for row in json.loads(Path(manifest).read_text(encoding="utf-8")):
            image = row if isinstance(row, str) else row["images"][0]
            rid = rico_id(image)
            if rid:
                used_ids.add(rid)
            app = (row.get("app") if isinstance(row, dict) else None) or index.get(rid or "", (None, None))[1]
            if app:
                eval_apps.add(app)
    return {"used_ids": used_ids, "eval_apps": eval_apps, "train_apps": train_apps - eval_apps}


def build_pool(index: Dict[str, Tuple[str, Optional[str]]], exclusions: Dict[str, Set[str]],
               exclude_train_apps: bool = False) -> List[Dict[str, str]]:
    """Screens that are unused, have a known app, and are not from an evaluation app."""
    blocked = set(exclusions["eval_apps"])
    if exclude_train_apps:
        blocked |= exclusions["train_apps"]
    pool = []
    for rid, (image, app) in sorted(index.items(), key=lambda kv: int(kv[0])):
        if rid in exclusions["used_ids"] or not app or app in blocked:
            continue
        pool.append({"id": rid, "image": image, "app": app})
    return pool


def select(pool: List[Dict[str, str]], n: int, max_per_app: int = 3, seed: int = 2026) -> List[Dict[str, str]]:
    """Up to ``n`` screens, at most ``max_per_app`` per app, reproducible for a seed."""
    rows = list(pool)
    random.Random(seed).shuffle(rows)
    per_app: Counter = Counter()
    chosen = []
    for row in rows:
        if per_app[row["app"]] >= max_per_app:
            continue
        per_app[row["app"]] += 1
        chosen.append(row)
        if len(chosen) >= n:
            break
    return chosen


def to_manifest(rows: List[Dict[str, str]], prompt: str = DEFAULT_PROMPT) -> List[Dict]:
    """LLaMA-Factory rows labelled clean, in the same shape as the EXP-20 manifest."""
    return [{
        "messages": [{"role": "user", "content": "<image>" + prompt},
                     {"role": "assistant", "content": CLEAN_ANSWER}],
        "images": [r["image"]],
        "app": r["app"],
    } for r in rows]


def mine(records: List[Dict], threshold: float, top: Optional[int] = None) -> Dict:
    """Clean-labelled screens scored at or above ``threshold``, hardest first, with the flag rate."""
    clean = [r for r in records if not r.get("gold_has")]
    flagged = sorted((r for r in clean if r.get("p_defect") is not None and r["p_defect"] >= threshold),
                     key=lambda r: r["p_defect"], reverse=True)
    lo, hi = wilson_ci(len(flagged), len(clean)) if clean else (0.0, 0.0)
    return {
        "threshold": threshold,
        "n_scored_clean": len(clean),
        "n_flagged": len(flagged),
        "flag_rate": round(len(flagged) / len(clean), 4) if clean else None,
        "flag_rate_ci95": [round(lo, 4), round(hi, 4)],
        "candidates": flagged[:top] if top else flagged,
    }


def _cmd_select(args) -> Dict:
    prompt = DEFAULT_PROMPT
    if args.contract:
        prompt = json.loads(Path(args.contract).read_text(encoding="utf-8")).get("user_prompt") or prompt
    index = index_pool(args.pool_dir)
    excl = load_exclusions(args.provenance, args.exclude_manifest or [], index)
    pool = build_pool(index, excl, exclude_train_apps=args.exclude_train_apps)
    chosen = select(pool, args.n, args.max_per_app, args.seed)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(to_manifest(chosen, prompt), indent=1), encoding="utf-8")
    summary = {
        "indexed_screens": len(index),
        "screens_without_app": sum(1 for _, app in index.values() if not app),
        "used_ids_excluded": len(excl["used_ids"]),
        "eval_apps_excluded": len(excl["eval_apps"]),
        "train_apps_excluded": len(excl["train_apps"]) if args.exclude_train_apps else 0,
        "pool": len(pool),
        "requested": args.n,
        "chosen": len(chosen),
        "distinct_apps_chosen": len({r["app"] for r in chosen}),
        "max_per_app": args.max_per_app,
        "seed": args.seed,
        "pool_dirs": list(args.pool_dir),
        "manifest": out.as_posix(),
    }
    out.with_name(out.stem + "_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def _cmd_mine(args) -> Dict:
    records = json.loads(Path(args.scores).read_text(encoding="utf-8"))["records"]
    result = mine(records, args.threshold, args.top)
    by_image = {}
    if args.pool_manifest:
        by_image = {row["images"][0]: row.get("app") for row in json.loads(Path(args.pool_manifest).read_text(encoding="utf-8"))}
    rows = [{"id": rico_id(r["image"]) or "", "image": r["image"], "app": by_image.get(r["image"]) or ""}
            for r in result["candidates"]]
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(to_manifest(rows), indent=1), encoding="utf-8")
    apps = Counter(r["app"] for r in rows if r["app"])
    report = {k: v for k, v in result.items() if k != "candidates"}
    report.update({
        "scores": args.scores,
        "manifest": out.as_posix(),
        "candidate_scores": [round(r["p_defect"], 5) for r in result["candidates"]],
        "apps_with_most_candidates": apps.most_common(10),
        "note": "Candidates are unverified. Confirm each one with label_review before training on it.",
    })
    out.with_name(out.stem + "_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def main(argv=None) -> Dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select", help="write a pool manifest of unused Rico screens")
    s.add_argument("--pool-dir", action="append", required=True, help="folder of <id>.jpg + <id>.json (repeatable)")
    s.add_argument("--provenance", default=None, help="dataset_v3_provenance.json")
    s.add_argument("--exclude-manifest", action="append", help="manifest whose screens and apps stay out (repeatable)")
    s.add_argument("--exclude-train-apps", action="store_true", help="also drop apps v3 trained on")
    s.add_argument("--contract", default=None, help="inference_contract json; its user_prompt is used")
    s.add_argument("--n", type=int, default=3000)
    s.add_argument("--max-per-app", type=int, default=3)
    s.add_argument("--seed", type=int, default=2026)
    s.add_argument("--output", required=True)
    m = sub.add_parser("mine", help="keep clean screens scored above the threshold")
    m.add_argument("--scores", required=True, help="contract_benchmark --score output")
    m.add_argument("--threshold", type=float, default=0.30075, help="validation threshold of the scored adapter")
    m.add_argument("--top", type=int, default=None)
    m.add_argument("--pool-manifest", default=None, help="pool manifest, to carry app names over")
    m.add_argument("--output", required=True)
    args = ap.parse_args(argv)
    result = _cmd_select(args) if args.cmd == "select" else _cmd_mine(args)
    print(json.dumps(result if args.cmd == "select" else {k: v for k, v in result.items() if k != "candidate_scores"}, indent=1))
    return result


if __name__ == "__main__":
    main()
