from __future__ import annotations

import csv
import json
import random
from pathlib import Path

from c4.healing.models import HealingConfig
from c4.healing.hierarchy import parse_hierarchy
from c4.healing.semantic import LexicalEmbedder
from evaluation.baselines import ExactLocatorOnly, Outcome, Proposed, SemanticOnly, StructureOnly
from evaluation.datasets import load_release_pairs
from evaluation.metrics import aggregate, bootstrap_ci, classify, mcnemar_exact
from evaluation.mutations import (
    MUTATIONS,
    ambiguous_lookalike,
    class_change_cross_family,
    remove_node,
)
from evaluation.run_healing_eval import run
from evaluation.scenario_builder import build_scenarios
from evaluation import threshold_sweep


SAMPLE = """<hierarchy>
<node class="android.widget.LinearLayout" enabled="true" bounds="[0,0][500,500]">
<node class="android.widget.Button" resource-id="app:id/pay" text="Pay" clickable="true" enabled="true" bounds="[0,0][100,80]" />
<node class="android.widget.LinearLayout" enabled="true" bounds="[0,100][500,500]" />
</node></hierarchy>"""


def test_mutations_are_seeded_and_out_of_scope_classes_refuse() -> None:
    for mutation in MUTATIONS:
        try:
            first = mutation(SAMPLE, 2, random.Random(7))
            second = mutation(SAMPLE, 2, random.Random(7))
        except ValueError:
            continue
        assert first == second
        if first is not None:
            assert first.new_xml != SAMPLE
    assert remove_node(SAMPLE, 2, random.Random(1)).expected_status == "refuse"
    assert ambiguous_lookalike(SAMPLE, 2, random.Random(1)).expected_status == "refuse"
    assert class_change_cross_family(SAMPLE, 2, random.Random(1)).expected_status == "refuse"


def test_mutation_preconditions_skip_inapplicable_targets() -> None:
    no_id = SAMPLE.replace(' resource-id="app:id/pay"', "")
    no_text = SAMPLE.replace(' text="Pay"', "")
    no_content_desc = SAMPLE
    assert next(MUTATIONS[0](no_id, 2, random.Random(1)) for _ in [0]) is None
    assert next(MUTATIONS[1](no_text, 2, random.Random(1)) for _ in [0]) is None
    assert next(MUTATIONS[2](no_content_desc, 2, random.Random(1)) for _ in [0]) is None
    text_view = SAMPLE.replace("android.widget.Button", "android.widget.TextView")
    assert MUTATIONS[5](text_view, 2, random.Random(1)) is None
    assert MUTATIONS[8](text_view, 2, random.Random(1)) is None


def test_mutation_shifts_bounds_and_preserves_ground_truth_index() -> None:
    mutation = MUTATIONS[0](SAMPLE, 2, random.Random(42))
    assert mutation is not None
    old = parse_hierarchy(SAMPLE)
    new = parse_hierarchy(mutation.new_xml)
    assert new.nodes[2].bounds != old.nodes[2].bounds
    assert mutation.expected_node_index_in_new == 2


def test_scenarios_use_mutation_specific_locators_and_report_drops() -> None:
    skipped: dict[str, dict[str, int]] = {}
    scenarios = build_scenarios([("sample.xml", SAMPLE)], 42, 1, skipped)
    by_class = {item.change_class: item for item in scenarios}
    assert by_class["rename_id"].locator_by == "id"
    assert by_class["remove_id_keep_text"].locator_by == "id"
    assert by_class["change_text"].locator_by == "-android uiautomator"
    assert "move_node" in skipped
    assert skipped["move_node"]["skipped_non_breaking"] == 1


def test_metrics_and_statistics_are_deterministic() -> None:
    scenarios = build_scenarios([("sample.xml", SAMPLE)], 42, 1)
    selected = [item for item in scenarios if item.change_class in {"rename_id", "remove_node"}]
    outcomes = [
        type("Outcome", (), {
            "status": "healed" if item.in_scope else "refused",
            "node_index": item.expected_node_index_in_new,
            "latency_ms": 1.0,
            "candidates_total": 3,
            "candidates_after_narrowing": 1,
            "embedder": "lexical",
        })()
        for item in selected
    ]
    assert all(classify(item, outcome) in {"correct_heal", "safe_refusal"} for item, outcome in zip(selected, outcomes))
    summary = aggregate(selected, {"method": outcomes}, 42)
    assert summary["method"]["counts"]["correct_heal"] >= 1
    assert bootstrap_ci([0.0, 1.0], 42) == bootstrap_ci([0.0, 1.0], 42)
    assert mcnemar_exact([True, False, True], [True, True, False]) == 1.0


def test_metric_rates_report_distinct_scope_denominators() -> None:
    scenarios = build_scenarios([("sample.xml", SAMPLE)], 42, 1)
    selected = [
        next(item for item in scenarios if item.change_class == "rename_id"),
        next(item for item in scenarios if item.change_class == "remove_node"),
    ]
    outcomes = [
        Outcome("healed", 999, 0.0, 1, 1, "lexical"),
        Outcome("refused", None, 0.0, 1, 0, "none"),
    ]

    summary = aggregate(selected, {"method": outcomes}, 42)["method"]

    assert summary["scenario_count"] == 2
    assert summary["in_scope_count"] == 1
    assert summary["out_of_scope_count"] == 1
    assert summary["false_repair_count"] == 1
    assert summary["false_repair_rate"] == 0.5
    assert summary["unsafe_refusal_case_rate"] == 0.0
    assert summary["safe_refusal_count"] == 1
    assert summary["safe_refusal_rate"] == 1.0


def test_threshold_sweep_reports_refusal_rates_and_execution_status(tmp_path, monkeypatch) -> None:
    scenarios = build_scenarios([("sample.xml", SAMPLE)], 42, 1)
    scenarios = [
        next(item for item in scenarios if item.change_class == "rename_id"),
        next(item for item in scenarios if item.change_class == "remove_node"),
    ]

    class FakeProposed:
        def __init__(self, config, embedder, baseline):
            pass

        def solve(self, scenario, old_xml, new_xml):
            return Outcome(
                "healed",
                scenario.expected_node_index_in_new,
                0.0,
                1,
                1,
                "lexical",
            )

    monkeypatch.setattr(threshold_sweep, "Proposed", FakeProposed)
    output = tmp_path / "threshold_sweep.csv"
    threshold_sweep.run_threshold_sweep(scenarios, LexicalEmbedder(), output)

    with output.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 9
    assert rows[0]["in_scope_count"] == "1"
    assert rows[0]["out_of_scope_count"] == "1"
    assert rows[0]["unsafe_refusal_case_count"] == "1"
    assert rows[0]["unsafe_refusal_case_rate"] == "1.0"
    assert rows[0]["safe_refusal_rate"] == "0.0"
    assert rows[0]["post_heal_execution_status"] == "not_run"


def test_baselines_return_common_outcome_shape() -> None:
    scenarios = build_scenarios([("sample.xml", SAMPLE)], 1, 1)
    scenario = next(item for item in scenarios if item.change_class == "rename_id")
    config = HealingConfig(embedder="lexical")
    embedder = LexicalEmbedder()
    methods = [
        ExactLocatorOnly(),
        StructureOnly(config),
        SemanticOnly(config, embedder),
        Proposed(config, embedder, True),
        Proposed(config, embedder, False),
    ]
    for method in methods:
        outcome = method.solve(scenario, scenario.old_xml, scenario.new_xml)
        assert outcome.status in {"healed", "refused"}
        assert outcome.candidates_total >= 0
        assert outcome.candidates_after_narrowing >= 0


def test_end_to_end_smoke_is_reproducible(tmp_path) -> None:
    samples = Path(__file__).resolve().parents[2] / "evaluation" / "samples"
    first = tmp_path / "first"
    second = tmp_path / "second"
    run(samples, first, seed=42, targets_per_screen=3, embedder_name="lexical")
    run(samples, second, seed=42, targets_per_screen=3, embedder_name="lexical")
    expected = {
        "scenarios.jsonl", "results.csv", "summary.json", "summary.md",
        "threshold_sweep.csv", "run_info.json",
    }
    assert {path.name for path in first.iterdir()} == expected
    for name in expected:
        assert (first / name).read_bytes() == (second / name).read_bytes()
    payload = json.loads((first / "summary.json").read_text(encoding="utf-8"))
    assert set(payload["methods"]) == {
        "B0_exact_locator_only", "B1_structure_only", "B2_semantic_only",
        "B3_proposed_with_baseline", "B4_proposed_telemetry_only",
    }
    b0_summary = payload["methods"]["B0_exact_locator_only"]
    assert b0_summary["healing_accuracy"] == 0.0
    assert b0_summary["safe_refusal_rate"] == 1.0
    assert b0_summary["missed_heal_rate"] == 1.0
    with (first / "results.csv").open(encoding="utf-8", newline="") as stream:
        result_rows = list(csv.DictReader(stream))
    b0_rows = [row for row in result_rows if row["method"] == "B0_exact_locator_only"]
    assert b0_rows and all(
        row["original_locator_match_count"] == "0"
        and row["original_locator_status"] == "not_found"
        for row in b0_rows
    )
    with (first / "threshold_sweep.csv").open(encoding="utf-8", newline="") as stream:
        sweep_rows = list(csv.DictReader(stream))
    assert all(row["post_heal_execution_status"] == "not_run" for row in sweep_rows)


def _release_manifest(tmp_path):
    old_xml = tmp_path / "old.xml"
    renamed_xml = tmp_path / "renamed.xml"
    removed_xml = tmp_path / "removed.xml"
    old_xml.write_text(SAMPLE, encoding="utf-8")
    renamed_xml.write_text(SAMPLE.replace("app:id/pay", "app:id/pay_v2"), encoding="utf-8")
    removed_xml.write_text(
        '<hierarchy><node class="android.widget.FrameLayout" bounds="[0,0][500,500]" /></hierarchy>',
        encoding="utf-8",
    )
    shared = {
        "app_name": "test-app",
        "package": "org.example",
        "old_version": "1.0",
        "new_version": "2.0",
        "script_locator": {"by": "id", "value": "app:id/pay"},
    }
    cases = [
        {
            **shared,
            "name": "resource-id-renamed",
            "change_category": "resource_id",
            "old_xml_path": "old.xml",
            "new_xml_path": "renamed.xml",
            "expected_outcome": "heal",
            "expected_new": {"by": "id", "value": "app:id/pay_v2"},
        },
        {
            **shared,
            "name": "element-removed",
            "change_category": "removed",
            "old_xml_path": "old.xml",
            "new_xml_path": "removed.xml",
            "expected_outcome": "refuse",
            "expected_new": None,
        },
    ]
    manifest = tmp_path / "release_pairs.json"
    manifest.write_text(json.dumps(cases), encoding="utf-8")
    return manifest


def test_release_manifest_evaluation_writes_labelled_machine_readable_results(tmp_path) -> None:
    manifest = _release_manifest(tmp_path)
    pairs = load_release_pairs(manifest)
    assert len(pairs) == 2

    output = tmp_path / "evaluation"
    run(
        "evaluation/samples",
        output,
        seed=42,
        targets_per_screen=1,
        embedder_name="lexical",
        release_manifest=manifest,
    )

    with (output / "release_pairs.csv").open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 10
    healed = next(
        row for row in rows
        if row["name"] == "resource-id-renamed"
        and row["method"] == "B3_proposed_with_baseline"
    )
    assert healed["classification"] == "correct_heal"
    assert healed["execution_status"] == "not_run"
    assert healed["execution_verified"] == "False"
    assert healed["original_locator_match_count"] == "0"
    assert healed["original_locator_status"] == "not_found"
    assert healed["app_name"] == "test-app" and healed["old_version"] == "1.0"

    removed = next(
        row for row in rows
        if row["name"] == "element-removed"
        and row["method"] == "B3_proposed_with_baseline"
    )
    assert removed["classification"] == "safe_refusal"

    release_report = json.loads((output / "release_pairs.json").read_text(encoding="utf-8"))
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert release_report["evaluation_mode"] == "offline_hierarchy_only"
    assert release_report["execution_verified"] is False
    assert summary["release_pairs"]["case_count"] == 2
    assert summary["release_pairs"]["methods"]["B3_proposed_with_baseline"]["healing_accuracy"] == 1.0


def test_release_manifest_rejects_missing_labels_and_heal_without_expected_locator(tmp_path) -> None:
    manifest = _release_manifest(tmp_path)
    cases = json.loads(manifest.read_text(encoding="utf-8"))
    cases[0]["expected_new"] = None
    cases[0].pop("app_name")
    manifest.write_text(json.dumps(cases), encoding="utf-8")

    try:
        load_release_pairs(manifest)
    except ValueError as error:
        assert "invalid release manifest case" in str(error)
    else:
        raise AssertionError("incomplete release-pair labels must be rejected")
