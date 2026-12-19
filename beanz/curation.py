from __future__ import annotations

import json
from typing import Any

from beanz import MACHINE_MODEL_ID, SCHEMA_VERSION
from beanz.storage import RunStorage
from beanz.util import utc_now

CURATED_DATASETS = ["shots", "telemetry", "ground_truth", "latent_telemetry", "quarantine"]
GOLD_DATASETS = ["findings", "daily_aggregates", "profile_popularity", "dial_in_sequences"]


def validate_payload(payload: Any, receipt: dict[str, Any], run: dict[str, Any]) -> list[str]:
    if not isinstance(payload, dict):
        return ["payload: malformed JSON or expected an object"]
    errors: list[str] = []
    if payload.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version: expected {SCHEMA_VERSION}")
    shot = payload.get("shot")
    telemetry = payload.get("telemetry")
    ground_truth = payload.get("ground_truth")
    if not isinstance(shot, dict):
        errors.append("shot: required object is missing")
        shot = {}
    if not isinstance(telemetry, list):
        errors.append("telemetry: required array is missing")
        telemetry = []
    if not isinstance(ground_truth, dict):
        errors.append("ground_truth: required diagnostic object is missing")
    shot_id = shot.get("shot_event_id")
    if not shot_id or shot_id != receipt.get("shot_event_id"):
        errors.append("shot_event_id: payload and receipt identity do not match")
    if shot.get("shot_id") != shot_id:
        errors.append("shot_id: must match shot_event_id")
    for field in ("household_id", "user_id", "machine_id", "profile_id", "coffee_id", "shot_timestamp_utc"):
        if not shot.get(field):
            errors.append(f"shot.{field}: required")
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
    sample_ids: set[int] = set()
    previous_elapsed = -1.0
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
    ordered = sorted(
        (
            row for row in telemetry
            if isinstance(row, dict)
            and isinstance(row.get("elapsed_time_s"), (int, float))
            and isinstance(row.get("sample_index"), int)
        ),
        key=lambda row: (row["elapsed_time_s"], row["sample_index"]),
    )
    for row in ordered:
        elapsed = row.get("elapsed_time_s", -1)
        if isinstance(elapsed, (int, float)):
            if elapsed < previous_elapsed:
                errors.append("telemetry: elapsed time is not monotonically nondecreasing")
                break
            previous_elapsed = elapsed
    return errors


def curate_run(storage: RunStorage, run_id: str, batch_rows: int = 5000) -> dict[str, Any]:
    run = storage.load_run(run_id)
    for dataset in CURATED_DATASETS + GOLD_DATASETS:
        storage.reset_dataset(run_id, dataset)
    seen_any: set[str] = set()
    seen_valid: set[str] = set()
    duplicates = 0
    quarantined = 0
    shot_buffer: list[dict[str, Any]] = []
    telemetry_buffer: list[dict[str, Any]] = []
    truth_buffer: list[dict[str, Any]] = []
    latent_buffer: list[dict[str, Any]] = []
    quarantine_buffer: list[dict[str, Any]] = []

    def flush() -> None:
        if shot_buffer:
            storage.append_batch(run_id, "shots", shot_buffer)
            shot_buffer.clear()
        if telemetry_buffer:
            storage.append_batch(run_id, "telemetry", telemetry_buffer, "shot_date")
            telemetry_buffer.clear()
        if truth_buffer:
            storage.append_batch(run_id, "ground_truth", truth_buffer)
            truth_buffer.clear()
        if latent_buffer:
            storage.append_batch(run_id, "latent_telemetry", latent_buffer)
            latent_buffer.clear()
        if quarantine_buffer:
            storage.append_batch(run_id, "quarantine", quarantine_buffer)
            quarantine_buffer.clear()

    for receipt_batch in storage.iter_dataset(run_id, "receipts"):
        for receipt in sorted(receipt_batch, key=lambda row: row["arrival_sequence"]):
            shot_id = receipt.get("shot_event_id") or "malformed"
            if shot_id in seen_valid:
                duplicates += 1
                continue
            repeated = shot_id in seen_any
            seen_any.add(shot_id)
            try:
                payload = json.loads(receipt["payload_json"])
            except (json.JSONDecodeError, TypeError):
                payload = None
            errors = validate_payload(payload, receipt, run)
            if errors:
                quarantined += 1
                if repeated:
                    duplicates += 1
                quarantine_buffer.append(
                    {
                        "receipt_id": receipt["receipt_id"],
                        "run_id": run_id,
                        "shot_event_id": receipt.get("shot_event_id"),
                        "reason": "; ".join(errors),
                        "payload_json": receipt["payload_json"],
                        "processing_timestamp_utc": utc_now(),
                        "schema_version": SCHEMA_VERSION,
                    }
                )
            else:
                if repeated:
                    duplicates += 1
                seen_valid.add(shot_id)
                shot = dict(payload["shot"])
                shot["run_id"] = run_id
                shot["schema_version"] = SCHEMA_VERSION
                if isinstance(shot.get("quality_flags"), list):
                    shot["quality_flags"] = ",".join(shot["quality_flags"])
                shot_buffer.append(shot)
                rows = sorted(payload["telemetry"], key=lambda row: (row["elapsed_time_s"], row["sample_index"]))
                for row in rows:
                    curated = dict(row)
                    curated.update(
                        {
                            "run_id": run_id,
                            "shot_event_id": shot_id,
                            "shot_id": shot_id,
                            "shot_date": shot["shot_date"],
                            "schema_version": SCHEMA_VERSION,
                        }
                    )
                    telemetry_buffer.append(curated)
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
                    if key in truth_row or key in nested_fields:
                        continue
                    truth_row[key] = value
                truth_buffer.append(truth_row)
                for row in trace:
                    latent = dict(row)
                    latent.update({"run_id": run_id, "shot_event_id": shot_id, "schema_version": SCHEMA_VERSION})
                    latent_buffer.append(latent)
            if len(telemetry_buffer) >= batch_rows or len(shot_buffer) >= 100 or len(quarantine_buffer) >= batch_rows:
                flush()
    flush()
    metrics = dict(run.get("counts", {}))
    metrics.update(
        {
            "received_unique_shots": len(seen_any),
            "duplicates": duplicates,
            "quarantined_records": quarantined,
            "curated_shots": len(seen_valid),
            "missing_transmissions": metrics.get("generated_shots", 0) - metrics.get("expected_transmissions", 0),
        }
    )
    expected = metrics.get("expected_transmissions", 0)
    metrics["transmission_completeness"] = len(seen_valid) / expected if expected else 1.0
    storage.update_run(run_id, counts=metrics, completed_stages=["generation", "bronze", "silver"])
    return metrics
