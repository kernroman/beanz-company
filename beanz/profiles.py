from __future__ import annotations

import copy
import math
import re
from typing import Any

from beanz import MACHINE_MODEL_ID, SCHEMA_VERSION
from beanz.util import new_id, utc_now

SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")
CONDITION_TYPES = {"elapsed_time", "pressure", "beverage_weight"}
OPERATORS = {">=", "<=", ">", "<"}


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_condition(condition: object, config: dict[str, Any], prefix: str, phase: bool) -> list[str]:
    if not isinstance(condition, dict):
        return [f"{prefix}: each ending condition must be an object"]
    errors: list[str] = []
    kind = condition.get("type")
    if kind not in CONDITION_TYPES:
        errors.append(f"{prefix}.type: supported types are {', '.join(sorted(CONDITION_TYPES))}")
    if condition.get("operator") not in OPERATORS:
        errors.append(f"{prefix}.operator: use >=, <=, >, or <")
    value = condition.get("value")
    if not _number(value):
        errors.append(f"{prefix}.value: enter a finite number")
        return errors
    limits = config["limits"]
    if kind == "elapsed_time":
        maximum = limits["max_phase_duration_s"] if phase else config["physics"]["max_shot_duration_s"]
        if not 0 < value <= maximum:
            errors.append(f"{prefix}.value: duration must be greater than 0 and no more than {maximum} s")
    elif kind == "pressure":
        maximum_pressure = min(limits["max_pressure_target_bar"], config["machine"].get("hard_max_pressure_bar", 10.0))
        if not 0 <= value <= maximum_pressure:
            errors.append(f"{prefix}.value: pressure must be between 0 and {maximum_pressure} bar")
    elif kind == "beverage_weight" and not 0 < value <= limits["max_beverage_target_g"]:
        errors.append(f"{prefix}.value: beverage weight must be between 0 and {limits['max_beverage_target_g']} g")
    return errors


def validate_profile(profile: object, config: dict[str, Any]) -> list[str]:
    if not isinstance(profile, dict):
        return ["profile: expected a JSON object"]
    errors: list[str] = []
    if profile.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version: expected {SCHEMA_VERSION}")
    identifier = profile.get("profile_id")
    if not isinstance(identifier, str) or not SAFE_ID.fullmatch(identifier):
        errors.append("profile_id: use 3-64 lowercase letters, digits, underscores, or hyphens")
    if not isinstance(profile.get("version"), int) or profile.get("version", 0) < 1:
        errors.append("version: must be a positive integer")
    if not str(profile.get("name", "")).strip():
        errors.append("name: required")
    if profile.get("origin") not in {"user", "starter", "derived"}:
        errors.append("origin: use user, starter, or derived")
    if profile.get("machine_model_id") != MACHINE_MODEL_ID:
        errors.append(f"machine_model_id: must be {MACHINE_MODEL_ID}")
    phases = profile.get("phases")
    limits = config["limits"]
    if not isinstance(phases, list) or not limits["min_phases"] <= len(phases) <= limits["max_phases"]:
        errors.append(f"phases: provide {limits['min_phases']}-{limits['max_phases']} ordered phases")
        phases = []
    phase_ids: set[str] = set()
    for index, phase in enumerate(phases, start=1):
        prefix = f"phases[{index}]"
        if not isinstance(phase, dict):
            errors.append(f"{prefix}: expected an object")
            continue
        if phase.get("sequence") != index:
            errors.append(f"{prefix}.sequence: must be {index}")
        phase_id = phase.get("phase_id")
        if not isinstance(phase_id, str) or not SAFE_ID.fullmatch(phase_id):
            errors.append(f"{prefix}.phase_id: use a safe lowercase identifier")
        elif phase_id in phase_ids:
            errors.append(f"{prefix}.phase_id: duplicate phase ID {phase_id}")
        else:
            phase_ids.add(phase_id)
        mode = phase.get("control_mode")
        if mode not in {"pressure", "flow"}:
            errors.append(f"{prefix}.control_mode: use pressure or flow")
        temperature = phase.get("temperature_c")
        if not _number(temperature) or not limits["min_temperature_c"] <= temperature <= limits["max_temperature_c"]:
            errors.append(f"{prefix}.temperature_c: must be {limits['min_temperature_c']}-{limits['max_temperature_c']} °C")
        if mode == "pressure":
            maximum_pressure = min(limits["max_pressure_target_bar"], config["machine"].get("hard_max_pressure_bar", 10.0))
            for field in ("pressure_start_bar", "pressure_end_bar"):
                value = phase.get(field)
                if not _number(value) or not 0 <= value <= maximum_pressure:
                    errors.append(f"{prefix}.{field}: must be 0-{maximum_pressure} bar")
        elif mode == "flow":
            for field in ("flow_start_ml_s", "flow_end_ml_s"):
                value = phase.get(field)
                if not _number(value) or not 0 <= value <= limits["max_flow_target_ml_s"]:
                    errors.append(f"{prefix}.{field}: must be 0-{limits['max_flow_target_ml_s']} mL/s")
        conditions = phase.get("end_conditions")
        if not isinstance(conditions, list) or not conditions:
            errors.append(f"{prefix}.end_conditions: at least one condition is required")
        else:
            for condition_index, condition in enumerate(conditions):
                errors.extend(validate_condition(condition, config, f"{prefix}.end_conditions[{condition_index}]", True))
    shot_conditions = profile.get("shot_end_conditions")
    if not isinstance(shot_conditions, list) or not shot_conditions:
        errors.append("shot_end_conditions: at least one shot-level condition is required")
    else:
        for index, condition in enumerate(shot_conditions):
            errors.extend(validate_condition(condition, config, f"shot_end_conditions[{index}]", False))
    return errors


def create_default_profile(config: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    defaults = config["profile_defaults"]
    now = utc_now()
    identifier = new_id()
    profile = {
        "schema_version": SCHEMA_VERSION,
        "profile_id": identifier,
        "version": 1,
        "name": name or defaults["name"],
        "description": defaults["description"],
        "origin": "user",
        "derived_from": None,
        "created_at_utc": now,
        "updated_at_utc": now,
        "machine_model_id": MACHINE_MODEL_ID,
        "phases": [
            {
                "phase_id": "preinfusion",
                "sequence": 1,
                "control_mode": "flow",
                "temperature_c": defaults["temperature_c"],
                "flow_start_ml_s": defaults["preinfusion_flow_ml_s"],
                "flow_end_ml_s": defaults["preinfusion_flow_ml_s"],
                "end_conditions": [{"type": "elapsed_time", "operator": ">=", "value": defaults["preinfusion_time_s"]}],
            },
            {
                "phase_id": "extraction",
                "sequence": 2,
                "control_mode": "pressure",
                "temperature_c": defaults["temperature_c"],
                "pressure_start_bar": defaults["extraction_pressure_bar"],
                "pressure_end_bar": defaults["extraction_pressure_bar"],
                "end_conditions": [{"type": "elapsed_time", "operator": ">=", "value": defaults["extraction_time_s"]}],
            },
        ],
        "shot_end_conditions": [
            {"type": "beverage_weight", "operator": ">=", "value": defaults["beverage_target_g"]},
            {"type": "elapsed_time", "operator": ">=", "value": defaults["maximum_time_s"]},
        ],
    }
    errors = validate_profile(profile, config)
    if errors:
        raise ValueError("; ".join(errors))
    return profile


def derive_profile(source: dict[str, Any], config: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    errors = validate_profile(source, config)
    if errors:
        raise ValueError("Source profile is invalid: " + "; ".join(errors))
    derived = copy.deepcopy(source)
    now = utc_now()
    derived.update(
        {
            "profile_id": new_id(),
            "version": 1,
            "name": name or f"{source['name']} (derived)",
            "origin": "derived",
            "derived_from": {"profile_id": source["profile_id"], "version": source["version"]},
            "created_at_utc": now,
            "updated_at_utc": now,
        }
    )
    errors = validate_profile(derived, config)
    if errors:
        raise ValueError("; ".join(errors))
    return derived


def ramp_duration(phase: dict[str, Any], config: dict[str, Any]) -> float:
    for condition in phase["end_conditions"]:
        if condition["type"] == "elapsed_time" and condition["operator"] in {">=", ">"}:
            return float(condition["value"])
    return float(config["physics"]["max_shot_duration_s"])


def targets_at(phase: dict[str, Any], phase_elapsed: float, config: dict[str, Any]) -> dict[str, float | str | None]:
    fraction = min(1.0, max(0.0, phase_elapsed / ramp_duration(phase, config)))
    mode = phase["control_mode"]
    if mode == "pressure":
        start = float(phase["pressure_start_bar"])
        end = float(phase["pressure_end_bar"])
        return {
            "control_mode": mode,
            "temperature_c": float(phase["temperature_c"]),
            "pressure_target_bar": start + (end - start) * fraction,
            "flow_target_ml_s": None,
        }
    start = float(phase["flow_start_ml_s"])
    end = float(phase["flow_end_ml_s"])
    return {
        "control_mode": mode,
        "temperature_c": float(phase["temperature_c"]),
        "pressure_target_bar": None,
        "flow_target_ml_s": start + (end - start) * fraction,
    }


def condition_met(condition: dict[str, Any], elapsed: float, pressure_bar: float, beverage_g: float) -> bool:
    values = {"elapsed_time": elapsed, "pressure": pressure_bar, "beverage_weight": beverage_g}
    actual = values[condition["type"]]
    expected = float(condition["value"])
    operator = condition["operator"]
    if operator == ">=":
        return actual >= expected
    if operator == "<=":
        return actual <= expected
    if operator == ">":
        return actual > expected
    return actual < expected
