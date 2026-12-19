from __future__ import annotations

import copy
import csv
import io
import json
import shutil
import uuid
from pathlib import Path

import pytest

from beanz import MACHINE_MODEL_ID
from beanz.analytics import DashboardFilters
from beanz.catalog import Catalog
from beanz.config import load_config, validate_config
from beanz.dataflow import build_lineage
from beanz.exports import export_table_csv, export_time_series_csv
from beanz.generation import GenerationService
from beanz.lab import LabService, lab_aggregate_csv, lab_time_series_csv
from beanz.manifests import document_hash, latest_manifest
from beanz.processing import layer_state, list_attempts, process_layer
from beanz.rules import RuleStore
from beanz.storage import RunStorage
from beanz.util import parse_utc
from conftest import ROOT


def _copy_catalogs(root: Path) -> None:
    for name in ("coffee", "profiles", "rules"):
        shutil.copytree(ROOT / "data" / name, root / name)


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_sole_model_identity_is_fixed_in_configuration() -> None:
    config = load_config()
    assert config["machine"]["model_id"] == "beanz_baristamasta_bro"
    assert config["machine"]["display_name"] == "Beanz BaristaMasta Bro"
    assert config["machine"]["hard_max_pressure_bar"] == 10.0
    renamed = copy.deepcopy(config)
    renamed["machine"]["display_name"] = "Another variant"
    assert any("display_name" in error for error in validate_config(renamed))
    renamed = copy.deepcopy(config)
    renamed["machine"]["model_id"] = "another_model"
    assert any("model_id" in error for error in validate_config(renamed))


@pytest.fixture
def bronze_run(tmp_path: Path) -> tuple[Path, dict, dict]:
    _copy_catalogs(tmp_path)
    config = load_config({"limits": {"min_duration_days": 1}})
    config["simulation"].update({
        "households": 1,
        "min_people": 1,
        "max_people": 1,
        "duration_days": 2,
        "shots_per_user_day_mean": 5.0,
        "batch_size": 2,
        "telemetry_sampling_rate_hz": 0.2,
        "physics_timestep_s": 0.01,
        "forced_fault_shot_index": 0,
        "forced_fault": "transmission_failure",
    })
    config["simulation"]["fault_probabilities"] = {name: 0.0 for name in config["simulation"]["fault_probabilities"]}
    config["simulation"]["transmission"].update({
        "duplicate_probability": 0.2,
        "retry_probability": 0.1,
        "out_of_order_probability": 0.0,
        "missing_probability": 0.0,
        "malformed_probability": 0.0,
    })
    run = GenerationService(str(tmp_path), config).generate("V8 Bronze fixture", config)
    assert run["counts"]["generated_shots"] >= 2
    assert run["counts"]["missing_transmissions"] >= 1
    assert run["counts"]["received_unique_shots"] >= 1
    return tmp_path, config, run


def test_generation_writes_only_bronze_and_persists_missing_shots(bronze_run: tuple[Path, dict, dict]) -> None:
    root, _, run = bronze_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    counts = run["counts"]
    assert run["completed_stages"] == ["configured", "generation", "bronze"]
    assert counts["curated_shots"] is None
    assert counts["quarantined_records"] is None
    assert counts["transmission_completeness"] is None
    assert storage.count(run_id, "generated_shots") == counts["generated_shots"]
    registry = storage.read_dataset(run_id, "generated_shots")
    assert sum(row["transmission_status"] == "missing" for row in registry) == counts["missing_transmissions"]
    assert sum(row["transmission_status"] == "received" for row in registry) == counts["received_unique_shots"]
    assert all(row["machine_model_id"] == MACHINE_MODEL_ID for row in registry)
    for dataset in ("shots", "telemetry", "findings", "gold_aggregates", "dial_in_summary"):
        assert not storage.dataset_files(run_id, dataset)
    assert not (storage.run_dir(run_id) / "manifests" / "silver_builds").exists()
    assert not (storage.run_dir(run_id) / "manifests" / "gold_builds").exists()
    with pytest.raises(ValueError, match="unavailable/unbuilt"):
        export_time_series_csv(storage, [run_id], {run_id: DashboardFilters()})
    with pytest.raises(ValueError, match="unavailable/unbuilt"):
        export_table_csv(storage, run_id, "gold", "gold_aggregates")
    silver = process_layer(storage, run_id, "silver", "Explicit only")
    assert silver["counts"]["curated_shots"] == counts["received_unique_shots"]
    assert silver["counts"]["curated_shots"] + silver["counts"]["missing_transmissions"] == counts["generated_shots"]
    assert not storage.dataset_files(run_id, "gold_aggregates")
    assert list_attempts(storage, run_id, "gold") == []


def test_processing_attempts_are_immutable_and_failures_restore_current_output(bronze_run: tuple[Path, dict, dict], monkeypatch: pytest.MonkeyPatch) -> None:
    root, _, run = bronze_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    missing_silver = process_layer(storage, run_id, "gold", "No Silver yet")
    assert missing_silver["status"] == "failed"
    assert missing_silver["user_comment"] == "No Silver yet"
    assert missing_silver["errors"]
    assert uuid.UUID(missing_silver["processing_run_id"])
    parse_utc(missing_silver["started_at_utc"])
    parse_utc(missing_silver["ended_at_utc"])
    assert layer_state(storage, run_id, "gold")["current_status"] == "unbuilt"
    assert layer_state(storage, run_id, "gold")["latest_status"] == "failed"

    first = process_layer(storage, run_id, "silver", "First good Silver")
    assert first["status"] in {"completed", "partial"}
    assert first["source_hash"]
    assert first["rule_set_hash"] == document_hash(first["rule_configuration"])
    first_path = storage.run_dir(run_id) / "manifests" / "silver_builds" / f"{first['processing_run_id']}.json"
    first_bytes = first_path.read_bytes()
    shots_before = storage.read_dataset(run_id, "shots")
    current_build = layer_state(storage, run_id, "silver")["current_build_id"]

    store = RuleStore(root)
    active = store.load("silver")
    store.save("silver", active)
    assert layer_state(storage, run_id, "silver")["latest_processing_run_id"] == first["processing_run_id"]

    import beanz.processing as processing_module

    def fail_after_reset(*args, **kwargs):
        storage.reset_dataset(run_id, "shots")
        raise RuntimeError("intentional test failure")

    monkeypatch.setattr(processing_module, "build_silver", fail_after_reset)
    failed = process_layer(storage, run_id, "silver", "Failed rebuild")
    monkeypatch.undo()
    failed_path = storage.run_dir(run_id) / "manifests" / "silver_builds" / f"{failed['processing_run_id']}.json"
    failed_bytes = failed_path.read_bytes()
    state = layer_state(storage, run_id, "silver")
    assert failed["status"] == "failed"
    assert failed["processing_run_id"] != first["processing_run_id"]
    assert state["latest_status"] == "failed"
    assert state["current_status"] == first["status"]
    assert state["current_processing_run_id"] == first["processing_run_id"]
    assert state["current_build_id"] == current_build
    assert storage.read_dataset(run_id, "shots") == shots_before
    assert first_path.read_bytes() == first_bytes

    repeated = process_layer(storage, run_id, "silver", "Later good Silver")
    repeated_shots = storage.read_dataset(run_id, "shots")
    assert repeated["processing_run_id"] not in {first["processing_run_id"], failed["processing_run_id"]}
    assert first_path.read_bytes() == first_bytes
    assert failed_path.read_bytes() == failed_bytes
    assert json.loads(failed_path.read_text(encoding="utf-8"))["user_comment"] == "Failed rebuild"

    def abort_processing(*args, **kwargs):
        raise KeyboardInterrupt()

    monkeypatch.setattr(processing_module, "build_silver", abort_processing)
    with pytest.raises(KeyboardInterrupt):
        process_layer(storage, run_id, "silver", "Aborted rebuild")
    aborted_state = layer_state(storage, run_id, "silver")
    assert aborted_state["latest_status"] == "aborted"
    assert aborted_state["current_processing_run_id"] == repeated["processing_run_id"]
    assert storage.read_dataset(run_id, "shots") == repeated_shots
    assert first_path.read_bytes() == first_bytes
    assert failed_path.read_bytes() == failed_bytes


def test_invalid_attempt_still_captures_source_and_rule_hashes(bronze_run: tuple[Path, dict, dict]) -> None:
    root, _, run = bronze_run
    storage = RunStorage(root)
    invalid = copy.deepcopy(RuleStore(root).load("silver"))
    invalid["version"] = 0
    attempt = process_layer(storage, run["run_id"], "silver", "Invalid version", invalid)
    assert attempt["status"] == "failed"
    assert attempt["source_hash"]
    assert attempt["rule_set_hash"] == document_hash(invalid)
    assert attempt["rule_configuration"] == invalid
    assert attempt["errors"]


def test_lab_is_ephemeral_and_save_is_explicit_bronze_only(catalog_root: Path, config: dict) -> None:
    config["simulation"].update({"telemetry_sampling_rate_hz": 0.5, "physics_timestep_s": 0.01})
    service = LabService(catalog_root, config)
    catalog = Catalog(catalog_root, config)
    coffee = catalog.list_coffees().records[0]
    profile = catalog.list_profiles().records[0]
    before = _snapshot(catalog_root)
    result = service.simulate(coffee["coffee_id"], profile["profile_id"], 42)
    assert not (catalog_root / "runs").exists()
    assert _snapshot(catalog_root) == before
    assert result["silver"]["status"] == "completed"
    assert result["gold"]["status"] == "completed"
    assert result["silver"]["rule_set_version"] == RuleStore(catalog_root).load("silver")["version"]
    assert result["gold"]["configuration_version"] == RuleStore(catalog_root).load("gold")["version"]
    assert result["gold"]["unavailable_outputs"]
    assert {"dose_g", "grind_size_um", "tamp_pressure_n", "tamp_quality", "puck_bed_porosity", "basket_volume_ml", "water_availability_ml"}.issubset(result["shot_inputs"])
    assert all(row["layer"] == "lab" and row["availability"] == "one_shot_scalar_only" for row in result["gold"]["rows"])
    assert all(0 <= row["pressure_bar"] <= 10 for row in result["silver"]["telemetry"] if row["pressure_bar"] is not None)
    aggregate = list(csv.DictReader(io.StringIO(lab_aggregate_csv(result))))
    series = list(csv.DictReader(io.StringIO(lab_time_series_csv(result))))
    assert len(aggregate) == 1
    assert aggregate[0]["layer"] == "lab"
    assert aggregate[0]["run_id"] == result["lab_run_id"]
    assert aggregate[0]["shot_id"] == result["shot_id"]
    assert len(series) == len(result["silver"]["telemetry"])
    assert all(row["layer"] == "lab" and row["run_id"] == result["lab_run_id"] for row in series)
    assert _snapshot(catalog_root) == before

    saved = service.save_to_bronze(result, "Explicit Lab save")
    storage = RunStorage(catalog_root)
    assert saved["status"] == "completed"
    assert saved["counts"]["generated_shots"] == 1
    assert saved["counts"]["curated_shots"] is None
    assert storage.count(saved["run_id"], "receipts") == 1
    assert storage.count(saved["run_id"], "generated_shots") == 1
    assert not storage.dataset_files(saved["run_id"], "shots")
    assert not storage.dataset_files(saved["run_id"], "gold_aggregates")
    assert list_attempts(storage, saved["run_id"]) == []
    silver = process_layer(storage, saved["run_id"], "silver", "Saved Lab explicit Silver")
    assert silver["counts"]["curated_shots"] == 1
    assert list_attempts(storage, saved["run_id"], "gold") == []


def test_data_flow_is_read_only_and_distinguishes_missing_and_failed(bronze_run: tuple[Path, dict, dict]) -> None:
    root, _, run = bronze_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    before = _snapshot(root)
    initial = build_lineage(storage, [run_id], node_limit=20000)
    assert initial["read_only"] is True
    assert _snapshot(root) == before
    missing_ids = {row["shot_event_id"] for row in storage.read_dataset(run_id, "generated_shots") if row["transmission_status"] == "missing"}
    missing_nodes = [node for node in initial["nodes"] if node.get("shot_id") in missing_ids and node["type"] == "shot"]
    assert missing_nodes
    assert all(node["status"] == "missing" for node in missing_nodes)
    assert not [edge for edge in initial["edges"] if edge.get("shot_id") in missing_ids and edge["type"] == "bronze_receipt"]
    assert {node["status"] for node in initial["nodes"] if node["type"] == "current_layer"} == {"unbuilt"}

    silver = process_layer(storage, run_id, "silver", "Lineage Silver")
    gold = process_layer(storage, run_id, "gold", "Lineage Gold")
    invalid = copy.deepcopy(RuleStore(root).load("gold"))
    invalid["version"] = 0
    failed = process_layer(storage, run_id, "gold", "Failed Gold lineage", invalid)
    before = _snapshot(root)
    lineage = build_lineage(storage, [run_id], node_limit=20000)
    assert _snapshot(root) == before
    attempt_nodes = {node["processing_run_id"]: node for node in lineage["nodes"] if node["type"] == "processing_attempt"}
    assert attempt_nodes[silver["processing_run_id"]]["user_comment"] == "Lineage Silver"
    assert attempt_nodes[gold["processing_run_id"]]["user_comment"] == "Lineage Gold"
    assert attempt_nodes[failed["processing_run_id"]]["status"] == "failed"
    assert not [edge for edge in lineage["edges"] if edge.get("processing_run_id") == failed["processing_run_id"] and edge["type"] == "produced_output"]
    assert any(edge["type"] == "silver_source_build" and edge.get("processing_run_id") == gold["processing_run_id"] for edge in lineage["edges"])
    assert layer_state(storage, run_id, "gold")["current_processing_run_id"] == gold["processing_run_id"]
    assert layer_state(storage, run_id, "gold")["latest_status"] == "failed"
    assert latest_manifest(storage, run_id, "gold")["build_id"] == gold["output_build_id"]
    assert not [node for node in lineage["nodes"] if node["layer"] == "silver" and node["type"] == "shot" and node.get("shot_id") in missing_ids]
