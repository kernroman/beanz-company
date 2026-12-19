from __future__ import annotations

import copy
import math
import random
import statistics

import pytest

from beanz.config import validate_config
from beanz.physics import AR1Noise, ShotInputs, _resistance_terms, _viscosity, simulate_shot
from beanz.profiles import validate_profile


def test_healthy_standard_shot_and_darcy_invariant(config: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    result = simulate_shot(fixed_profile, shot_inputs, config, noise_seed=42, include_internal_trace=True)
    assert result.summary["outcome"] == "successful"
    assert 25 <= result.summary["duration_s"] <= 40
    assert 18 <= result.ground_truth["extraction_yield_percent"] <= 24
    assert result.summary["final_beverage_g"] == pytest.approx(36, abs=0.1)
    assert result.summary["max_pressure_bar"] <= config["machine"]["max_pressure_bar"]
    assert result.summary["max_flow_ml_s"] <= config["machine"]["max_flow_ml_s"]
    assert result.ground_truth["physics_timestep_s"] <= 0.01
    assert result.internal_trace
    for row in result.internal_trace:
        expected = row["pressure_bar"] * 1e11 / row["resistance_pa_s_m3"]
        assert math.isclose(row["flow_ml_s"], expected, rel_tol=1e-9, abs_tol=1e-9)
    at_ten = min(result.telemetry, key=lambda row: abs(row["elapsed_time_s"] - 10))
    assert 0.8 <= at_ten["flow_ml_s"] <= 2.5


def test_resistance_has_early_fines_and_late_collapse_terms(config: dict, shot_inputs: ShotInputs) -> None:
    physics = config["physics"]
    initial = _resistance_terms(92, 0, 1, shot_inputs, physics)
    early = _resistance_terms(92, 1, 1, shot_inputs, physics)
    late = _resistance_terms(92, 4.2, 1, shot_inputs, physics)
    later = _resistance_terms(92, 4.6, 1, shot_inputs, physics)
    assert early[2] < initial[2]
    assert later[2] > late[2]
    assert all(row[0] > 0 for row in (initial, early, late, later))
    assert _viscosity(80, physics) > _viscosity(95, physics)


def test_telemetry_rate_does_not_change_physical_solution(config: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    results = []
    for rate in (5.0, 20.0):
        configured = copy.deepcopy(config)
        configured["simulation"]["telemetry_sampling_rate_hz"] = rate
        results.append(simulate_shot(fixed_profile, shot_inputs, configured, noise_seed=99))
    slow, fast = results
    assert slow.summary["duration_s"] == fast.summary["duration_s"]
    assert slow.ground_truth["extraction_yield_percent"] == fast.ground_truth["extraction_yield_percent"]
    assert slow.ground_truth["physical_final_beverage_g"] == fast.ground_truth["physical_final_beverage_g"]
    assert len(fast.telemetry) > len(slow.telemetry)


def test_sensor_noise_is_reproducible_bounded_and_authoregressive(config: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    first = simulate_shot(fixed_profile, shot_inputs, config, noise_seed=123)
    second = simulate_shot(fixed_profile, shot_inputs, config, noise_seed=123)
    different = simulate_shot(fixed_profile, shot_inputs, config, noise_seed=124)
    assert first.telemetry == second.telemetry
    assert first.telemetry != different.telemetry
    assert first.ground_truth["extracted_solids_g"] == different.ground_truth["extracted_solids_g"]
    noise = AR1Noise(0.8, 0.05, 100, -1e9, 1e9, random.Random(7))
    values = [noise.next(True)] + [noise.next() for _ in range(5000)]
    lag_correlation = statistics.correlation(values[:-1], values[1:])
    assert lag_correlation > 0.65
    assert statistics.pvariance(values) == pytest.approx(0.05**2 / (1 - 0.8**2), rel=0.2)
    bounded = AR1Noise(0.9, 2.0, 0.1, -1, 1, random.Random(8))
    assert all(-0.1 <= bounded.next() <= 0.1 for _ in range(100))


def test_channelling_and_faults_have_documented_effects(config: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    normal = simulate_shot(fixed_profile, shot_inputs, config, noise_seed=42)
    channelled = simulate_shot(fixed_profile, shot_inputs, config, faults={"channelling"}, noise_seed=42)
    assert channelled.ground_truth["channel_events"]
    assert channelled.summary["max_flow_ml_s"] > normal.summary["max_flow_ml_s"] * 1.5
    assert channelled.ground_truth["extraction_yield_percent"] < normal.ground_truth["extraction_yield_percent"]
    depleted = simulate_shot(fixed_profile, shot_inputs, config, faults={"water_depletion"}, noise_seed=42)
    assert depleted.summary["outcome"] == "aborted"
    assert depleted.summary["end_reason"] == "water_depletion"
    assert depleted.ground_truth["physical_final_beverage_g"] < 36
    disconnected = simulate_shot(fixed_profile, shot_inputs, config, faults={"scale_disconnection"}, noise_seed=42)
    assert all(row["beverage_weight_g"] is None for row in disconnected.telemetry)
    assert disconnected.ground_truth["physical_final_beverage_g"] == normal.ground_truth["physical_final_beverage_g"]
    empty = simulate_shot(fixed_profile, shot_inputs, config, faults={"empty_tank"}, noise_seed=42)
    assert empty.summary["outcome"] == "failed"
    assert len(empty.telemetry) == 1


def test_sensor_drift_changes_observations_not_latent_state(config: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    normal = simulate_shot(fixed_profile, shot_inputs, config, noise_seed=42)
    drifted = simulate_shot(fixed_profile, shot_inputs, config, faults={"temperature_sensor_drift", "pressure_sensor_drift"}, noise_seed=42)
    assert drifted.telemetry != normal.telemetry
    assert drifted.ground_truth["diagnostic_trace"] == normal.ground_truth["diagnostic_trace"]
    assert drifted.ground_truth["extraction_yield_percent"] == normal.ground_truth["extraction_yield_percent"]


def test_phase_transitions_final_hold_and_max_duration(config: dict, flow_profile: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    result = simulate_shot(flow_profile, shot_inputs, config, noise_seed=42)
    assert {"preinfusion", "declining_pressure"}.issubset({row["phase_id"] for row in result.telemetry})
    assert result.summary["duration_s"] <= config["physics"]["max_shot_duration_s"]
    configured = copy.deepcopy(config)
    configured["physics"]["max_shot_duration_s"] = 5.0
    profile = copy.deepcopy(fixed_profile)
    profile["shot_end_conditions"] = [{"type": "beverage_weight", "operator": ">=", "value": 36}]
    limited = simulate_shot(profile, shot_inputs, configured, noise_seed=42)
    assert limited.summary["end_reason"] == "max_duration"
    assert limited.summary["outcome"] == "aborted"
    assert limited.summary["duration_s"] <= 5.0


def test_physical_mass_balance_and_monotonicity(config: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    result = simulate_shot(fixed_profile, shot_inputs, config, noise_seed=42)
    truth = result.ground_truth
    expected = truth["cumulative_water_g"] - truth["retained_water_g"] + truth["extracted_solids_g"] - truth["leaked_water_g"]
    assert truth["physical_final_beverage_g"] == pytest.approx(expected, abs=1e-9)
    weights = [row["beverage_weight_g"] for row in truth["diagnostic_trace"]]
    assert all(later >= earlier - 1e-9 for earlier, later in zip(weights, weights[1:]))
    yields = [row["extracted_solids_g"] for row in truth["diagnostic_trace"]]
    assert all(later >= earlier for earlier, later in zip(yields, yields[1:]))


def test_hard_ten_bar_cap_applies_to_targets_physics_ripple_and_sensors(config: dict, fixed_profile: dict, shot_inputs: ShotInputs) -> None:
    assert config["machine"]["hard_max_pressure_bar"] == 10.0
    assert config["physics"]["sensor_channels"]["pressure_bar"]["max"] == 10.0
    invalid = copy.deepcopy(fixed_profile)
    invalid["phases"][0]["pressure_start_bar"] = 10.1
    invalid["phases"][0]["pressure_end_bar"] = 10.1
    assert any("pressure_start_bar" in error for error in validate_profile(invalid, config))
    configured = copy.deepcopy(config)
    configured["machine"]["hard_max_pressure_bar"] = 11.0
    configured["machine"]["max_pressure_bar"] = 11.0
    assert any("hard maximum" in error for error in validate_config(configured))
    configured = copy.deepcopy(config)
    configured["physics"]["pump_ripple_amplitude_bar"] = 2.0
    profile = copy.deepcopy(fixed_profile)
    profile["phases"][0]["pressure_start_bar"] = 10.0
    profile["phases"][0]["pressure_end_bar"] = 10.0
    result = simulate_shot(profile, shot_inputs, configured, faults={"pressure_sensor_drift"}, noise_seed=42, include_internal_trace=True)
    assert result.internal_trace
    assert all(0 <= row["pressure_bar"] <= 10.0 for row in result.internal_trace)
    assert all(0 <= row["pump_command_bar"] <= 10.0 for row in result.internal_trace)
    assert all(0 <= row["pressure_bar"] <= 10.0 for row in result.telemetry if row["pressure_bar"] is not None)
