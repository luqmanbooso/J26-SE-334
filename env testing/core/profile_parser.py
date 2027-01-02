import os
import json
from typing import Dict, Any, Optional, Tuple
import yaml

class ProfileValidationError(Exception):
    """Raised when an environmental stress profile violates schema constraints."""
    pass

class ProfileParser:
    """Parses and validates structured YAML and JSON environmental stress profiles.
    
    Implements specification defined in HEART Proposal Section 5 (Functional Requirements).
    """

    ALLOWED_THERMAL_STATES = {"None", "Normal", "Warn", "Critical"}
    KNOWN_FIELDS = {
        "name", "description", "targetModule", "cpuStress", "ramStress", "diskIo", "latency",
        "packetLoss", "dnsFailure", "thermalState", "networkProfile", "interruptionType",
        "interruptionFreq", "locale", "localePackage", "timeline", "seed",
    }
    # networkProfile is a free-text label ("3G Slow", "2G / EDGE", "Cellular Dead Zone"). First
    # matching row wins; the slower network comes first in labels that name several.
    _NETWORK_LABELS = (
        (("edge", "2g", "gprs"), ("bandwidth", {"profile": "edge"})),
        (("dead zone", "offline", "airplane"), ("network_mode", {"mode": "offline"})),
        (("3g", "hspa", "hsdpa", "umts"), ("bandwidth", {"profile": "hsdpa"})),
        (("4g", "5g", "lte"), ("bandwidth", {"profile": "lte"})),
    )
    _NOMINAL_NETWORK_LABELS = {"", "none", "nominal", "normal", "unthrottled", "full", "wifi", "wi-fi"}

    @classmethod
    def resolve_network_profile(cls, label: Any) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Maps a networkProfile label to (action, params), or None for a nominal/unknown label."""
        text = str(label or "").strip().lower()
        for words, target in cls._NETWORK_LABELS:
            if any(w in text for w in words):
                return target[0], dict(target[1])
        return None

    @classmethod
    def is_known_network_profile(cls, label: Any) -> bool:
        return (str(label or "").strip().lower() in cls._NOMINAL_NETWORK_LABELS
                or cls.resolve_network_profile(label) is not None)

    @classmethod
    def parse_file(cls, filepath: str) -> Dict[str, Any]:
        """Loads and parses a stress profile from a YAML or JSON file."""
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Profile configuration file not found: {filepath}")

        ext = os.path.splitext(filepath)[1].lower()
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()

        if ext in [".yaml", ".yml"]:
            return cls.parse_yaml_string(content)
        elif ext == ".json":
            return cls.parse_json_string(content)
        else:
            raise ProfileValidationError(f"Unsupported profile extension: '{ext}'. Must be .yaml, .yml, or .json")

    @classmethod
    def parse_yaml_string(cls, yaml_content: str) -> Dict[str, Any]:
        """Parses and validates YAML string."""
        try:
            data = yaml.safe_load(yaml_content)
        except Exception as e:
            raise ProfileValidationError(f"YAML parsing error: {str(e)}")

        if not isinstance(data, dict):
            raise ProfileValidationError("Profile configuration must be a key-value mapping.")

        return cls.validate_schema(data)

    @classmethod
    def parse_json_string(cls, json_content: str) -> Dict[str, Any]:
        """Parses and validates JSON string."""
        try:
            data = json.loads(json_content)
        except Exception as e:
            raise ProfileValidationError(f"JSON parsing error: {str(e)}")

        if not isinstance(data, dict):
            raise ProfileValidationError("Profile configuration must be a key-value mapping.")

        return cls.validate_schema(data)

    @classmethod
    def validate_schema(cls, raw: Dict[str, Any]) -> Dict[str, Any]:
        """Validates stress profile fields and types against HEART specifications."""
        profile: Dict[str, Any] = {
            "name": str(raw.get("name", "Custom Stress Profile")),
            "description": str(raw.get("description", "")),
            "targetModule": str(raw.get("targetModule", "Checkout Service")),
            "cpuStress": int(raw.get("cpuStress", 0)),
            "ramStress": int(raw.get("ramStress", 0)),
            "diskIo": int(raw.get("diskIo", 0)),
            "latency": int(raw.get("latency", 0)),
            "packetLoss": int(raw.get("packetLoss", 0)),
            "dnsFailure": bool(raw.get("dnsFailure", False)),
            "thermalState": str(raw.get("thermalState", "None")),
            "networkProfile": str(raw.get("networkProfile", "Nominal")),
            "interruptionType": str(raw.get("interruptionType", "None")),
            "interruptionFreq": int(raw.get("interruptionFreq", 0)),
            "locale": str(raw.get("locale") or ""),
            "localePackage": str(raw.get("localePackage") or ""),
        }
        if raw.get("seed") is not None:   # makes packet loss and interruption schedules repeatable
            try:
                profile["seed"] = int(raw["seed"])
            except (TypeError, ValueError):
                raise ProfileValidationError(f"seed must be an integer, got {raw['seed']!r}")

        # Range checks
        if not (0 <= profile["cpuStress"] <= 100):
            raise ProfileValidationError(f"cpuStress must be between 0 and 100, got {profile['cpuStress']}")

        if not (0 <= profile["ramStress"] <= 100):
            raise ProfileValidationError(f"ramStress must be between 0 and 100, got {profile['ramStress']}")

        if not (0 <= profile["latency"] <= 10000):
            raise ProfileValidationError(f"latency must be between 0 and 10000 ms, got {profile['latency']}")

        if not (0 <= profile["packetLoss"] <= 100):
            raise ProfileValidationError(f"packetLoss must be between 0 and 100 %, got {profile['packetLoss']}")

        if not (0 <= profile["interruptionFreq"] <= 30):
            raise ProfileValidationError(
                f"interruptionFreq is interruptions per minute, 0-30 (one every 2 s at most), got {profile['interruptionFreq']}")

        if profile["thermalState"] not in cls.ALLOWED_THERMAL_STATES:
            raise ProfileValidationError(
                f"thermalState '{profile['thermalState']}' invalid. Allowed: {cls.ALLOWED_THERMAL_STATES}"
            )

        raw_timeline = raw.get("timeline")
        if raw_timeline is not None:
            if not isinstance(raw_timeline, list):
                raise ProfileValidationError("'timeline' must be a list of scheduled event objects.")
            normalized_timeline = []
            for idx, item in enumerate(raw_timeline):
                if not isinstance(item, dict) or not item.get("action"):
                    raise ProfileValidationError(f"Timeline entry #{idx} must be a dict with 'action'.")
                offset_ms = item.get("offset_ms")
                if offset_ms is None:
                    offset_ms = int(float(item.get("offset_sec", 0.0)) * 1000)
                offset_ms = int(offset_ms)
                if offset_ms < 0:
                    raise ProfileValidationError(f"Timeline entry #{idx} offset_ms cannot be negative.")
                normalized_timeline.append({
                    "offset_ms": offset_ms,
                    "step": str(item.get("step", "IMMEDIATE")).upper(),
                    "action": str(item["action"]),
                    "params": dict(item.get("params") or {}),
                })
            normalized_timeline.sort(key=lambda e: e["offset_ms"])
            profile["timeline"] = normalized_timeline

        return profile

    @classmethod
    def compile_timeline(cls, raw: Dict[str, Any]) -> list:
        """Compiles a YAML/JSON stress profile into an ordered executable event timeline."""
        validated = cls.validate_schema(raw)
        if validated.get("timeline"):
            return list(validated["timeline"])

        timeline = []
        seed = {"seed": validated["seed"]} if "seed" in validated else {}
        if validated["cpuStress"] > 0:
            timeline.append({"offset_ms": 0, "step": "PRE_INPUT", "action": "cpu", "params": {"target_pct": validated["cpuStress"]}})
        if validated["ramStress"] > 0:
            timeline.append({"offset_ms": 0, "step": "PRE_INPUT", "action": "ram", "params": {"pressure_pct": validated["ramStress"]}})
        if validated["diskIo"] > 0:
            timeline.append({"offset_ms": 0, "step": "PRE_INPUT", "action": "disk_io", "params": {"duration_mb": max(10, validated["diskIo"] // 2)}})
        if validated["thermalState"] != "None":
            timeline.append({"offset_ms": 50, "step": "PRE_INPUT", "action": "thermal", "params": {"state": validated["thermalState"]}})
        if validated["latency"] > 0:
            timeline.append({"offset_ms": 100, "step": "MID_TRANSACTION", "action": "latency", "params": {"latency_ms": validated["latency"]}})
        if validated["packetLoss"] > 0:
            timeline.append({"offset_ms": 100, "step": "MID_TRANSACTION", "action": "packet_loss", "params": {"loss_pct": validated["packetLoss"], **seed}})
        if validated["dnsFailure"]:
            timeline.append({"offset_ms": 150, "step": "MID_TRANSACTION", "action": "dns_fail", "params": {"enabled": True}})
        net = cls.resolve_network_profile(validated["networkProfile"])
        if net:
            timeline.append({"offset_ms": 100, "step": "MID_TRANSACTION", "action": net[0], "params": net[1]})
        itype = validated["interruptionType"]
        sched_kinds = []
        if validated["interruptionFreq"] > 0:
            from stressors.interruption_stressor import InterruptionStressor
            sched_kinds = InterruptionStressor.schedule_kinds(itype)
        if sched_kinds:  # interruptionFreq: a repeating schedule replaces the one-shot interruptions
            timeline.append({"offset_ms": 200, "step": "ASYNC_WAIT", "action": "interruption_schedule",
                             "params": {"kinds": sched_kinds, "per_minute": validated["interruptionFreq"], **seed}})
            itype = ""
        if "Call" in itype:
            timeline.append({"offset_ms": 200, "step": "ASYNC_WAIT", "action": "call", "params": {"phone_number": "15555215554"}})
        if "Low Battery" in itype:
            timeline.append({"offset_ms": 200, "step": "PRE_INPUT", "action": "battery", "params": {"level": 3, "unplugged": True}})
        if "LMK" in itype:
            timeline.append({"offset_ms": 250, "step": "ASYNC_WAIT", "action": "ram", "params": {"pressure_pct": 95}})
        if "SMS" in itype or "Notification" in itype:
            timeline.append({"offset_ms": 200, "step": "ASYNC_WAIT", "action": "sms", "params": {"message": "One-Time Passcode: 882910"}})
        if "Airplane" in itype:
            timeline.append({"offset_ms": 300, "step": "MID_TRANSACTION", "action": "network_mode", "params": {"mode": "offline"}})
        if validated["locale"]:
            loc_params = {"locale": validated["locale"]}
            if validated["localePackage"]:
                loc_params["package_name"] = validated["localePackage"]
            timeline.append({"offset_ms": 0, "step": "PRE_INPUT", "action": "locale", "params": loc_params})
        return timeline

    @classmethod
    def to_yaml_string(cls, profile: Dict[str, Any]) -> str:
        """Serializes a validated profile to formatted YAML string."""
        validated = cls.validate_schema(profile)
        return yaml.dump(validated, default_flow_style=False, sort_keys=False)
