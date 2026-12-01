"""C3 dataset v4 builder for EXP-12 (hyperparameter sweep) and EXP-13 arm C (false-alarm reduction).

Builds ``c3v4_vision_train.json`` from the frozen v3 training manifest with two targeted fixes
motivated by EXP-20 and EXP-23:

1. **Shortcut removal:** regenerates every ``rico_mutated`` ``data_binding_null`` training image
   using ``SyntheticMutator.NULL_STRINGS_V4`` (drops ``"None"``, which v3 learned as a spurious
   defect trigger on 7 of the 15 hardest false alarms in EXP-23).
2. **Hard-negative & clean-ratio enrichment:** adds disjoint Rico clean screens from the EXP-23
   pool (hard negatives confirmed ``no_visible_defect`` in ``candidate_labels.json`` plus
   optional unflagged clean screens scored below the v3 validation threshold), shifting the
   training mix from defect-heavy (54.3% bugs) to clean-majority.

Strict leakage invariant:
    Every added screen is verified to be absent (by both Rico screen ID and app package) from
    v3 validation, v3 test, and any excluded evaluation manifest (EXP-20 unseen 1,000 apps).
    Validation and test manifests remain identical to v3 for paired comparison.

Provenance honesty:
    By default (``allow_model_assisted=False``), only ``human_verified: true`` clean labels from
    ``candidate_labels.json`` are admitted. Passing ``--allow-model-assisted`` admits unverified
    pre-labels for pilot runs and explicitly records ``human_verified_only: false`` in the report.
"""

from __future__ import annotations

import argparse
import json
import os
import random
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from local_vision_oracle.dataset_v2 import TRAINING_MAX_PIXELS, TRAINING_PROMPT, compact_target
from local_vision_oracle.dataset_v3 import (
    MIN_BOX_COVERAGE,
    MIN_VISIBLE_FRACTION,
    _register,
    change_stats,
    contract,
    make_example,
)
from local_vision_oracle.hard_negatives import CLEAN_ANSWER, app_from_json, load_exclusions, rico_id
from local_vision_oracle.synthetic_mutator import SyntheticMutator


def _posix(path: Path | str) -> str:
    return Path(path).resolve().as_posix()


def remap_image_path(path: str, path_remaps: Optional[Dict[str, str]] = None) -> str:
    """Apply prefix remaps (case-insensitive on forward-slash paths) when datasets moved disks."""
    norm = str(path).replace("\\", "/")
    if not path_remaps:
        return norm
    low = norm.lower()
    for old, new in path_remaps.items():
        old_n = old.replace("\\", "/").rstrip("/")
        new_n = new.replace("\\", "/").rstrip("/")
        if low.startswith(old_n.lower() + "/") or low == old_n.lower():
            return new_n + norm[len(old_n):]
    return norm


def _label_key(image_path: str) -> str:
    return os.path.basename(str(image_path).replace("\\", "/"))


def _parse_assistant(row: Dict) -> Dict:
    return json.loads(row["messages"][1]["content"])


def regenerate_v4_null_mutations(
    v3_train_rows: List[Dict],
    v3_provenance_train: List[Dict],
    out_mut_dir: Path,
    clean_dir_fallback: Optional[Path] = None,
    seed: int = 42,
) -> Tuple[List[Dict], List[Dict], Dict]:
    """Regenerate every ``rico_mutated`` ``data_binding_null`` train row with NULL_STRINGS_V4.

    Non-null rows are preserved byte-for-byte. If a source screen fails to produce a visible V4
    null mutation after retries, the row is dropped and recorded in the report rather than falling
    back to the shortcut-tainted v3 image.
    """
    from PIL import Image

    if len(v3_train_rows) != len(v3_provenance_train):
        raise ValueError(
            f"v3 train manifest length ({len(v3_train_rows)}) != train provenance length ({len(v3_provenance_train)})"
        )

    out_mut_dir.mkdir(parents=True, exist_ok=True)
    mutator = SyntheticMutator(seed=seed, null_strings=SyntheticMutator.NULL_STRINGS_V4)
    new_rows: List[Dict] = []
    new_prov: List[Dict] = []
    stats = {"kept_unchanged": 0, "null_regenerated": 0, "null_dropped": 0, "dropped_ids": []}

    for row, prov in zip(v3_train_rows, v3_provenance_train):
        is_rico_null = (
            prov.get("source") == "rico_mutated"
            and (prov.get("label") or {}).get("defect_type") == "data_binding_null"
        )
        if not is_rico_null:
            new_rows.append(row)
            new_prov.append(dict(prov))
            stats["kept_unchanged"] += 1
            continue

        orig_img_path = Path(row["images"][0])
        meta_path = orig_img_path.with_suffix(".meta.json")
        sid = rico_id(orig_img_path.name)
        src_img: Optional[Path] = None
        src_json: Optional[Path] = None

        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            sid = meta.get("source_screen") or sid
            if meta.get("source_image") and Path(meta["source_image"]).exists():
                src_img = Path(meta["source_image"])
            if meta.get("source_hierarchy") and Path(meta["source_hierarchy"]).exists():
                src_json = Path(meta["source_hierarchy"])

        if (src_img is None or src_json is None) and clean_dir_fallback and sid:
            cand_img = clean_dir_fallback / f"{sid}.jpg"
            cand_json = clean_dir_fallback / f"{sid}.json"
            if cand_img.exists() and cand_json.exists():
                src_img, src_json = cand_img, cand_json

        if src_img is None or src_json is None or not sid:
            stats["null_dropped"] += 1
            stats["dropped_ids"].append(sid or orig_img_path.name)
            continue

        original = Image.open(src_img).convert("RGB")
        res = None
        visible = coverage = 0.0
        for _attempt in range(5):
            try:
                cand = mutator.mutate(src_img, src_json, mutation_type="null")
            except Exception:
                cand = None
            if cand is None or cand.defect_type.value != "data_binding_null":
                continue
            v, cov = change_stats(original, cand.image, cand.bounding_box)
            if v >= MIN_VISIBLE_FRACTION and cov >= MIN_BOX_COVERAGE:
                res, visible, coverage = cand, v, cov
                break

        if res is None:
            stats["null_dropped"] += 1
            stats["dropped_ids"].append(sid)
            continue

        out_img = out_mut_dir / f"{sid}_v4_null.jpg"
        res.image.save(out_img, quality=95)
        out_meta = {
            "source_screen": sid,
            "source_image": _posix(src_img),
            "source_hierarchy": _posix(src_json),
            "defect_type": res.defect_type.value,
            "bounding_box": res.bounding_box,
            "affected_element_id": res.affected_element_id,
            "visible_fraction": round(visible, 5),
            "box_coverage": round(coverage, 4),
            "null_strings": list(SyntheticMutator.NULL_STRINGS_V4),
            "generator": "dataset_v4 + SyntheticMutator (NULL_STRINGS_V4)",
        }
        out_img.with_suffix(".meta.json").write_text(json.dumps(out_meta, indent=1), encoding="utf-8")

        target = {"defect_type": res.defect_type.value, "bounding_box": res.bounding_box}
        new_rows.append(make_example(_posix(out_img), target, layout=None, fusion=False))
        new_prov.append({
            "split": "train",
            "source": "rico_mutated_v4_null",
            "image": _posix(out_img),
            "label": target,
            "has_layout": True,
        })
        stats["null_regenerated"] += 1

    return new_rows, new_prov, stats


def select_hard_negatives(
    pool_manifest: List[Dict],
    candidate_labels: Dict[str, Dict],
    blocked_ids: Set[str],
    blocked_apps: Set[str],
    allow_model_assisted: bool = False,
    max_hard_negatives: Optional[int] = None,
) -> Tuple[List[Dict], Dict]:
    """Select clean hard negatives from ``candidate_labels`` strictly outside blocked IDs/apps.

    Only entries with ``status == "no_visible_defect"`` are eligible. ``labelled`` (real defects)
    and ``unclear`` entries are strictly excluded.
    """
    by_key: Dict[str, Dict] = {}
    for row in pool_manifest:
        img = row["images"][0]
        by_key[_label_key(img)] = {"image": _posix(img), "app": row.get("app") or ""}

    selected: List[Dict] = []
    stats = {
        "eligible_verified": 0,
        "eligible_model_assisted": 0,
        "skipped_unverified": 0,
        "skipped_non_clean_status": 0,
        "skipped_missing_in_pool": 0,
        "blocked_leakage_rejected": 0,
    }

    # Sort hardest first (highest v3_p_defect first, then deterministic key order).
    ordered = sorted(
        candidate_labels.items(),
        key=lambda kv: (-(kv[1].get("v3_p_defect") or 0.0), kv[0]),
    )
    for key, lab in ordered:
        status = lab.get("status")
        if status != "no_visible_defect":
            stats["skipped_non_clean_status"] += 1
            continue
        is_verified = bool(lab.get("human_verified"))
        if not is_verified and not allow_model_assisted:
            stats["skipped_unverified"] += 1
            continue
        item = by_key.get(key)
        if item is None:
            stats["skipped_missing_in_pool"] += 1
            continue
        rid = rico_id(item["image"])
        app = item["app"]
        if (rid and rid in blocked_ids) or (app and app in blocked_apps):
            stats["blocked_leakage_rejected"] += 1
            continue
        if is_verified:
            stats["eligible_verified"] += 1
        else:
            stats["eligible_model_assisted"] += 1
        selected.append({
            "image": item["image"],
            "app": app,
            "rico_id": rid,
            "human_verified": is_verified,
            "v3_p_defect": lab.get("v3_p_defect"),
            "review_batch": lab.get("review_batch"),
        })
        if max_hard_negatives is not None and len(selected) >= max_hard_negatives:
            break

    return selected, stats


def select_unflagged_clean(
    pool_manifest: List[Dict],
    pool_scores_records: List[Dict],
    candidate_labels: Dict[str, Dict],
    blocked_ids: Set[str],
    blocked_apps: Set[str],
    threshold: float,
    limit: int,
    seed: int = 42,
    already_selected_keys: Optional[Set[str]] = None,
) -> Tuple[List[Dict], Dict]:
    """Select clean Rico screens from the disjoint EXP-23 pool that v3 scored below ``threshold``."""
    if limit <= 0:
        return [], {"eligible": 0, "chosen": 0}

    already = set(already_selected_keys or ())
    by_key = {_label_key(r["images"][0]): {"image": _posix(r["images"][0]), "app": r.get("app") or ""}
              for r in pool_manifest}
    eligible: List[Dict] = []

    for rec in pool_scores_records:
        if rec.get("gold_has"):
            continue
        p = rec.get("p_defect")
        if p is None or p >= threshold:
            continue
        key = _label_key(rec["image"])
        if key in already:
            continue
        lab = candidate_labels.get(key)
        if lab and lab.get("status") != "no_visible_defect":
            continue
        item = by_key.get(key)
        if item is None:
            continue
        rid = rico_id(item["image"])
        app = item["app"]
        if (rid and rid in blocked_ids) or (app and app in blocked_apps):
            continue
        eligible.append({
            "image": item["image"],
            "app": app,
            "rico_id": rid,
            "v3_p_defect": p,
        })

    eligible.sort(key=lambda r: r["image"])
    rng = random.Random(seed)
    rng.shuffle(eligible)
    chosen = eligible[:limit]
    return chosen, {"eligible": len(eligible), "chosen": len(chosen)}


def verify_no_eval_leakage(
    added_items: Sequence[Dict],
    blocked_ids: Set[str],
    blocked_apps: Set[str],
) -> None:
    """Hard assertion that no added training screen overlaps blocked eval IDs or app packages."""
    bad_ids = [r["rico_id"] for r in added_items if r.get("rico_id") and r["rico_id"] in blocked_ids]
    bad_apps = [r["app"] for r in added_items if r.get("app") and r["app"] in blocked_apps]
    if bad_ids or bad_apps:
        raise ValueError(
            f"Leakage detected in v4 additions: {len(bad_ids)} blocked screen IDs, "
            f"{len(bad_apps)} blocked eval apps."
        )


def build_v4(
    v3_train_manifest: Path,
    v3_provenance_path: Path,
    pool_manifest_path: Path,
    pool_scores_path: Path,
    candidate_labels_path: Path,
    exclude_manifests: Sequence[Path],
    data_dir: Path,
    out_dir: Path,
    clean_dir_fallback: Optional[Path] = None,
    rico_pool_dir: Optional[Path] = None,
    allow_model_assisted: bool = False,
    hard_negative_weight: int = 1,
    max_hard_negatives: Optional[int] = None,
    unflagged_clean_count: int = 600,
    v3_threshold: float = 0.30075,
    dataset_name: str = "c3v4_vision_train",
    path_remaps: Optional[Dict[str, str]] = None,
    verify_images_exist: bool = True,
    seed: int = 42,
) -> Dict:
    """Build ``c3v4_vision_train.json`` + provenance + report + inference contract."""
    if hard_negative_weight < 1:
        raise ValueError("hard_negative_weight must be >= 1")

    out_dir.mkdir(parents=True, exist_ok=True)
    v3_rows = json.loads(v3_train_manifest.read_text(encoding="utf-8"))
    v3_prov_all = json.loads(v3_provenance_path.read_text(encoding="utf-8"))
    v3_prov_train = [r for r in v3_prov_all if r.get("split") == "train"]

    pool_manifest = json.loads(pool_manifest_path.read_text(encoding="utf-8"))
    pool_scores_records = json.loads(pool_scores_path.read_text(encoding="utf-8"))["records"]
    candidate_labels = (
        json.loads(candidate_labels_path.read_text(encoding="utf-8"))
        if candidate_labels_path.exists()
        else {}
    )

    # Build app index from pool manifest + fallback rico_pool_dir for strict exclusion checking.
    app_index: Dict[str, Tuple[str, Optional[str]]] = {}
    for row in pool_manifest:
        img = row["images"][0]
        rid = rico_id(img)
        if rid:
            app_index[rid] = (img, row.get("app"))
    if rico_pool_dir and rico_pool_dir.exists():
        for row in v3_prov_all:
            if str(row.get("source", "")).startswith("rico"):
                rid = rico_id(row["image"])
                if rid and rid not in app_index:
                    js = rico_pool_dir / f"{rid}.json"
                    app_index[rid] = (row["image"], app_from_json(js) if js.exists() else None)

    exclusions = load_exclusions(
        str(v3_provenance_path),
        [str(p) for p in exclude_manifests],
        app_index,
    )
    blocked_ids = set(exclusions["used_ids"])
    blocked_apps = set(exclusions["eval_apps"])

    # 1. Regenerate v3 Rico null mutations without "None".
    base_rows, base_prov, null_stats = regenerate_v4_null_mutations(
        v3_rows,
        v3_prov_train,
        out_dir / "mutated_v4" / "train",
        clean_dir_fallback=clean_dir_fallback,
        seed=seed,
    )

    # 2. Select clean hard negatives from candidate_labels.json.
    hard_negs, hard_stats = select_hard_negatives(
        pool_manifest=pool_manifest,
        candidate_labels=candidate_labels,
        blocked_ids=blocked_ids,
        blocked_apps=blocked_apps,
        allow_model_assisted=allow_model_assisted,
        max_hard_negatives=max_hard_negatives,
    )

    # 3. Select unflagged clean Rico screens from the same disjoint pool.
    used_keys = {_label_key(r["image"]) for r in hard_negs}
    unflagged, unflagged_stats = select_unflagged_clean(
        pool_manifest=pool_manifest,
        pool_scores_records=pool_scores_records,
        candidate_labels=candidate_labels,
        blocked_ids=blocked_ids,
        blocked_apps=blocked_apps,
        threshold=v3_threshold,
        limit=unflagged_clean_count,
        seed=seed,
        already_selected_keys=used_keys,
    )

    # Hard leakage assertion before writing anything.
    verify_no_eval_leakage(hard_negs + unflagged, blocked_ids, blocked_apps)

    combined_rows = list(base_rows)
    combined_prov = list(base_prov)

    for rep in range(hard_negative_weight):
        for item in hard_negs:
            combined_rows.append({
                "messages": [
                    {"role": "user", "content": "<image>" + TRAINING_PROMPT},
                    {"role": "assistant", "content": CLEAN_ANSWER},
                ],
                "images": [item["image"]],
            })
            combined_prov.append({
                "split": "train",
                "source": "rico_hard_negative_verified" if item["human_verified"] else "rico_hard_negative_model_assisted",
                "image": item["image"],
                "app": item["app"],
                "label": {"defect_type": "none"},
                "human_verified": item["human_verified"],
                "repeat_index": rep,
            })

    for item in unflagged:
        combined_rows.append({
            "messages": [
                {"role": "user", "content": "<image>" + TRAINING_PROMPT},
                {"role": "assistant", "content": CLEAN_ANSWER},
            ],
            "images": [item["image"]],
        })
        combined_prov.append({
            "split": "train",
            "source": "rico_clean_unflagged_pool",
            "image": item["image"],
            "app": item["app"],
            "label": {"defect_type": "none"},
            "human_verified": False,
        })

    # Deterministic shuffle of (row, prov) together so hard negatives aren't clustered at epoch end.
    paired = list(zip(combined_rows, combined_prov))
    random.Random(seed).shuffle(paired)
    shuffled_rows = []
    shuffled_prov = []
    missing_images: List[str] = []
    for r, p in paired:
        remapped = remap_image_path(r["images"][0], path_remaps)
        row_copy = {**r, "images": [remapped]}
        prov_copy = {**p, "image": remapped}
        if verify_images_exist and not Path(remapped).exists():
            missing_images.append(remapped)
        shuffled_rows.append(row_copy)
        shuffled_prov.append(prov_copy)
    if missing_images:
        raise FileNotFoundError(
            f"{len(missing_images)} dataset_v4 image(s) missing on disk; first 3: {missing_images[:3]}"
        )

    # Summarize counts & class balance.
    by_source_type: Counter = Counter()
    n_defects = 0
    n_clean = 0
    for row, prov in paired:
        ans = _parse_assistant(row)
        if ans.get("has_defect"):
            n_defects += 1
        else:
            n_clean += 1
        by_source_type[f"{prov['source']}|{ans.get('defect_type', 'none')}"] += 1

    manifest_path = data_dir / f"{dataset_name}.json"
    manifest_path.write_text(json.dumps(shuffled_rows, indent=1), encoding="utf-8")
    _register(data_dir, [dataset_name])

    human_verified_only = (
        not allow_model_assisted
        and hard_stats["eligible_model_assisted"] == 0
        and len(unflagged) == 0
    )

    report = {
        "dataset_name": dataset_name,
        "manifest_path": _posix(manifest_path),
        "seed": seed,
        "total_train_rows": len(shuffled_rows),
        "n_defects": n_defects,
        "n_clean": n_clean,
        "defect_share": round(n_defects / max(1, len(shuffled_rows)), 4),
        "clean_share": round(n_clean / max(1, len(shuffled_rows)), 4),
        "human_verified_only_additions": human_verified_only,
        "allow_model_assisted": allow_model_assisted,
        "hard_negative_weight": hard_negative_weight,
        "null_mutation_regeneration": null_stats,
        "hard_negatives": {
            **hard_stats,
            "unique_added": len(hard_negs),
            "rows_added": len(hard_negs) * hard_negative_weight,
        },
        "unflagged_clean_pool": unflagged_stats,
        "leakage_checks": {
            "blocked_screen_ids_checked": len(blocked_ids),
            "blocked_eval_apps_checked": len(blocked_apps),
            "eval_leakage_count": 0,
        },
        "by_source_and_type": dict(sorted(by_source_type.items())),
        "val_and_test_unchanged": ["c3v3_vision_val", "c3v3_vision_test", "EXP-20 unseen_rico_1000"],
        "image_max_pixels": TRAINING_MAX_PIXELS,
    }
    (out_dir / f"{dataset_name}_provenance.json").write_text(
        json.dumps(shuffled_prov, indent=1), encoding="utf-8"
    )
    (out_dir / f"{dataset_name}_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    (out_dir / "inference_contract_vision.json").write_text(
        json.dumps(contract(fusion=False), indent=2), encoding="utf-8"
    )
    return report


def main(argv=None) -> Dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--v3-train", required=True, help="Path to c3v3_vision_train.json")
    ap.add_argument("--v3-provenance", required=True, help="Path to dataset_v3_provenance.json")
    ap.add_argument("--pool-manifest", required=True, help="Path to EXP-23 pool_manifest.json")
    ap.add_argument("--pool-scores", required=True, help="Path to EXP-23 v3_pool_scores.json")
    ap.add_argument("--candidate-labels", required=True, help="Path to EXP-23 candidate_labels.json")
    ap.add_argument("--exclude-manifest", action="append", default=[],
                    help="Evaluation manifests whose screens/apps must never enter train (repeatable)")
    ap.add_argument("--data-dir", required=True, help="LLaMA-Factory data dir (writes JSON + updates dataset_info.json)")
    ap.add_argument("--out-dir", required=True, help="Output evidence directory for mutated_v4, provenance, report")
    ap.add_argument("--clean-dir", default=None, help="Fallback directory of Rico <id>.jpg + <id>.json for null regen")
    ap.add_argument("--rico-pool-dir", default=None, help="Rico pool directory for app-package exclusion lookup")
    ap.add_argument("--allow-model-assisted", action="store_true",
                    help="Admit model-assisted no_visible_defect pre-labels (flagged in report)")
    ap.add_argument("--hard-negative-weight", type=int, default=2,
                    help="Repeat count for hard negatives in training (default 2)")
    ap.add_argument("--max-hard-negatives", type=int, default=None)
    ap.add_argument("--unflagged-clean", type=int, default=600,
                    help="Disjoint unflagged clean Rico screens to add from EXP-23 pool (default 600)")
    ap.add_argument("--v3-threshold", type=float, default=0.30075)
    ap.add_argument("--dataset-name", default="c3v4_vision_train")
    ap.add_argument("--path-remap", action="append", default=[],
                    help="Prefix remap OLD=NEW for moved datasets (repeatable, e.g. C:/Games/OwlEye=D:/Dataset/OwlEye)")
    ap.add_argument("--skip-image-check", action="store_true", help="Skip on-disk existence verification")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)

    remaps: Dict[str, str] = {}
    for spec in a.path_remap:
        if "=" not in spec:
            raise ValueError(f"Invalid --path-remap '{spec}'; expected OLD=NEW")
        old, new = spec.split("=", 1)
        remaps[old] = new

    report = build_v4(
        v3_train_manifest=Path(a.v3_train),
        v3_provenance_path=Path(a.v3_provenance),
        pool_manifest_path=Path(a.pool_manifest),
        pool_scores_path=Path(a.pool_scores),
        candidate_labels_path=Path(a.candidate_labels),
        exclude_manifests=[Path(p) for p in a.exclude_manifest],
        data_dir=Path(a.data_dir),
        out_dir=Path(a.out_dir),
        clean_dir_fallback=Path(a.clean_dir) if a.clean_dir else None,
        rico_pool_dir=Path(a.rico_pool_dir) if a.rico_pool_dir else None,
        allow_model_assisted=a.allow_model_assisted,
        hard_negative_weight=a.hard_negative_weight,
        max_hard_negatives=a.max_hard_negatives,
        unflagged_clean_count=a.unflagged_clean,
        v3_threshold=a.v3_threshold,
        dataset_name=a.dataset_name,
        path_remaps=remaps or None,
        verify_images_exist=not a.skip_image_check,
        seed=a.seed,
    )
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    main()
