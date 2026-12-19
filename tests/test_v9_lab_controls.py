from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from beanz.catalog import Catalog
from beanz.lab import (
    FAULT_MODE_CONFIGURED,
    FAULT_MODE_NONE,
    FAULT_MODE_SELECTED,
    LabError,
    LabService,
    lab_aggregate_csv,
    lab_fault_options,
    lab_time_series_csv,
)
from beanz.processing import list_attempts
from beanz.storage import RunStorage


def _catalog_ids(root: Path, config: dict) -> tuple[str, str]:
    catalog = Catalog(root, config)
    return catalog.list_coffees().records[0]["coffee_id"], catalog.list_profiles().records[0]["profile_id"]


def _fast_config(config: dict) -> None:
    config["simulation"].update({
        "telemetry_sampling_rate_hz": 0.5,
        "physics_timestep_s": 0.01,
        "forced_fault_shot_index": 0,
        "forced_fault": "channelling",
    })
    config["simulation"]["fault_probabilities"] = {name: 0.0 for name in config["simulation"]["fault_probabilities"]}
    config["simulation"]["fault_probabilities"]["transmission_failure"] = 1.0


def test_lab_fault_modes_inject_exact_controlled_faults(catalog_root: Path, config: dict) -> None:
    _fast_config(config)
    coffee_id, profile_id = _catalog_ids(catalog_root, config)
    service = LabService(catalog_root, config)

    configured = service.simulate(coffee_id, profile_id, 42)
    assert set(configured["ground_truth"]["faults"]) == {"channelling"}
    assert configured["fault_control"]["mode"] == FAULT_MODE_CONFIGURED
    assert configured["fault_control"]["selected_faults"] == []

    none = service.simulate(coffee_id, profile_id, 42, fault_mode=FAULT_MODE_NONE)
    assert none["ground_truth"]["faults"] == []
    assert none["fault_control"]["mode"] == FAULT_MODE_NONE

    selected = service.simulate(
        coffee_id,
        profile_id,
        42,
        fault_mode=FAULT_MODE_SELECTED,
        selected_faults=["scale_disconnection", "poor_tamping", "poor_tamping"],
    )
    assert set(selected["ground_truth"]["faults"]) == {"poor_tamping", "scale_disconnection"}
    assert selected["fault_control"]["selected_faults"] == ["poor_tamping", "scale_disconnection"]
    assert "transmission_failure" not in selected["fault_control"]["available_faults"]
    assert "transmission_failure" not in selected["fault_control"]["configured_probabilities"]
    assert "transmission_failure" not in lab_fault_options(config)

    aggregate = next(csv.DictReader(io.StringIO(lab_aggregate_csv(selected))))
    assert aggregate["fault_mode"] == FAULT_MODE_SELECTED
    assert json.loads(aggregate["selected_faults_json"]) == ["poor_tamping", "scale_disconnection"]
    series = list(csv.DictReader(io.StringIO(lab_time_series_csv(selected))))
    assert series
    assert all(row["fault_mode"] == FAULT_MODE_SELECTED for row in series)
    assert all(json.loads(row["selected_faults_json"]) == ["poor_tamping", "scale_disconnection"] for row in series)

    configured_csv = next(csv.DictReader(io.StringIO(lab_aggregate_csv(configured))))
    assert configured_csv["fault_mode"] == FAULT_MODE_CONFIGURED
    assert json.loads(configured_csv["selected_faults_json"]) == []
    assert "channelling" not in configured_csv["selected_faults_json"]
    assert all(0 <= row["pressure_bar"] <= 10 for row in selected["silver"]["telemetry"] if row["pressure_bar"] is not None)
    assert not (catalog_root / "runs").exists()


def test_lab_fault_control_validation_is_actionable(catalog_root: Path, config: dict) -> None:
    _fast_config(config)
    coffee_id, profile_id = _catalog_ids(catalog_root, config)
    service = LabService(catalog_root, config)

    with pytest.raises(LabError, match="fault_mode"):
        service.simulate(coffee_id, profile_id, 42, fault_mode="invalid")
    with pytest.raises(LabError, match="at least one"):
        service.simulate(coffee_id, profile_id, 42, fault_mode=FAULT_MODE_SELECTED, selected_faults=[])
    with pytest.raises(LabError, match="unsupported"):
        service.simulate(coffee_id, profile_id, 42, fault_mode=FAULT_MODE_SELECTED, selected_faults=["unknown_fault"])
    with pytest.raises(LabError, match="Data Generator"):
        service.simulate(coffee_id, profile_id, 42, fault_mode=FAULT_MODE_SELECTED, selected_faults=["transmission_failure"])
    with pytest.raises(LabError, match="only in selected"):
        service.simulate(coffee_id, profile_id, 42, fault_mode=FAULT_MODE_CONFIGURED, selected_faults=["channelling"])
    with pytest.raises(LabError, match="array"):
        service.simulate(coffee_id, profile_id, 42, fault_mode=FAULT_MODE_SELECTED, selected_faults="channelling")
    with pytest.raises(LabError, match="nonempty string"):
        service.simulate(coffee_id, profile_id, 42, fault_mode=FAULT_MODE_SELECTED, selected_faults=[1])
    assert not (catalog_root / "runs").exists()


def test_lab_fault_control_is_retained_in_explicit_bronze_save(catalog_root: Path, config: dict) -> None:
    _fast_config(config)
    coffee_id, profile_id = _catalog_ids(catalog_root, config)
    service = LabService(catalog_root, config)
    result = service.simulate(
        coffee_id,
        profile_id,
        42,
        fault_mode=FAULT_MODE_SELECTED,
        selected_faults=["channelling", "pressure_sensor_drift"],
    )
    assert not (catalog_root / "runs").exists()
    lab_aggregate_csv(result)
    lab_time_series_csv(result)
    assert not (catalog_root / "runs").exists()

    saved = service.save_to_bronze(result, "V9 controlled Lab shot")
    storage = RunStorage(catalog_root)
    metadata = storage.load_run(saved["run_id"])
    assert metadata["lab"]["fault_control"] == result["fault_control"]
    assert metadata["lab"]["fault_control"]["mode"] == FAULT_MODE_SELECTED
    assert metadata["lab"]["fault_control"]["selected_faults"] == ["channelling", "pressure_sensor_drift"]
    assert set(json.loads(storage.read_dataset(saved["run_id"], "receipts", 1)[0]["payload_json"])["ground_truth"]["faults"]) == {"channelling", "pressure_sensor_drift"}
    assert not storage.dataset_files(saved["run_id"], "shots")
    assert not storage.dataset_files(saved["run_id"], "gold_aggregates")
    assert list_attempts(storage, saved["run_id"]) == []
