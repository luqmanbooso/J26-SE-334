"""Versioned payloads C1 hands to the other components (NFR-08).

    c1.event/1         one entry of the perturbation event log   -> C2 analysis, attribution
    c1.attribution/1   failure attribution report                -> C3 / C4, desktop report
    c4.journey/1       owned by C4; written by EnvironmentAttributionEngine.export_c4_seed()

The JSON Schemas in contracts/ are generated from these models:

    python -m core.contracts        # rewrites contracts/*.schema.json
"""
import json
import os
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

EVENT_SCHEMA = "c1.event/1"
ATTRIBUTION_SCHEMA = "c1.attribution/1"
CONTRACTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "contracts")


class HostOverhead(BaseModel):
    cpu_percent: float
    process_mem_percent: float
    mem_percent: float = Field(description="Memory use of the whole host, not of C1.")
    compliant: bool


class PerturbationEvent(BaseModel):
    """One timestamped entry of the environment timeline."""
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["c1.event/1"] = EVENT_SCHEMA   # absent in logs written before 27 Dec 2026
    event_id: Optional[str] = Field(
        default=None, description="Names this event in C3's captures and C4's traces. Absent before 2 Jan 2027.")
    epoch_ms: int = Field(description="Host clock, milliseconds since the Unix epoch.")
    timestamp: str = Field(description="Same instant, ISO 8601 local time.")
    category: str = Field(description="Stressor family and kind, e.g. NETWORK_LATENCY, SYSTEM_CPU, APP_TELEMETRY.")
    action: str
    parameters: Dict[str, Any]
    status: str = Field(description="APPLIED, FAILED, FAILED_AT_MODEM, OBSERVED or FAILURE_SIGNAL.")
    injection_latency_ms: float
    latency_compliant: bool
    host_overhead: HostOverhead
    telemetry: Dict[str, Any] = {}


class Attribution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failure_id: str
    failure_type: Optional[str]
    component_impacted: str
    primary_trigger: str = Field(description="Action of the blamed event, or UNCLASSIFIED_ENVIRONMENTAL_VARIATION.")
    confidence: float = Field(ge=0.0, le=1.0, description="Rule-based score, not a calibrated probability.")
    compound_stress_factors: List[str]
    root_cause_explanation: str
    recommended_mitigation: str
    attribution_basis: Literal["causality_window", "active_stressor", "latent_lifecycle", "session_fallback", "none"]
    trigger_event_id: Optional[str] = Field(default=None, description="event_id of the blamed event.")
    trigger_parameters: Dict[str, Any] = Field(default={}, description="Parameters the blamed event was logged with.")


class AttributionReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["c1.attribution/1"] = ATTRIBUTION_SCHEMA
    analysis_timestamp: str
    total_failures_analyzed: int
    attributed_failures_count: int
    attributions: List[Attribution]


PUBLISHED = {
    "c1.event.schema.json": PerturbationEvent,
    "c1.attribution.schema.json": AttributionReport,
}


def published_schema(model: type) -> str:
    return json.dumps(model.model_json_schema(), indent=2) + "\n"


def write_schemas(directory: str = CONTRACTS_DIR) -> None:
    os.makedirs(directory, exist_ok=True)
    for name, model in PUBLISHED.items():
        with open(os.path.join(directory, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(published_schema(model))
        print(f"[+] {os.path.join(directory, name)}")


if __name__ == "__main__":
    write_schemas()
