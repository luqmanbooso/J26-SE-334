"""Confidence-threshold sweep for the proposed healing method."""

from __future__ import annotations

import csv
from pathlib import Path

from c4.healing.models import HealingConfig
from .baselines import Proposed
from .scenario_builder import Scenario

SWEEP_FIELDS = (
    "threshold",
    "scenario_count",
    "in_scope_count",
    "out_of_scope_count",
    "correct_heal_count",
    "accuracy",
    "missed_heal_count",
    "missed_heal_rate",
    "false_repair_count",
    "false_repair_rate",
    "unsafe_refusal_case_count",
    "unsafe_refusal_case_rate",
    "safe_refusal_count",
    "safe_refusal_rate",
    "post_heal_execution_status",
)


def run_threshold_sweep(
    scenarios: list[Scenario],
    embedder,
    output: str | Path,
    *,
    seed: int = 42,
) -> None:
    """Evaluate B3 at thresholds from 0.30 through 0.70."""
    from .metrics import classify

    rows: list[dict[str, object]] = []
    for step in range(9):
        threshold = 0.30 + step * 0.05
        config = HealingConfig(embedder=embedder.name, confidence_threshold=threshold)
        method = Proposed(config, embedder, True)
        outcomes = [method.solve(item, item.old_xml, item.new_xml) for item in scenarios]
        labels = [classify(item, outcome) for item, outcome in zip(scenarios, outcomes)]
        in_scope = sum(item.in_scope for item in scenarios)
        out_scope = len(scenarios) - in_scope
        correct = sum(label == "correct_heal" for label in labels)
        false = sum(label == "false_repair" for label in labels)
        unsafe_refusals = sum(
            label == "false_repair" and not item.in_scope
            for item, label in zip(scenarios, labels)
        )
        safe_refusals = sum(label == "safe_refusal" for label in labels)
        rows.append({
            "threshold": f"{threshold:.2f}",
            "scenario_count": len(scenarios),
            "in_scope_count": in_scope,
            "out_of_scope_count": out_scope,
            "correct_heal_count": correct,
            "accuracy": correct / in_scope if in_scope else 0.0,
            "missed_heal_count": sum(label == "missed_heal" for label in labels),
            "missed_heal_rate": (
                sum(label == "missed_heal" for label in labels) / in_scope
                if in_scope else 0.0
            ),
            "false_repair_count": false,
            "false_repair_rate": false / len(scenarios) if scenarios else 0.0,
            "unsafe_refusal_case_count": unsafe_refusals,
            "unsafe_refusal_case_rate": unsafe_refusals / out_scope if out_scope else 0.0,
            "safe_refusal_count": safe_refusals,
            "safe_refusal_rate": safe_refusals / out_scope if out_scope else 0.0,
            "post_heal_execution_status": "not_run",
        })
    with Path(output).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=SWEEP_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

