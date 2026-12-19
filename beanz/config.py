from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from beanz import MACHINE_MODEL_ID, MACHINE_MODEL_NAME, SCHEMA_VERSION

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "default.json"


class ConfigError(ValueError):
    pass


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(override: str | Path | dict[str, Any] | None = None) -> dict[str, Any]:
    with DEFAULT_CONFIG_PATH.open(encoding="utf-8") as handle:
        config = json.load(handle)
    if isinstance(override, (str, Path)):
        with Path(override).open(encoding="utf-8") as handle:
            override = json.load(handle)
    if override:
        config = deep_merge(config, override)
    errors = validate_config(config)
    if errors:
        raise ConfigError("; ".join(errors))
    return config


def validate_config(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if config.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version: expected {SCHEMA_VERSION}")
    machine = config.get("machine", {})
    if machine.get("model_id") != MACHINE_MODEL_ID:
        errors.append(f"machine.model_id: only {MACHINE_MODEL_ID} is supported")
    if machine.get("display_name") != MACHINE_MODEL_NAME:
        errors.append(f"machine.display_name: only {MACHINE_MODEL_NAME} is supported")
    physics = config.get("physics", {})
    limits = config.get("limits", {})
    hard_maximum = machine.get("hard_max_pressure_bar")
    if not isinstance(hard_maximum, (int, float)) or hard_maximum != 10.0:
        errors.append("machine.hard_max_pressure_bar: Beanz BaristaMasta Bro has a fixed hard maximum of 10 bar")
        hard_maximum = 10.0
    if machine.get("max_pressure_bar", hard_maximum) > hard_maximum:
        errors.append("machine.max_pressure_bar: cannot exceed the 10-bar hard physical maximum")
    if limits.get("max_pressure_target_bar", hard_maximum) > hard_maximum:
        errors.append("limits.max_pressure_target_bar: cannot exceed the 10-bar hard physical maximum")
    pressure_sensor = physics.get("sensor_channels", {}).get("pressure_bar", {})
    if pressure_sensor.get("min") != 0.0 or pressure_sensor.get("max") != hard_maximum:
        errors.append("physics.sensor_channels.pressure_bar: documented sensor range must be [0,10] bar")
    timestep = physics.get("timestep_s", 1)
    if not 0 < timestep <= limits.get("max_physics_timestep_s", 0.01):
        errors.append("physics.timestep_s: must be positive and no greater than 0.010 s")
    rate = physics.get("telemetry_sampling_rate_hz", 0)
    if not limits.get("min_sampling_rate_hz", 0.1) <= rate <= limits.get("max_sampling_rate_hz", 100):
        errors.append("physics.telemetry_sampling_rate_hz: outside the configured supported range")
    if physics.get("pump_time_constant_s", 0) <= 0:
        errors.append("physics.pump_time_constant_s: must be positive")
    for channel, settings in physics.get("sensor_channels", {}).items():
        phi = settings.get("phi", 1)
        if not -1 < phi < 1:
            errors.append(f"physics.sensor_channels.{channel}.phi: must be between -1 and 1")
        if settings.get("sigma", -1) < 0 or settings.get("bound", -1) < 0:
            errors.append(f"physics.sensor_channels.{channel}: sigma and bound must be nonnegative")
        if settings.get("min", 0) > settings.get("max", 0):
            errors.append(f"physics.sensor_channels.{channel}: min must not exceed max")
    return errors


def effective_physics(config: dict[str, Any]) -> dict[str, Any]:
    physics = copy.deepcopy(config["physics"])
    simulation = config["simulation"]
    physics["timestep_s"] = simulation.get("physics_timestep_s", physics["timestep_s"])
    physics["telemetry_sampling_rate_hz"] = simulation.get(
        "telemetry_sampling_rate_hz", physics["telemetry_sampling_rate_hz"]
    )
    errors = validate_config({**config, "physics": physics})
    if errors:
        raise ConfigError("; ".join(errors))
    return physics


def validate_simulation(
    config: dict[str, Any],
    coffee_ids: Iterable[str] = (),
    profile_ids: Iterable[str] = (),
) -> list[str]:
    errors = validate_config(config)
    simulation = config["simulation"]
    limits = config["limits"]
    coffee_ids = set(coffee_ids)
    profile_ids = set(profile_ids)
    households = simulation.get("households")
    if not isinstance(households, int) or not limits["min_households"] <= households <= limits["max_households"]:
        errors.append(f"households: enter a whole number from {limits['min_households']} to {limits['max_households']}")
    minimum = simulation.get("min_people")
    maximum = simulation.get("max_people")
    if not isinstance(minimum, int) or minimum < limits["min_people"]:
        errors.append(f"min_people: must be at least {limits['min_people']}")
    if not isinstance(maximum, int) or maximum > limits["max_people"] or (isinstance(minimum, int) and maximum < minimum):
        errors.append(f"max_people: must be between min_people and {limits['max_people']}")
    try:
        date.fromisoformat(simulation.get("start_date", ""))
    except ValueError:
        errors.append("start_date: use a valid ISO date (YYYY-MM-DD)")
    duration = simulation.get("duration_days")
    if not isinstance(duration, int) or not limits["min_duration_days"] <= duration <= limits["max_duration_days"]:
        errors.append(f"duration_days: enter a whole number from {limits['min_duration_days']} to {limits['max_duration_days']}")
    if not coffee_ids:
        errors.append("coffee catalog: create or import at least one valid coffee before generation")
    if not profile_ids:
        errors.append("profile catalog: create or import at least one valid profile before generation")
    for key, available in (("coffee_weights", coffee_ids), ("profile_weights", profile_ids)):
        weights = simulation.get(key, {})
        unknown = set(weights) - available
        if unknown:
            errors.append(f"{key}: unknown catalog IDs: {', '.join(sorted(unknown))}")
        if any(not isinstance(value, (int, float)) or value < 0 for value in weights.values()):
            errors.append(f"{key}: weights must be nonnegative numbers")
        if available and not any(weights.get(identifier, 1.0) > 0 for identifier in available):
            errors.append(f"{key}: at least one available catalog record must have a positive weight")
    for group in ("fault_probabilities", "transmission"):
        for name, value in simulation.get(group, {}).items():
            if name.endswith("probability") or group == "fault_probabilities":
                if not isinstance(value, (int, float)) or not 0 <= value <= 1:
                    errors.append(f"{group}.{name}: probability must be between 0 and 1")
    if simulation.get("shots_per_user_day_mean", -1) < 0:
        errors.append("shots_per_user_day_mean: must be nonnegative")
    positive_fields = (
        "telemetry_sampling_rate_hz",
        "physics_timestep_s",
        "dose_g",
        "target_beverage_g",
        "basket_volume_ml",
        "water_availability_ml",
        "grind_size_um",
        "tamp_pressure_n",
        "batch_size",
    )
    for field in positive_fields:
        value = simulation.get(field)
        if not isinstance(value, (int, float)) or value <= 0:
            errors.append(f"{field}: must be a positive number")
    if not 0 <= simulation.get("tamp_quality", -1) <= 1:
        errors.append("tamp_quality: must be between 0 and 1")
    if not 0 <= simulation.get("puck_bed_porosity", -1) <= 0.8:
        errors.append("puck_bed_porosity: must be between 0 and 0.8")
    if not 0 <= simulation.get("vienna_weight", -1) <= 1:
        errors.append("vienna_weight: must be between 0 and 1")
    timestep = simulation.get("physics_timestep_s", 1)
    if timestep > limits["max_physics_timestep_s"]:
        errors.append(f"physics_timestep_s: must not exceed {limits['max_physics_timestep_s']} s")
    rate = simulation.get("telemetry_sampling_rate_hz", 0)
    if not limits["min_sampling_rate_hz"] <= rate <= limits["max_sampling_rate_hz"]:
        errors.append("telemetry_sampling_rate_hz: outside the configured supported range")
    if simulation.get("target_beverage_g", 0) > limits["max_beverage_target_g"]:
        errors.append(f"target_beverage_g: must not exceed {limits['max_beverage_target_g']} g")
    if simulation.get("basket_volume_ml", 0) > limits["max_basket_volume_ml"]:
        errors.append(f"basket_volume_ml: must not exceed {limits['max_basket_volume_ml']} mL")
    dayparts = simulation.get("daypart_weights", [])
    hours = config.get("behavior", {}).get("daypart_hours", [])
    if len(dayparts) != len(hours) or not dayparts or any(value < 0 for value in dayparts) or sum(dayparts) <= 0:
        errors.append("daypart_weights: provide one positive-total nonnegative weight per configured daypart hour range")
    if simulation.get("forced_fault_shot_index", -1) < -1:
        errors.append("forced_fault_shot_index: use -1 to disable or a nonnegative deterministic shot index")
    return errors
