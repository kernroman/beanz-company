from __future__ import annotations

import json
from typing import Any

from beanz import MACHINE_MODEL_ID, SCHEMA_VERSION
from beanz.rules import enabled_rule, rule_by_id
from beanz.storage import RunStorage
from beanz.util import parse_utc, utc_now

CURATED_DATASETS = [
    "households",
    "users",
    "machines",
    "user_profile_assignments",
    "shots",
    "telemetry",
    "ground_truth",
    "latent_telemetry",
    "quarantine",
    "findings",
    "dial_in_sequences",
]
ENTITY_DATASETS = ["households", "users", "machines", "user_profile_assignments"]


def validate_payload(payload: Any, receipt: dict[str, Any], run: dict[str, Any], rules: dict[str, Any] | None = None) -> list[str]:
    if not isinstance(payload, dict):
        return ["payload: malformed JSON or expected an object"]
    errors: list[str] = []
    if payload.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version: expected {SCHEMA_VERSION}")
    required = {"shot", "telemetry", "ground_truth"}
    if rules is not None:
        required = set(rule_by_id(rules, "payload_validation")["parameters"].get("required_fields", required))
    for field in sorted(required):
        if field not in payload:
            errors.append(f"{field}: required field is missing")
    shot = payload.get("shot")
    telemetry = payload.get("telemetry")
    ground_truth = payload.get("ground_truth")
    entities = payload.get("entities")
    if not isinstance(shot, dict):
        errors.append("shot: required object is missing")
        shot = {}
    if not isinstance(telemetry, list):
        errors.append("telemetry: required array is missing")
        telemetry = []
    if "ground_truth" in required and not isinstance(ground_truth, dict):
        errors.append("ground_truth: required diagnostic object is missing")
    shot_id = shot.get("shot_event_id")
    if not shot_id or shot_id != receipt.get("shot_event_id"):
        errors.append("shot_event_id: payload and receipt identity do not match")
    if shot.get("shot_id") != shot_id:
        errors.append("shot_id: must match shot_event_id")
    for field in ("household_id", "user_id", "machine_id", "profile_id", "coffee_id", "shot_timestamp_utc", "shot_date"):
        if not shot.get(field):
            errors.append(f"shot.{field}: required")
    try:
        parse_utc(shot.get("shot_timestamp_utc", ""))
    except (ValueError, TypeError, AttributeError):
        errors.append("shot.shot_timestamp_utc: use an ISO 8601 UTC timestamp")
    if shot.get("machine_model_id") != MACHINE_MODEL_ID:
        errors.append(f"shot.machine_model_id: must be {MACHINE_MODEL_ID}")
    snapshots = run.get("catalog_snapshots", {})
    profile_key = f"{shot.get('profile_id')}:v{shot.get('profile_version')}"
    if profile_key not in snapshots.get("profiles", {}):
        errors.append(f"profile: unresolved database version {profile_key}")
    if shot.get("coffee_id") not in snapshots.get("coffees", {}):
        errors.append("coffee_id: unresolved database record")
    if shot.get("outcome") not in {"successful", "completed_deviating", "aborted", "failed"}:
        errors.append("outcome: unsupported shot outcome")
    if "entities" in required or entities is not None:
        if not isinstance(entities, dict):
            errors.append("entities: required object is missing")
        else:
            for singular, field in (("household", "household_id"), ("user", "user_id"), ("machine", "machine_id")):
                entity = entities.get(singular)
                if not isinstance(entity, dict) or not entity.get(field):
                    errors.append(f"entities.{singular}: required entity with {field}")
                elif shot.get(field) != entity.get(field):
                    errors.append(f"entities.{singular}: identity does not match shot.{field}")
            machine = entities.get("machine")
            if isinstance(machine, dict) and machine.get("machine_model_id") != MACHINE_MODEL_ID:
                errors.append(f"entities.machine.machine_model_id: must be {MACHINE_MODEL_ID}")
            if not isinstance(entities.get("user_profile_assignments"), list):
                errors.append("entities.user_profile_assignments: required array")
    sample_ids: set[int] = set()
    for index, row in enumerate(telemetry):
        if not isinstance(row, dict):
            errors.append(f"telemetry[{index}]: expected an object")
            continue
        sample_index = row.get("sample_index")
        elapsed = row.get("elapsed_time_s")
        if not isinstance(sample_index, int) or sample_index < 0:
            errors.append(f"telemetry[{index}].sample_index: must be a nonnegative integer")
        elif sample_index in sample_ids:
            errors.append(f"telemetry[{index}].sample_index: duplicate sample {sample_index}")
        else:
            sample_ids.add(sample_index)
        if not isinstance(elapsed, (int, float)) or elapsed < 0:
            errors.append(f"telemetry[{index}].elapsed_time_s: must be nonnegative")
        if row.get("control_mode") not in {"pressure", "flow"}:
            errors.append(f"telemetry[{index}].control_mode: use pressure or flow")
        for field in ("pressure_bar", "flow_ml_s", "temperature_c", "beverage_weight_g"):
            value = row.get(field)
            if value is not None and not isinstance(value, (int, float)):
                errors.append(f"telemetry[{index}].{field}: must be numeric or null")
        if row.get("timestamp_utc") is not None:
            try:
                parse_utc(row["timestamp_utc"])
            except (ValueError, TypeError, AttributeError):
                errors.append(f"telemetry[{index}].timestamp_utc: use an ISO 8601 UTC timestamp")
    ordered = sorted(
        (
            row for row in telemetry
            if isinstance(row, dict)
            and isinstance(row.get("elapsed_time_s"), (int, float))
            and isinstance(row.get("sample_index"), int)
        ),
        key=lambda row: (row["elapsed_time_s"], row["sample_index"]),
    )
    previous_elapsed = -1.0
    for row in ordered:
        elapsed = row["elapsed_time_s"]
        if elapsed < previous_elapsed:
            errors.append("telemetry: elapsed time is not monotonically nondecreasing")
            break
        previous_elapsed = elapsed
    return errors


def curate_run(storage: RunStorage, run_id: str, batch_rows: int = 5000, rules: dict[str, Any] | None = None) -> dict[str, Any]:
    run = storage.load_run(run_id)
    for dataset in CURATED_DATASETS:
        storage.reset_dataset(run_id, dataset)
    seen_any: set[str] = set()
    seen_valid: set[str] = set()
    receipt_lineage: dict[str, list[str]] = {}
    duplicates = 0
    quarantined = 0
    buffers: dict[str, list[dict[str, Any]]] = {
        dataset: [] for dataset in ENTITY_DATASETS + ["shots", "telemetry", "ground_truth", "latent_telemetry", "quarantine"]
    }
    seen_entities: dict[str, set[tuple[Any, ...]]] = {dataset: set() for dataset in ENTITY_DATASETS}
    entity_rule = enabled_rule(rules, "entity_resolution") if rules is not None else None
    quality_rule = enabled_rule(rules, "quality_flags") if rules is not None else None
    ordering_rule = enabled_rule(rules, "telemetry_order") if rules is not None else None

    def entity_key(dataset: str, row: dict[str, Any]) -> tuple[Any, ...]:
        identity = entity_rule["parameters"]["identity"][dataset]
        fields = identity if isinstance(identity, list) else [identity]
        return tuple(row.get(field) for field in fields)

    def add_entities(payload: dict[str, Any]) -> None:
        if entity_rule is None:
            return
        entities = payload["entities"]
        values = {
            "households": [entities["household"]],
            "users": [entities["user"]],
            "machines": [entities["machine"]],
            "user_profile_assignments": entities["user_profile_assignments"],
        }
        for dataset, rows in values.items():
            for row in rows:
                key = entity_key(dataset, row)
                if any(value is None for value in key) or key in seen_entities[dataset]:
                    continue
                seen_entities[dataset].add(key)
                buffers[dataset].append({**row, "schema_version": SCHEMA_VERSION})

    def flush() -> None:
        for dataset, rows in buffers.items():
            if not rows:
                continue
            if dataset == "telemetry":
                storage.append_batch(run_id, dataset, rows, "shot_date")
            else:
                storage.append_batch(run_id, dataset, rows)
            rows.clear()

    for receipt_batch in storage.iter_dataset(run_id, "receipts"):
        for receipt in sorted(receipt_batch, key=lambda row: row["arrival_sequence"]):
            shot_id = receipt.get("shot_event_id") or "malformed"
            receipt_lineage.setdefault(shot_id, []).append(receipt["receipt_id"])
            if shot_id in seen_valid:
                duplicates += 1
                continue
            repeated = shot_id in seen_any
            seen_any.add(shot_id)
            try:
                payload = json.loads(receipt["payload_json"])
            except (json.JSONDecodeError, TypeError):
                payload = None
            errors = validate_payload(payload, receipt, run, rules)
            if errors:
                quarantined += 1
                if repeated:
                    duplicates += 1
                buffers["quarantine"].append({
                    "receipt_id": receipt["receipt_id"],
                    "run_id": run_id,
                    "shot_event_id": receipt.get("shot_event_id"),
                    "reason": "; ".join(errors),
                    "payload_json": receipt["payload_json"],
                    "processing_timestamp_utc": utc_now(),
                    "schema_version": SCHEMA_VERSION,
                })
            else:
                if repeated:
                    duplicates += 1
                seen_valid.add(shot_id)
                add_entities(payload)
                shot = dict(payload["shot"])
                shot["run_id"] = run_id
                shot["schema_version"] = SCHEMA_VERSION
                shot["source_receipt_ids_json"] = json.dumps(receipt_lineage[shot_id])
                if rules is not None:
                    shot["silver_rule_set_id"] = rules["rule_set_id"]
                    shot["silver_rule_set_version"] = rules["version"]
                if isinstance(shot.get("quality_flags"), list):
                    shot["quality_flags"] = ",".join(shot["quality_flags"])
                keys = ordering_rule["parameters"]["keys"] if ordering_rule else ["elapsed_time_s", "sample_index"]
                rows = sorted(payload["telemetry"], key=lambda row: tuple(row.get(key) for key in keys))
                curated_telemetry: list[dict[str, Any]] = []
                for row in rows:
                    curated = dict(row)
                    curated.update({
                        "run_id": run_id,
                        "shot_event_id": shot_id,
                        "shot_id": shot_id,
                        "shot_date": shot["shot_date"],
                        "schema_version": SCHEMA_VERSION,
                    })
                    curated_telemetry.append(curated)
                    buffers["telemetry"].append(curated)
                if quality_rule is not None:
                    parameters = quality_rule["parameters"]
                    total = len(curated_telemetry)
                    missing = sum(row.get("beverage_weight_g") is None for row in curated_telemetry) / total if total else 1.0
                    shot["missing_weight_fraction"] = missing
                    flags = set(filter(None, str(shot.get("quality_flags", "")).split(",")))
                    if missing >= parameters["missing_weight_threshold"]:
                        flags.add("scale_data_missing")
                    if (shot.get("flow_surge_ratio") or 0) >= parameters["flow_surge_threshold"]:
                        flags.add(parameters["outlier_flag"])
                    shot["quality_flags"] = ",".join(sorted(flags))
                buffers["shots"].append(shot)
                truth = dict(payload["ground_truth"])
                trace = truth.pop("diagnostic_trace", [])
                truth_row = {
                    "run_id": run_id,
                    "shot_event_id": shot_id,
                    "faults_json": json.dumps(truth.get("faults", []), sort_keys=True),
                    "original_inputs_json": json.dumps(truth.get("original_inputs", {}), sort_keys=True),
                    "effective_inputs_json": json.dumps(truth.get("effective_inputs", {}), sort_keys=True),
                    "channel_events_json": json.dumps(truth.get("channel_events", []), sort_keys=True),
                    "schema_version": SCHEMA_VERSION,
                }
                nested_fields = {"faults", "original_inputs", "effective_inputs", "channel_events", "diagnostic_trace"}
                for key, value in truth.items():
                    if key not in truth_row and key not in nested_fields:
                        truth_row[key] = value
                buffers["ground_truth"].append(truth_row)
                for row in trace:
                    latent = dict(row)
                    latent.update({"run_id": run_id, "shot_event_id": shot_id, "schema_version": SCHEMA_VERSION})
                    buffers["latent_telemetry"].append(latent)
            if len(buffers["telemetry"]) >= batch_rows or len(buffers["shots"]) >= 100 or len(buffers["quarantine"]) >= batch_rows:
                flush()
    flush()
    metrics = dict(run.get("counts", {}))
    metrics.update({
        "received_unique_shots": len(seen_any),
        "duplicates": duplicates,
        "quarantined_records": quarantined,
        "curated_shots": len(seen_valid),
        "curated_users": len(seen_entities["users"]),
        "curated_households": len(seen_entities["households"]),
        "curated_machines": len(seen_entities["machines"]),
        "missing_transmissions": metrics.get("generated_shots", 0) - metrics.get("expected_transmissions", 0),
    })
    expected = metrics.get("expected_transmissions", 0)
    metrics["transmission_completeness"] = len(seen_valid) / expected if expected else 1.0
    changes: dict[str, Any] = {"counts": metrics, "completed_stages": ["configured", "generation", "bronze", "silver"]}
    if rules is not None:
        changes["silver_rule_set_id"] = rules["rule_set_id"]
        changes["silver_rule_set_version"] = rules["version"]
    storage.update_run(run_id, **changes)
    return metrics
