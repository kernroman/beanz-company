from __future__ import annotations

import copy
import csv
import io
import json
import shutil
from pathlib import Path

import pytest

from beanz import MACHINE_MODEL_ID, SCHEMA_VERSION
from beanz.analytics import Analytics, DashboardFilters
from beanz.config import load_config
from beanz.exports import TIME_SERIES_COLUMNS, combine_csv, export_aggregate_csv, export_bronze_aggregate_csv, export_bronze_time_series_csv, export_table_csv, export_time_series_csv
from beanz.generation import GenerationService
from beanz.gold import gold_rows
from beanz.manifests import document_hash, latest_manifest
from beanz.processing import process_layer
from beanz.reports import generate_html_report
from beanz.rules import RuleStore
from beanz.silver import preview_silver
from beanz.storage import RunStorage
from conftest import ROOT


@pytest.fixture(scope="module")
def small_run(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict, dict]:
    root = tmp_path_factory.mktemp("beanz-integration")
    shutil.copytree(ROOT / "data" / "coffee", root / "coffee")
    shutil.copytree(ROOT / "data" / "profiles", root / "profiles")
    shutil.copytree(ROOT / "data" / "rules", root / "rules")
    config = load_config({"limits": {"min_duration_days": 1}})
    simulation = config["simulation"]
    simulation.update({
        "households": 2,
        "min_people": 2,
        "max_people": 2,
        "duration_days": 2,
        "shots_per_user_day_mean": 2.0,
        "batch_size": 2,
    })
    simulation["fault_probabilities"] = {name: 0.0 for name in simulation["fault_probabilities"]}
    simulation["fault_probabilities"].update({"channelling": 0.2, "scale_disconnection": 0.1})
    simulation["transmission"].update({
        "duplicate_probability": 0.5,
        "retry_probability": 0.4,
        "out_of_order_probability": 1.0,
        "missing_probability": 0.1,
        "malformed_probability": 0.0,
    })
    run = GenerationService(str(root), config).generate("Integration run", config)
    storage = RunStorage(root)
    assert run["counts"]["curated_shots"] is None
    assert run["counts"]["quarantined_records"] is None
    assert not storage.dataset_files(run["run_id"], "shots")
    assert not storage.dataset_files(run["run_id"], "gold_aggregates")
    assert not (storage.run_dir(run["run_id"]) / "manifests" / "silver_builds").exists()
    assert not (storage.run_dir(run["run_id"]) / "manifests" / "gold_builds").exists()
    process_layer(storage, run["run_id"], "silver", "Integration fixture Silver")
    process_layer(storage, run["run_id"], "gold", "Integration fixture Gold")
    return root, config, storage.load_run(run["run_id"])


def test_generation_counts_identities_and_catalog_references(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    storage = RunStorage(root)
    run = storage.load_run(run["run_id"])
    counts = run["counts"]
    assert run["status"] == "completed"
    assert counts["generated_shots"] > 0
    assert counts["duplicates"] > 0
    assert counts["missing_transmissions"] > 0
    assert counts["curated_shots"] + counts["missing_transmissions"] == counts["generated_shots"]
    assert counts["received_unique_shots"] == counts["curated_shots"]
    assert storage.count(run["run_id"], "receipts") > counts["curated_shots"]
    machines = storage.read_dataset(run["run_id"], "machines")
    households = storage.read_dataset(run["run_id"], "households")
    users = storage.read_dataset(run["run_id"], "users")
    assert len(machines) == len(households) == 2
    assert all(row["machine_model_id"] == MACHINE_MODEL_ID and row["machine_model_name"] == "Beanz BaristaMasta Bro" for row in machines)
    assert all(sum(machine["household_id"] == row["household_id"] for machine in machines) == 1 for row in households)
    assert all(any(user["household_id"] == row["household_id"] for user in users) for row in households)
    snapshots = run["catalog_snapshots"]
    for shot in storage.read_dataset(run["run_id"], "shots"):
        assert f"{shot['profile_id']}:v{shot['profile_version']}" in snapshots["profiles"]
        assert shot["coffee_id"] in snapshots["coffees"]
        assert shot["machine_model_id"] == MACHINE_MODEL_ID


def test_telemetry_is_sorted_and_missing_shots_stay_missing(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    shots = storage.read_dataset(run_id, "shots")
    identifiers = {row["shot_event_id"] for row in shots}
    assert len(identifiers) == len(shots)
    grouped: dict[str, list[dict]] = {identifier: [] for identifier in identifiers}
    for batch in storage.iter_dataset(run_id, "telemetry"):
        for row in batch:
            grouped[row["shot_event_id"]].append(row)
    for rows in grouped.values():
        elapsed = [row["elapsed_time_s"] for row in rows]
        assert elapsed == sorted(elapsed)
        assert len({row["sample_index"] for row in rows}) == len(rows)
    received_ids = {row["shot_event_id"] for row in storage.read_dataset(run_id, "receipts")}
    assert identifiers.issubset(received_ids)


def test_explicit_processing_is_idempotent_with_new_attempt_ids(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    before = {name: storage.read_dataset(run_id, name) for name in ("shots", "telemetry", "findings", "gold_aggregates", "dial_in_sequences", "dial_in_summary")}
    previous_silver = run["processing"]["silver"]["latest_processing_run_id"]
    previous_gold = run["processing"]["gold"]["latest_processing_run_id"]
    silver = process_layer(storage, run_id, "silver", "Repeated explicit Silver")
    gold = process_layer(storage, run_id, "gold", "Repeated explicit Gold")
    after = {name: storage.read_dataset(run_id, name) for name in before}
    assert before == after
    assert silver["processing_run_id"] != previous_silver
    assert gold["processing_run_id"] != previous_gold
    assert silver["user_comment"] == "Repeated explicit Silver"
    assert gold["user_comment"] == "Repeated explicit Gold"
    assert silver["counts"]["curated_shots"] == storage.count(run_id, "shots")


def test_same_seed_reproduces_payloads_shots_and_sensor_noise(small_run: tuple[Path, dict, dict]) -> None:
    root, config, first = small_run
    storage = RunStorage(root)
    second = GenerationService(str(root), config).generate("Repeated integration run", config)
    process_layer(storage, second["run_id"], "silver", "Reproducibility fixture")
    assert first["run_id"] != second["run_id"]
    def receipts(run_id: str) -> list[tuple]:
        return sorted(
            (row["receipt_id"], row["shot_event_id"], row["arrival_sequence"], row["retry_number"], row["payload_json"])
            for row in storage.read_dataset(run_id, "receipts")
        )
    assert receipts(first["run_id"]) == receipts(second["run_id"])
    def shots(run_id: str) -> list[dict]:
        return sorted(({key: value for key, value in row.items() if key != "run_id"} for row in storage.read_dataset(run_id, "shots")), key=lambda row: row["shot_event_id"])
    assert shots(first["run_id"]) == shots(second["run_id"])
    def telemetry(run_id: str) -> list[dict]:
        rows = ({key: value for key, value in row.items() if key != "run_id"} for row in storage.read_dataset(run_id, "telemetry"))
        return sorted(rows, key=lambda row: (row["shot_event_id"], row["sample_index"]))
    assert telemetry(first["run_id"]) == telemetry(second["run_id"])


def test_filters_analytics_drilldown_and_diagnostics(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    analytics = Analytics(RunStorage(root), run["run_id"])
    assert analytics.kpis()["shot_count"] == analytics.run["counts"]["curated_shots"]
    first = analytics.filtered_shots(limit=1)[0]
    filters = DashboardFilters(city=first["city"], household_size=first["household_size"], profile_id=first["profile_id"])
    filtered = analytics.filtered_shots(filters)
    assert filtered
    assert all(row["city"] == first["city"] and row["household_size"] == first["household_size"] and row["profile_id"] == first["profile_id"] for row in filtered)
    assert analytics.map_points(filters)
    detail = analytics.shot_detail(first["shot_event_id"])
    assert detail["ground_truth"] is None
    assert detail["latent_telemetry"] == []
    diagnostic = analytics.shot_detail(first["shot_event_id"], include_ground_truth=True)
    assert diagnostic["ground_truth"] is not None
    assert diagnostic["latent_telemetry"]
    assert diagnostic["profile"]["profile_id"] == first["profile_id"]
    for sequence in analytics.dial_in_sequences():
        assert sequence["attempts_to_sweet_spot"] is None
        assert sequence["censored"] is None
    for sequence in analytics.storage.read_dataset(run["run_id"], "dial_in_summary"):
        assert sequence["censored"] == (not sequence["sweet_spot_reached"])
        if sequence["censored"]:
            assert sequence["attempts_to_sweet_spot"] is None


def test_csv_exports_and_html_report(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    analytics = Analytics(storage, run_id)
    shot = analytics.filtered_shots(limit=1)[0]
    filters = {run_id: DashboardFilters(shot_id=shot["shot_event_id"])}
    content = export_time_series_csv(storage, [run_id], filters)
    reader = csv.DictReader(io.StringIO(content))
    assert reader.fieldnames == TIME_SERIES_COLUMNS
    rows = list(reader)
    expected_samples = sum(1 for batch in storage.iter_dataset(run_id, "telemetry") for row in batch if row["shot_event_id"] == shot["shot_event_id"])
    assert len(rows) == expected_samples
    assert all(row["layer"] == "silver" and row["run_id"] == run_id and row["shot_id"] == shot["shot_event_id"] for row in rows)
    assert all(row["elapsed_time_s"].count(".") == 1 and len(row["elapsed_time_s"].split(".")[1]) == 6 for row in rows)
    aggregate = export_aggregate_csv(storage, [run_id], {run_id: DashboardFilters()}, "run", ["pressure", "beverage_weight", "shot_duration"], ["mean", "min", "max"])
    aggregate_rows = list(csv.DictReader(io.StringIO(aggregate)))
    assert len(aggregate_rows) == 1
    assert aggregate_rows[0]["run_id"] == run_id
    assert "mean_pressure_bar" in aggregate_rows[0]
    with pytest.raises(ValueError, match="sum"):
        export_aggregate_csv(storage, [run_id], {run_id: DashboardFilters()}, "run", ["pressure"], ["sum"])
    report = generate_html_report(analytics, DashboardFilters(city=shot["city"]))
    assert "Beanz synthetic analytics report" in report
    assert run["name"] in report
    assert shot["city"] in report
    assert "synthetic" in report.lower()
    assert "heuristic" in report.lower()


def test_malformed_deliveries_are_quarantined(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "data" / "coffee", tmp_path / "coffee")
    shutil.copytree(ROOT / "data" / "profiles", tmp_path / "profiles")
    shutil.copytree(ROOT / "data" / "rules", tmp_path / "rules")
    config = load_config({"limits": {"min_duration_days": 1}})
    config["simulation"].update({"households": 1, "min_people": 1, "max_people": 1, "duration_days": 1, "shots_per_user_day_mean": 5.0, "batch_size": 2})
    config["simulation"]["fault_probabilities"] = {name: 0.0 for name in config["simulation"]["fault_probabilities"]}
    config["simulation"]["transmission"].update({"duplicate_probability": 0.0, "retry_probability": 0.0, "out_of_order_probability": 0.0, "missing_probability": 0.0, "malformed_probability": 1.0})
    run = GenerationService(str(tmp_path), config).generate("Malformed run", config)
    storage = RunStorage(tmp_path)
    assert run["status"] == "completed"
    assert run["counts"]["quarantined_records"] is None
    assert storage.count(run["run_id"], "quarantine") == 0
    attempt = process_layer(storage, run["run_id"], "silver", "Quarantine malformed deliveries")
    processed = storage.load_run(run["run_id"])
    assert attempt["status"] == "partial"
    assert processed["counts"]["quarantined_records"] > 0
    assert storage.count(run["run_id"], "quarantine") == processed["counts"]["quarantined_records"]
    assert storage.count(run["run_id"], "shots") == 0


def test_export_preserves_missing_measurements(tmp_path: Path, config: dict) -> None:
    storage = RunStorage(tmp_path)
    run_id = "missing-run-001"
    storage.create_run({"run_id": run_id, "name": "Missing data", "status": "completed", "configuration": config, "counts": {}, "catalog_snapshots": {"coffees": {}, "profiles": {}}})
    storage.replace_dataset(run_id, "households", [{"household_id": "h1", "household_size": 1, "city": "Vienna", "region": "Vienna", "latitude": 48.2, "longitude": 16.3, "schema_version": SCHEMA_VERSION}])
    shot = {"run_id": run_id, "shot_event_id": "s1", "shot_id": "s1", "shot_timestamp_utc": "2026-01-01T00:00:00Z", "shot_date": "2026-01-01", "household_id": "h1", "user_id": "u1", "machine_id": "m1", "machine_model_id": MACHINE_MODEL_ID, "profile_id": "p1", "profile_version": 1, "profile_name": "P", "profile_origin": "user", "coffee_id": "c1", "coffee_name": "C", "roast_degree": "medium", "roast_scale": "named_v1", "origin": "Colombia", "outcome": "completed_deviating", "end_reason": "beverage_weight", "duration_s": 30.0, "dose_g": 17.0, "grind_size_um": 450.0, "target_beverage_g": 36.0, "final_beverage_g": None, "beverage_ratio": None, "quality_flags": "scale_data_missing", "schema_version": SCHEMA_VERSION}
    storage.replace_dataset(run_id, "shots", [shot])
    storage.append_batch(run_id, "telemetry", [{"run_id": run_id, "shot_event_id": "s1", "shot_id": "s1", "shot_date": "2026-01-01", "sample_index": 0, "timestamp_utc": "2026-01-01T00:00:00Z", "elapsed_time_s": 0.0, "phase_id": "extraction", "phase_sequence": 1, "control_mode": "pressure", "pressure_bar": 0.0, "flow_ml_s": 0.0, "temperature_c": 22.0, "beverage_weight_g": None, "quality_flags": "scale_disconnected", "schema_version": SCHEMA_VERSION}], "shot_date")
    content = export_time_series_csv(storage, [run_id], {run_id: DashboardFilters()})
    row = list(csv.DictReader(io.StringIO(content)))[0]
    assert row["beverage_weight_g"] == ""
    assert row["pressure_bar"] == "0.000000"
    empty_aggregate = export_aggregate_csv(storage, [run_id], {run_id: DashboardFilters(shot_id="not-present")}, "run", ["pressure"], ["mean"])
    empty_row = list(csv.DictReader(io.StringIO(empty_aggregate)))[0]
    assert empty_row["layer"] == "silver"
    assert empty_row["run_id"] == run_id
    assert empty_row["mean_pressure_bar"] == ""


def test_run_deletion_removes_all_children(tmp_path: Path) -> None:
    storage = RunStorage(tmp_path)
    run_id = "delete-run-001"
    storage.create_run({"run_id": run_id, "status": "completed"})
    storage.replace_dataset(run_id, "households", [{"household_id": "h1", "household_size": 1, "city": "Vienna", "region": "Vienna", "latitude": 48.2, "longitude": 16.3, "schema_version": SCHEMA_VERSION}])
    path = storage.run_dir(run_id)
    assert path.exists()
    storage.delete_run(run_id)
    assert not path.exists()
    assert storage.list_runs() == []


def test_silver_rule_preview_versions_and_source_lineage(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    store = RuleStore(root)
    current = store.load("silver")
    before = storage.count(run_id, "shots")
    preview = preview_silver(storage, run_id, current, 5)
    assert preview["counts"]["received"] == 5
    assert len(preview["samples"]) == 5
    assert storage.count(run_id, "shots") == before
    edited = copy.deepcopy(current)
    quality = next(rule for rule in edited["rules"] if rule["rule_id"] == "quality_flags")
    quality["parameters"]["missing_weight_threshold"] = 0.6
    saved = store.save("silver", edited)
    assert saved["version"] == current["version"] + 1
    assert store.load("silver", current["version"])["version"] == current["version"]
    previous_manifest = latest_manifest(storage, run_id, "silver")
    result = process_layer(storage, run_id, "silver", "Edited Silver rules", saved)
    manifest = latest_manifest(storage, run_id, "silver")
    assert result["rule_set_version"] == saved["version"]
    assert result["rule_set_hash"] == document_hash(saved)
    assert manifest["configuration"]["version"] == saved["version"]
    assert manifest["configuration_sha256"] == document_hash(saved)
    assert manifest["input_lineage"][0]["layer"] == "bronze"
    assert manifest["input_lineage"][0]["dataset"] == "receipts"
    assert manifest["build_id"] != previous_manifest["build_id"]
    repeated = process_layer(storage, run_id, "silver", "Repeated edited Silver rules", saved)
    assert repeated["output_build_id"] == manifest["build_id"]
    assert repeated["processing_run_id"] != result["processing_run_id"]
    assert repeated["counts"]["generated_shots"] - repeated["counts"]["curated_shots"] == repeated["counts"]["missing_transmissions"]
    assert repeated["counts"]["curated_users"] > 0
    findings = storage.read_dataset(run_id, "findings")
    assert all(row["source_layer"] == "silver" and row["rule_set_version"] == saved["version"] for row in findings)
    invalid = copy.deepcopy(saved)
    next(rule for rule in invalid["rules"] if rule["rule_id"] == "shot_analysis")["parameters"]["ground_truth"] = True
    assert any("ground_truth" in error for error in store.validate_silver(invalid))


def test_gold_optional_bronze_and_reproducible_manifest(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    store = RuleStore(root)
    current = store.load("gold")
    candidate = copy.deepcopy(current)
    candidate["source_layers"] = ["silver", "bronze"]
    saved = store.save("gold", candidate)
    result = process_layer(storage, run_id, "gold", "Optional Bronze", saved)
    rows = gold_rows(storage, run_id)
    assert {"coffee", "profile", "user", "time_period"}.issubset({row["grain"] for row in rows})
    run_row = next(row for row in rows if row["grain"] == "run")
    assert run_row["receipt_count"] == storage.count(run_id, "receipts")
    assert run_row["duplicate_receipt_count"] >= 0
    assert json.loads(run_row["source_layers_json"]) == ["silver", "bronze"]
    manifest = latest_manifest(storage, run_id, "gold")
    assert {row["layer"] for row in manifest["input_lineage"]} == {"silver", "bronze"}
    assert manifest["configuration_sha256"] == document_hash(saved)
    assert result["configuration_hash"] == document_hash(saved)
    repeated = process_layer(storage, run_id, "gold", "Repeated optional Bronze", saved)
    assert repeated["output_build_id"] == manifest["build_id"]
    assert repeated["processing_run_id"] != result["processing_run_id"]
    changed = copy.deepcopy(saved)
    changed["filters"] = {"city": "Vienna"}
    changed_saved = store.save("gold", changed)
    changed_result = process_layer(storage, run_id, "gold", "Changed Gold filters", changed_saved)
    assert changed_result["output_build_id"] != manifest["build_id"]
    assert (storage.run_dir(run_id) / "manifests" / "gold" / f"{manifest['build_id']}.json").exists()


def test_layer_and_receipt_aware_exports(small_run: tuple[Path, dict, dict]) -> None:
    root, _, run = small_run
    storage = RunStorage(root)
    run_id = run["run_id"]
    shot = storage.read_dataset(run_id, "shots", 1)[0]
    filters = {run_id: DashboardFilters(shot_id=shot["shot_event_id"])}
    silver = export_time_series_csv(storage, [run_id], filters)
    bronze = export_bronze_time_series_csv(storage, [run_id], filters)
    silver_rows = list(csv.DictReader(io.StringIO(silver)))
    bronze_rows = list(csv.DictReader(io.StringIO(bronze)))
    assert silver_rows and bronze_rows
    assert {row["layer"] for row in silver_rows} == {"silver"}
    assert {row["layer"] for row in bronze_rows} == {"bronze"}
    assert all(row["receipt_id"] == "" for row in silver_rows)
    assert all(row["receipt_id"] for row in bronze_rows)
    assert len(bronze_rows) >= len(silver_rows)
    combined = list(csv.DictReader(io.StringIO(combine_csv([silver, bronze]))))
    assert {row["layer"] for row in combined} == {"silver", "bronze"}
    bronze_aggregate = list(csv.DictReader(io.StringIO(export_bronze_aggregate_csv(storage, [run_id], filters, "receipt", ["pressure"], ["mean"]))))
    assert bronze_aggregate
    assert all(row["layer"] == "bronze" and row["receipt_id"] for row in bronze_aggregate)
    receipt_id = bronze_aggregate[0]["receipt_id"]
    subset = list(csv.DictReader(io.StringIO(export_table_csv(storage, run_id, "bronze", "receipts", DashboardFilters(receipt_id=receipt_id)))))
    assert len(subset) == 1
    assert subset[0]["layer"] == "bronze"
    gold = list(csv.DictReader(io.StringIO(export_table_csv(storage, run_id, "gold", "gold_aggregates"))))
    assert gold and all(row["layer"] == "gold" and row["source_layers_json"] for row in gold)
    with pytest.raises(ValueError, match="Shot filtering"):
        export_table_csv(storage, run_id, "silver", "households", DashboardFilters(shot_id=shot["shot_event_id"]))
