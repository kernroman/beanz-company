from __future__ import annotations

import copy
import csv
import io
import json
import random
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from beanz import MACHINE_MODEL_ID, MACHINE_MODEL_NAME, SCHEMA_VERSION, __version__
from beanz.catalog import Catalog
from beanz.config import effective_physics, validate_simulation
from beanz.curation import validate_payload
from beanz.detectors import TransparentRuleDetector
from beanz.exports import Statistics, TIME_SERIES_COLUMNS
from beanz.generation import build_shot_inputs
from beanz.manifests import document_hash
from beanz.physics import simulate_shot
from beanz.rules import RuleStore, enabled_rule
from beanz.storage import RunStorage
from beanz.util import deterministic_id, new_id, parse_utc, stable_seed, utc_now

FAULT_MODE_CONFIGURED = "configured"
FAULT_MODE_NONE = "none"
FAULT_MODE_SELECTED = "selected"
LAB_FAULT_MODES = (FAULT_MODE_CONFIGURED, FAULT_MODE_NONE, FAULT_MODE_SELECTED)
TRANSMISSION_FAILURE_FAULT = "transmission_failure"

LAB_TIME_SERIES_COLUMNS = TIME_SERIES_COLUMNS + [
    "silver_rule_set_id",
    "silver_rule_set_version",
    "silver_quality_flags",
    "silver_finding_types_json",
    "gold_configuration_id",
    "gold_configuration_version",
    "gold_scalar_outputs_json",
    "gold_unavailable_outputs_json",
    "fault_mode",
    "selected_faults_json",
]
LAB_AGGREGATE_COLUMNS = [
    "layer",
    "run_id",
    "shot_id",
    "coffee_id",
    "profile_id",
    "profile_version",
    "machine_id",
    "user_id",
    "household_id",
    "effective_seed",
    "fault_mode",
    "selected_faults_json",
    "mean_pressure_bar",
    "min_pressure_bar",
    "max_pressure_bar",
    "mean_flow_ml_s",
    "min_flow_ml_s",
    "max_flow_ml_s",
    "mean_temperature_c",
    "min_temperature_c",
    "max_temperature_c",
    "sum_beverage_weight_g",
    "mean_shot_duration_s",
    "final_beverage_g",
    "beverage_ratio",
    "outcome",
    "silver_rule_set_id",
    "silver_rule_set_version",
    "silver_finding_count",
    "silver_finding_types_json",
    "gold_configuration_id",
    "gold_configuration_version",
    "gold_output_count",
    "gold_scalar_outputs_json",
    "gold_unavailable_outputs_json",
]
DIMENSION_FIELDS = {
    "run": [],
    "coffee": ["coffee_id", "coffee_name"],
    "profile": ["profile_id", "profile_version", "profile_name", "profile_origin"],
    "user": ["user_id", "household_size", "region", "city"],
    "time_period": ["shot_date"],
    "region": ["region", "city"],
    "household": ["household_id", "household_size", "region", "city", "latitude", "longitude"],
    "household_size": ["household_size"],
    "machine": ["machine_id", "region", "city"],
}


class LabError(ValueError):
    pass


def lab_fault_options(config: dict[str, Any]) -> tuple[str, ...]:
    return tuple(fault for fault in config["simulation"]["fault_probabilities"] if fault != TRANSMISSION_FAILURE_FAULT)


def _validate_fault_control(config: dict[str, Any], fault_mode: str, selected_faults: Iterable[str] | None) -> dict[str, Any]:
    if fault_mode not in LAB_FAULT_MODES:
        raise LabError(f"fault_mode: choose from {', '.join(LAB_FAULT_MODES)}")
    if isinstance(selected_faults, str):
        raise LabError("selected_faults: provide an array of fault identifiers")
    raw_selected = tuple(selected_faults or ())
    if any(not isinstance(fault, str) or not fault for fault in raw_selected):
        raise LabError("selected_faults: every fault identifier must be a nonempty string")
    selected = tuple(sorted(set(raw_selected)))
    available = lab_fault_options(config)
    if fault_mode == FAULT_MODE_SELECTED and not selected:
        raise LabError("selected_faults: select at least one potential error or choose another fault mode")
    if fault_mode != FAULT_MODE_SELECTED and selected:
        raise LabError("selected_faults: selections are used only in selected fault mode")
    if TRANSMISSION_FAILURE_FAULT in selected:
        raise LabError("transmission_failure: this error is controlled in Data Generator because Lab has no transmission step")
    unknown = set(selected) - set(available)
    if unknown:
        raise LabError(f"selected_faults: unsupported potential errors: {', '.join(sorted(unknown))}")
    probabilities = config["simulation"]["fault_probabilities"]
    return {
        "mode": fault_mode,
        "selected_faults": list(selected),
        "available_faults": list(available),
        "configured_probabilities": {fault: probabilities[fault] for fault in available},
        "transmission_failure_scope": "data_generator_only",
    }


def _applied_faults(config: dict[str, Any], control: dict[str, Any], shot_id: str) -> set[str]:
    mode = control["mode"]
    if mode == FAULT_MODE_NONE:
        return set()
    if mode == FAULT_MODE_SELECTED:
        return set(control["selected_faults"])
    fault_rng = random.Random(stable_seed(config["simulation"]["seed"], "faults-v1", shot_id))
    probabilities = config["simulation"]["fault_probabilities"]
    faults = {fault for fault in control["available_faults"] if fault_rng.random() < probabilities[fault]}
    if config["simulation"].get("forced_fault_shot_index", -1) == 0:
        forced = config["simulation"]["forced_fault"]
        if forced in control["available_faults"]:
            faults.add(forced)
    return faults


def _result_fault_control(result: dict[str, Any]) -> dict[str, Any]:
    return result.get("fault_control") or {"mode": FAULT_MODE_CONFIGURED, "selected_faults": []}


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _number(value: Any) -> str:
    return "" if value is None else f"{float(value):.6f}"


def _csv(columns: list[str], rows: Iterable[dict[str, Any]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\r\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _context(lab_run_id: str, coffee: dict[str, Any], profile: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    household_id = deterministic_id(lab_run_id, "lab-household-v1")
    user_id = deterministic_id(lab_run_id, "lab-user-v1")
    vienna = next(city for city in config["geography"]["cities"] if city["city"] == "Vienna")
    start = date_from_config(config)
    household = {
        "household_id": household_id,
        "household_size": 1,
        "city": vienna["city"],
        "region": vienna["region"],
        "latitude": vienna["latitude"],
        "longitude": vienna["longitude"],
    }
    user = {
        "user_id": user_id,
        "household_id": household_id,
        "synthetic_name": "Lab Synthetic User",
        "experience": "lab",
        "shots_per_day_preference": 1.0,
        "preferred_coffee_id": coffee["coffee_id"],
        "custom_profile_affinity": 1.0,
        "morning_preference": 1.0,
        "weekend_preference": 1.0,
    }
    machine = {
        "machine_id": f"machine_{household_id}",
        "household_id": household_id,
        "machine_model_id": MACHINE_MODEL_ID,
        "machine_model_name": MACHINE_MODEL_NAME,
        "installation_date": (start - timedelta(days=365)).isoformat(),
        "health_state": "healthy",
        "pump_health": 1.0,
        "sensor_health": 1.0,
    }
    assignment = {
        "user_id": user_id,
        "profile_id": profile["profile_id"],
        "profile_version": profile["version"],
        "profile_name": profile["name"],
        "profile_origin": profile["origin"],
        "selection_weight": 1.0,
    }
    return {"household": household, "user": user, "machine": machine, "assignments": [assignment]}


def date_from_config(config: dict[str, Any]) -> date:
    return date.fromisoformat(config["simulation"]["start_date"])


def _evaluate_silver(result: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    lab_run_id = result["lab_run_id"]
    payload = result["payload"]
    receipt = {
        "receipt_id": result["lab_receipt_id"],
        "shot_event_id": result["shot_id"],
        "payload_json": json.dumps(payload, sort_keys=True),
    }
    run = {
        "run_id": lab_run_id,
        "catalog_snapshots": {
            "coffees": {result["coffee"]["coffee_id"]: result["coffee"]},
            "profiles": {f"{result['profile']['profile_id']}:v{result['profile']['version']}": result["profile"]},
        },
    }
    errors = validate_payload(payload, receipt, run, rules)
    base = {
        "status": "quarantined" if errors else "completed",
        "rule_set_id": rules["rule_set_id"],
        "rule_set_version": rules["version"],
        "rule_set_hash": document_hash(rules),
        "errors": errors,
        "findings": [],
        "shot": None,
        "telemetry": [],
        "entities": {},
        "unavailable_outputs": [
            {"output": "cross_shot_dial_in_sequences", "reason": "A sequence requires multiple shots and persisted sequence context"},
            {"output": "transmission_completeness", "reason": "An ephemeral Lab shot has no persisted transmission denominator"},
        ],
    }
    if errors:
        return base
    shot = copy.deepcopy(payload["shot"])
    shot.update({
        "run_id": lab_run_id,
        "schema_version": SCHEMA_VERSION,
        "source_receipt_ids_json": json.dumps([result["lab_receipt_id"]]),
        "silver_rule_set_id": rules["rule_set_id"],
        "silver_rule_set_version": rules["version"],
    })
    if isinstance(shot.get("quality_flags"), list):
        shot["quality_flags"] = ",".join(shot["quality_flags"])
    ordering = enabled_rule(rules, "telemetry_order")
    keys = ordering["parameters"]["keys"] if ordering else ["elapsed_time_s", "sample_index"]
    telemetry: list[dict[str, Any]] = []
    for row in sorted(payload["telemetry"], key=lambda item: tuple(item.get(key) for key in keys)):
        curated = copy.deepcopy(row)
        curated.update({
            "run_id": lab_run_id,
            "shot_event_id": result["shot_id"],
            "shot_id": result["shot_id"],
            "shot_date": shot["shot_date"],
            "schema_version": SCHEMA_VERSION,
        })
        telemetry.append(curated)
    quality = enabled_rule(rules, "quality_flags")
    if quality is not None:
        parameters = quality["parameters"]
        total = len(telemetry)
        missing = sum(row.get("beverage_weight_g") is None for row in telemetry) / total if total else 1.0
        shot["missing_weight_fraction"] = missing
        flags = set(filter(None, str(shot.get("quality_flags", "")).split(",")))
        if missing >= parameters["missing_weight_threshold"]:
            flags.add("scale_data_missing")
        if (shot.get("flow_surge_ratio") or 0) >= parameters["flow_surge_threshold"]:
            flags.add(parameters["outlier_flag"])
        shot["quality_flags"] = ",".join(sorted(flags))
    findings: list[dict[str, Any]] = []
    analysis = enabled_rule(rules, "shot_analysis")
    if analysis is not None:
        detector = TransparentRuleDetector(analysis["parameters"])
        for finding in detector.detect([shot]):
            findings.append({
                "finding_id": deterministic_id(lab_run_id, finding.shot_event_id, detector.detector_id, finding.issue_type, rules["version"]),
                "run_id": lab_run_id,
                "shot_event_id": result["shot_id"],
                "entity_id": finding.entity_id,
                "detector_id": detector.detector_id,
                "detector_version": detector.version,
                "analysis_method": detector.analysis_method,
                "issue_type": finding.issue_type,
                "category": finding.category,
                "severity": finding.severity,
                "score": finding.score,
                "evidence_json": json.dumps(finding.evidence, sort_keys=True),
                "recommendation": finding.recommendation,
                "source_layer": "lab",
                "rule_set_id": rules["rule_set_id"],
                "rule_set_version": rules["version"],
                "rule_id": analysis["rule_id"],
                "source_receipt_ids_json": shot["source_receipt_ids_json"],
                "schema_version": SCHEMA_VERSION,
            })
    entities = copy.deepcopy(payload["entities"])
    base.update({
        "shot": shot,
        "telemetry": telemetry,
        "entities": entities,
        "findings": findings,
        "metrics": {
            "curated_shots": 1,
            "curated_users": 1,
            "curated_households": 1,
            "curated_machines": 1,
            "quarantined_records": 0,
            "duplicates": 0,
            "findings": len(findings),
        },
    })
    return base


def _matches_gold_filters(result: dict[str, Any], silver: dict[str, Any], configuration: dict[str, Any]) -> bool:
    shot = silver["shot"]
    household = silver["entities"]["household"]
    filters = configuration.get("filters", {})
    for key in ("start_date", "end_date"):
        value = filters.get(key)
        if not value:
            continue
        if key == "start_date" and shot["shot_date"] < value:
            return False
        if key == "end_date" and shot["shot_date"] > value:
            return False
    for key in ("region", "city", "household_size"):
        expected = filters.get(key)
        if expected not in (None, "") and household.get(key) != expected:
            return False
    for key in ("machine_id", "user_id", "profile_id", "coffee_id"):
        expected = filters.get(key)
        if expected not in (None, "") and shot.get(key) != expected:
            return False
    if filters.get("shot_id") and filters["shot_id"] != result["shot_id"]:
        return False
    if filters.get("receipt_id") and filters["receipt_id"] != result["lab_receipt_id"]:
        return False
    if filters.get("issue_type") and filters["issue_type"] not in {row["issue_type"] for row in silver["findings"]}:
        return False
    return True


def _gold_measures(shot: dict[str, Any], configuration: dict[str, Any]) -> dict[str, Any]:
    include_bronze = "bronze" in configuration["source_layers"]
    values: dict[str, Any] = {
        "shot_count": 1,
        "active_users": 1,
        "active_machines": 1,
        "beverage_mass_g": shot.get("final_beverage_g"),
        "mean_duration_s": shot.get("duration_s"),
        "successful_shots": int(shot.get("outcome") == "successful"),
        "deviating_shots": int(shot.get("outcome") == "completed_deviating"),
        "aborted_shots": int(shot.get("outcome") == "aborted"),
        "failed_shots": int(shot.get("outcome") == "failed"),
        "receipt_count": 1 if include_bronze else None,
        "duplicate_receipt_count": 0 if include_bronze else None,
    }
    return {name: values.get(name) for name in configuration["measures"]}


def _evaluate_gold(result: dict[str, Any], silver: dict[str, Any], configuration: dict[str, Any]) -> dict[str, Any]:
    unavailable = [
        {"output": "cross_shot_statistics", "reason": "Only one ephemeral shot is in scope"},
        {"output": "group_comparisons", "reason": "Only one shot and one value per selected dimension are in scope"},
        {"output": "multi_shot_dial_in_summary", "reason": "Silver sequence context is unavailable for one shot"},
        {"output": "persisted_layer_lineage", "reason": "Lab evaluation is in memory and has no persisted Silver/Gold build ID"},
    ]
    base = {
        "status": "unavailable",
        "configuration_id": configuration["configuration_id"],
        "configuration_version": configuration["version"],
        "configuration_hash": document_hash(configuration),
        "source_layers": configuration["source_layers"],
        "rows": [],
        "unavailable_outputs": unavailable,
    }
    if silver["shot"] is None:
        base["errors"] = ["Silver in-memory evaluation quarantined the shot; Gold input is unavailable"]
        return base
    if not _matches_gold_filters(result, silver, configuration):
        base["status"] = "filtered_out"
        return base
    shot = silver["shot"]
    household = silver["entities"]["household"]
    measures = _gold_measures(shot, configuration)
    rows: list[dict[str, Any]] = []
    for grain in configuration["grains"]:
        dimensions = {field: (household.get(field) if field in household else shot.get(field)) for field in DIMENSION_FIELDS[grain]}
        rows.append({
            "layer": "lab",
            "run_id": result["lab_run_id"],
            "shot_id": result["shot_id"],
            "grain": grain,
            **dimensions,
            **measures,
            "availability": "one_shot_scalar_only",
            "group_context": "unavailable",
            "source_layers_json": json.dumps(configuration["source_layers"]),
            "configuration_id": configuration["configuration_id"],
            "configuration_version": configuration["version"],
            "schema_version": SCHEMA_VERSION,
        })
    base["status"] = "completed"
    base["rows"] = rows
    return base


class LabService:
    def __init__(self, data_root: str | Path, config: dict[str, Any]):
        self.data_root = Path(data_root)
        self.config = copy.deepcopy(config)

    def simulate(
        self,
        coffee_id: str,
        profile_id: str,
        seed: int,
        fault_mode: str = FAULT_MODE_CONFIGURED,
        selected_faults: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        if not coffee_id or not profile_id:
            raise LabError("Select exactly one valid coffee and one valid profile before simulation")
        config = copy.deepcopy(self.config)
        config["simulation"]["seed"] = int(seed)
        fault_control = _validate_fault_control(config, fault_mode, selected_faults)
        catalog = Catalog(self.data_root, config)
        coffees = catalog.list_coffees()
        profiles = catalog.list_profiles()
        errors = validate_simulation(config, [row["coffee_id"] for row in coffees.records], [row["profile_id"] for row in profiles.records])
        errors.extend(coffees.errors)
        errors.extend(profiles.errors)
        coffee_matches = [row for row in coffees.records if row["coffee_id"] == coffee_id]
        profile_matches = [row for row in profiles.records if row["profile_id"] == profile_id]
        if len(coffee_matches) != 1:
            errors.append("coffee_id: select exactly one valid persistent database record")
        if len(profile_matches) != 1:
            errors.append("profile_id: select exactly one valid persistent database record")
        if errors:
            raise LabError("\n".join(errors))
        coffee = copy.deepcopy(coffee_matches[0])
        profile = copy.deepcopy(profile_matches[0])
        store = RuleStore(self.data_root)
        silver_rules = store.load("silver")
        gold_configuration = store.load("gold")
        lab_run_id = new_id()
        shot_id = deterministic_id(config["simulation"]["seed"], "lab-shot-v1", lab_run_id)
        lab_receipt_id = deterministic_id(config["simulation"]["seed"], "lab-receipt-v1", lab_run_id)
        input_seed = stable_seed(config["simulation"]["seed"], "lab-input-v1", lab_run_id)
        rng = random.Random(input_seed)
        context = _context(lab_run_id, coffee, profile, config)
        inputs = build_shot_inputs(rng, config, coffee, profile)
        start = date_from_config(config)
        timestamp = datetime.combine(start, time(hour=12), tzinfo=timezone.utc) + timedelta(minutes=rng.randint(0, 59), seconds=rng.randint(0, 59))
        faults = _applied_faults(config, fault_control, shot_id)
        simulated = simulate_shot(
            profile,
            inputs,
            config,
            faults=faults,
            noise_seed=stable_seed(config["simulation"]["seed"], "sensor-v1", shot_id),
        )
        shot = {
            "shot_event_id": shot_id,
            "shot_id": shot_id,
            "shot_timestamp_utc": _iso(timestamp),
            "shot_date": start.isoformat(),
            "household_id": context["household"]["household_id"],
            "user_id": context["user"]["user_id"],
            "machine_id": context["machine"]["machine_id"],
            "machine_model_id": MACHINE_MODEL_ID,
            "profile_id": profile["profile_id"],
            "profile_version": profile["version"],
            "profile_name": profile["name"],
            "profile_origin": profile["origin"],
            "coffee_id": coffee["coffee_id"],
            "coffee_name": coffee["coffee_name"],
            "roast_degree": coffee["roast_degree"],
            "roast_scale": coffee["roast_scale"],
            "origin": coffee["origin"],
            **simulated.summary,
        }
        telemetry: list[dict[str, Any]] = []
        for row in simulated.telemetry:
            sample = copy.deepcopy(row)
            sample["timestamp_utc"] = _iso(parse_utc(shot["shot_timestamp_utc"]) + timedelta(seconds=row["elapsed_time_s"]))
            telemetry.append(sample)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "shot": shot,
            "telemetry": telemetry,
            "ground_truth": simulated.ground_truth,
            "entities": {
                "household": context["household"],
                "user": context["user"],
                "machine": context["machine"],
                "user_profile_assignments": context["assignments"],
            },
        }
        result = {
            "schema_version": SCHEMA_VERSION,
            "implementation_version": __version__,
            "lab_run_id": lab_run_id,
            "lab_receipt_id": lab_receipt_id,
            "shot_id": shot_id,
            "effective_seed": config["simulation"]["seed"],
            "input_seed": input_seed,
            "noise_seed": stable_seed(config["simulation"]["seed"], "sensor-v1", shot_id),
            "fault_control": fault_control,
            "configuration": config,
            "effective_physics": effective_physics(config),
            "coffee": coffee,
            "profile": profile,
            "context": context,
            "payload": payload,
            "shot_inputs": copy.deepcopy(simulated.ground_truth.get("original_inputs", {})),
            "ground_truth": simulated.ground_truth,
            "created_at_utc": utc_now(),
            "saved_run_id": None,
        }
        result["silver"] = _evaluate_silver(result, silver_rules)
        result["gold"] = _evaluate_gold(result, result["silver"], gold_configuration)
        return result

    def save_to_bronze(self, result: dict[str, Any], run_name: str) -> dict[str, Any]:
        if result.get("saved_run_id"):
            raise LabError("This Lab result has already been saved; simulate a new shot for another run")
        if not run_name.strip():
            raise LabError("run_name: enter a name for the one-shot Bronze run")
        storage = RunStorage(self.data_root)
        run_id = result["lab_run_id"]
        now = utc_now()
        payload = copy.deepcopy(result["payload"])
        profile = result["profile"]
        coffee = result["coffee"]
        metadata = {
            "run_id": run_id,
            "name": run_name.strip(),
            "seed": result["effective_seed"],
            "status": "configured",
            "schema_version": SCHEMA_VERSION,
            "app_version": __version__,
            "created_at_utc": now,
            "started_at_utc": now,
            "completed_at_utc": None,
            "configuration": copy.deepcopy(result["configuration"]),
            "effective_physics": copy.deepcopy(result["effective_physics"]),
            "catalog_snapshots": {
                "coffees": {coffee["coffee_id"]: copy.deepcopy(coffee)},
                "profiles": {f"{profile['profile_id']}:v{profile['version']}": copy.deepcopy(profile)},
            },
            "counts": {
                "generated_shots": 1,
                "expected_transmissions": 1,
                "received_unique_shots": 1,
                "duplicates": 0,
                "receipt_count": 1,
                "missing_transmissions": 0,
                "quarantined_records": None,
                "curated_shots": None,
                "transmission_completeness": None,
            },
            "layers": {
                "silver": {"current_status": "unbuilt", "last_attempt_status": "unbuilt", "current_processing_run_id": None, "last_processing_run_id": None},
                "gold": {"current_status": "unbuilt", "last_attempt_status": "unbuilt", "current_processing_run_id": None, "last_processing_run_id": None},
            },
            "builds": {},
            "completed_stages": ["configured", "generation", "bronze"],
            "errors": [],
            "lab": {
                "lab_run_id": run_id,
                "lab_receipt_id": result["lab_receipt_id"],
                "shot_id": result["shot_id"],
                "effective_seed": result["effective_seed"],
                "input_seed": result["input_seed"],
                "noise_seed": result["noise_seed"],
                "fault_control": copy.deepcopy(_result_fault_control(result)),
                "save_mode": "explicit_direct_one-shot_bronze_receipt",
            },
        }
        receipt = {
            "receipt_id": result["lab_receipt_id"],
            "run_id": run_id,
            "shot_event_id": result["shot_id"],
            "batch_id": "batch-000000",
            "arrival_sequence": 0,
            "received_at_utc": now,
            "retry_number": 0,
            "payload_json": json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
            "schema_version": SCHEMA_VERSION,
        }
        shot = payload["shot"]
        registry = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "shot_event_id": result["shot_id"],
            "shot_id": result["shot_id"],
            "shot_timestamp_utc": shot["shot_timestamp_utc"],
            "shot_date": shot["shot_date"],
            "household_id": shot["household_id"],
            "user_id": shot["user_id"],
            "machine_id": shot["machine_id"],
            "machine_model_id": MACHINE_MODEL_ID,
            "profile_id": shot["profile_id"],
            "profile_version": shot["profile_version"],
            "coffee_id": shot["coffee_id"],
            "transmission_status": "received",
            "payload_sha256": document_hash(payload),
        }
        storage.create_run(metadata)
        try:
            storage.append_batch(run_id, "receipts", [receipt])
            storage.append_batch(run_id, "generated_shots", [registry])
            storage.update_run(run_id, status="completed", completed_at_utc=utc_now())
        except Exception as exc:
            storage.update_run(run_id, status="failed", completed_at_utc=utc_now(), errors=[str(exc)])
            raise
        result["saved_run_id"] = run_id
        return storage.load_run(run_id)


def lab_aggregate_csv(result: dict[str, Any]) -> str:
    silver = result["silver"]
    gold = result["gold"]
    shot = silver["shot"] or result["payload"]["shot"]
    telemetry = silver["telemetry"] or result["payload"]["telemetry"]
    accumulators = {name: Statistics() for name in ("pressure_bar", "flow_ml_s", "temperature_c")}
    for row in telemetry:
        for name in accumulators:
            accumulators[name].add(row.get(name))
    findings = silver["findings"]
    fault_control = _result_fault_control(result)
    row = {
        "layer": "lab",
        "run_id": result["lab_run_id"],
        "shot_id": result["shot_id"],
        "coffee_id": result["coffee"]["coffee_id"],
        "profile_id": result["profile"]["profile_id"],
        "profile_version": result["profile"]["version"],
        "machine_id": shot["machine_id"],
        "user_id": shot["user_id"],
        "household_id": shot["household_id"],
        "effective_seed": result["effective_seed"],
        "fault_mode": fault_control["mode"],
        "selected_faults_json": json.dumps(fault_control["selected_faults"]),
        "mean_pressure_bar": _number(accumulators["pressure_bar"].get("mean")),
        "min_pressure_bar": _number(accumulators["pressure_bar"].get("min")),
        "max_pressure_bar": _number(accumulators["pressure_bar"].get("max")),
        "mean_flow_ml_s": _number(accumulators["flow_ml_s"].get("mean")),
        "min_flow_ml_s": _number(accumulators["flow_ml_s"].get("min")),
        "max_flow_ml_s": _number(accumulators["flow_ml_s"].get("max")),
        "mean_temperature_c": _number(accumulators["temperature_c"].get("mean")),
        "min_temperature_c": _number(accumulators["temperature_c"].get("min")),
        "max_temperature_c": _number(accumulators["temperature_c"].get("max")),
        "sum_beverage_weight_g": _number(shot.get("final_beverage_g")),
        "mean_shot_duration_s": _number(shot.get("duration_s")),
        "final_beverage_g": _number(shot.get("final_beverage_g")),
        "beverage_ratio": _number(shot.get("beverage_ratio")),
        "outcome": shot.get("outcome") or "",
        "silver_rule_set_id": silver["rule_set_id"],
        "silver_rule_set_version": silver["rule_set_version"],
        "silver_finding_count": _number(len(findings)),
        "silver_finding_types_json": json.dumps([finding["issue_type"] for finding in findings]),
        "gold_configuration_id": gold["configuration_id"],
        "gold_configuration_version": gold["configuration_version"],
        "gold_output_count": _number(len(gold["rows"])) if gold["status"] == "completed" else "",
        "gold_scalar_outputs_json": json.dumps(gold["rows"], sort_keys=True),
        "gold_unavailable_outputs_json": json.dumps(gold["unavailable_outputs"], sort_keys=True),
    }
    return _csv(LAB_AGGREGATE_COLUMNS, [row])


def lab_time_series_csv(result: dict[str, Any]) -> str:
    silver = result["silver"]
    gold = result["gold"]
    telemetry = silver["telemetry"] or result["payload"]["telemetry"]
    shot = silver["shot"] or result["payload"]["shot"]
    finding_types = json.dumps([finding["issue_type"] for finding in silver["findings"]])
    fault_control = _result_fault_control(result)
    rows: list[dict[str, Any]] = []
    for sample in telemetry:
        rows.append({
            "layer": "lab",
            "run_id": result["lab_run_id"],
            "shot_id": result["shot_id"],
            "receipt_id": "",
            "sample_index": _number(sample.get("sample_index")),
            "elapsed_time_s": _number(sample.get("elapsed_time_s")),
            "phase_id": sample.get("phase_id") or "",
            "control_mode": sample.get("control_mode") or "",
            "pressure_bar": _number(sample.get("pressure_bar")),
            "flow_ml_s": _number(sample.get("flow_ml_s")),
            "temperature_c": _number(sample.get("temperature_c")),
            "beverage_weight_g": _number(sample.get("beverage_weight_g")),
            "timestamp_utc": sample.get("timestamp_utc") or "",
            "pressure_target_bar": _number(sample.get("pressure_target_bar")),
            "flow_target_ml_s": _number(sample.get("flow_target_ml_s")),
            "silver_rule_set_id": silver["rule_set_id"],
            "silver_rule_set_version": silver["rule_set_version"],
            "silver_quality_flags": shot.get("quality_flags") or "",
            "silver_finding_types_json": finding_types,
            "gold_configuration_id": gold["configuration_id"],
            "gold_configuration_version": gold["configuration_version"],
            "gold_scalar_outputs_json": json.dumps(gold["rows"], sort_keys=True),
            "gold_unavailable_outputs_json": json.dumps(gold["unavailable_outputs"], sort_keys=True),
            "fault_mode": fault_control["mode"],
            "selected_faults_json": json.dumps(fault_control["selected_faults"]),
        })
    return _csv(LAB_TIME_SERIES_COLUMNS, rows)
