"""Dataset loading for offline healing evaluation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class ReleaseLocator(BaseModel):
    """One supported Appium locator in a release-pair manifest."""

    model_config = ConfigDict(extra="forbid")

    by: Literal[
        "id",
        "ID",
        "accessibility id",
        "accessibility_id",
        "ACCESSIBILITY_ID",
        "-android uiautomator",
        "android_uiautomator",
        "ANDROID_UIAUTOMATOR",
        "xpath",
        "XPATH",
    ]
    value: str = Field(min_length=1)


class ReleasePairCase(BaseModel):
    """Required metadata and expected outcome for one labelled app-version pair."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    app_name: str = Field(min_length=1)
    package: str = Field(min_length=1)
    old_version: str = Field(min_length=1)
    new_version: str = Field(min_length=1)
    change_category: str = Field(min_length=1)
    old_xml_path: str = Field(min_length=1)
    new_xml_path: str = Field(min_length=1)
    script_locator: ReleaseLocator
    expected_outcome: Literal["heal", "refuse"]
    expected_new: ReleaseLocator | None

    @model_validator(mode="after")
    def validate_versions(self) -> ReleasePairCase:
        if self.old_version == self.new_version:
            raise ValueError("old_version and new_version must identify different releases")
        if self.expected_outcome == "heal" and self.expected_new is None:
            raise ValueError("expected_new is required when expected_outcome is heal")
        return self


def load_hierarchies(directory: str | Path) -> list[tuple[str, str]]:
    """Load XML hierarchy files in deterministic filename order."""
    root = Path(directory)
    return [(path.name, path.read_text(encoding="utf-8")) for path in sorted(root.glob("*.xml"))]


def load_release_pairs(manifest_json: str | Path) -> list[dict[str, Any]]:
    """Load and validate hand-labelled release-pair scenarios."""
    manifest_path = Path(manifest_json)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("release manifest must be a JSON list")
    result: list[dict[str, Any]] = []
    names: set[str] = set()
    for index, item in enumerate(payload):
        try:
            case = ReleasePairCase.model_validate(item)
        except ValidationError as error:
            raise ValueError(f"invalid release manifest case at index {index}: {error}") from error
        if case.name in names:
            raise ValueError(f"duplicate release manifest case name: {case.name}")
        names.add(case.name)
        for field in ("old_xml_path", "new_xml_path"):
            hierarchy_path = Path(getattr(case, field))
            if not hierarchy_path.is_absolute():
                hierarchy_path = manifest_path.parent / hierarchy_path
            if not hierarchy_path.is_file():
                raise ValueError(
                    f"release manifest case {case.name!r} has no {field}: {hierarchy_path}"
                )
        result.append(case.model_dump(mode="json"))
    return result

