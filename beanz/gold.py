from __future__ import annotations

import json
from typing import Any

import pyarrow as pa

from beanz import SCHEMA_VERSION
from beanz.analytics import DashboardFilters
from beanz.manifests import create_manifest, latest_manifest
from beanz.rules import RuleError, RuleStore
from beanz.storage import RunStorage

DIMENSIONS: dict[str, list[tuple[str, str]]] = {
    "run": [],
    "coffee": [("s.coffee_id", "coffee_id"), ("s.coffee_name", "coffee_name")],
    "profile": [("s.profile_id", "profile_id"), ("s.profile_version", "profile_version"), ("s.profile_name", "profile_name"), ("s.profile_origin", "profile_origin")],
    "user": [("s.user_id", "user_id"), ("h.household_size", "household_size"), ("h.region", "region"), ("h.city", "city")],
    "time_period": [("s.shot_date", "shot_date")],
    "region": [("h.region", "region"), ("h.city", "city")],
    "household": [("s.household_id", "household_id"), ("h.household_size", "household_size"), ("h.region", "region"), ("h.city", "city"), ("h.latitude", "latitude"), ("h.longitude", "longitude")],
    "household_size": [("h.household_size", "household_size")],
    "machine": [("s.machine_id", "machine_id"), ("h.region", "region"), ("h.city", "city")],
}
MEASURES = {
    "shot_count": "COUNT(*) AS shot_count",
    "active_users": "COUNT(DISTINCT s.user_id) AS active_users",
    "active_machines": "COUNT(DISTINCT s.machine_id) AS active_machines",
    "beverage_mass_g": "COALESCE(SUM(s.final_beverage_g), 0) AS beverage_mass_g",
    "mean_duration_s": "AVG(s.duration_s) AS mean_duration_s",
    "successful_shots": "COUNT(*) FILTER (WHERE s.outcome = 'successful') AS successful_shots",
    "deviating_shots": "COUNT(*) FILTER (WHERE s.outcome = 'completed_deviating') AS deviating_shots",
    "aborted_shots": "COUNT(*) FILTER (WHERE s.outcome = 'aborted') AS aborted_shots",
    "failed_shots": "COUNT(*) FILTER (WHERE s.outcome = 'failed') AS failed_shots",
}
FILTER_COLUMNS = {
    "start_date": "s.shot_date >= ?",
    "end_date": "s.shot_date <= ?",
    "region": "h.region = ?",
    "city": "h.city = ?",
    "household_size": "h.household_size = ?",
    "machine_id": "s.machine_id = ?",
    "user_id": "s.user_id = ?",
    "profile_id": "s.profile_id = ?",
    "coffee_id": "s.coffee_id = ?",
    "shot_id": "s.shot_event_id = ?",
}


def _rows(cursor: Any) -> list[dict[str, Any]]:
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _bronze_metrics(storage: RunStorage, run_id: str) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for batch in storage.iter_dataset(run_id, "receipts"):
        for receipt in batch:
            shot_id = receipt.get("shot_event_id")
            if shot_id:
                counts[shot_id] = counts.get(shot_id, 0) + 1
    return [
        {"shot_event_id": shot_id, "receipt_count": count, "duplicate_receipt_count": max(0, count - 1)}
        for shot_id, count in sorted(counts.items())
    ]


def build_gold(storage: RunStorage, run_id: str, configuration: dict[str, Any] | None = None) -> dict[str, Any]:
    store = RuleStore(storage.data_root)
    configuration = configuration or store.load("gold")
    errors = store.validate_gold(configuration)
    if errors:
        raise RuleError("; ".join(errors))
    for dataset in ("gold_aggregates", "dial_in_summary", "daily_aggregates", "profile_popularity"):
        storage.reset_dataset(run_id, dataset)
    run = storage.load_run(run_id)
    include_bronze = "bronze" in configuration["source_layers"]
    if configuration.get("filters", {}).get("receipt_id") and not include_bronze:
        raise RuleError("filters.receipt_id: select the optional bronze source or remove the receipt filter")
    connection = storage.connect(run_id)
    aggregate_count = 0
    try:
        join = ""
        if include_bronze:
            metrics = _bronze_metrics(storage, run_id)
            schema = pa.schema([
                pa.field("shot_event_id", pa.string()),
                pa.field("receipt_count", pa.int64()),
                pa.field("duplicate_receipt_count", pa.int64()),
            ])
            connection.register("bronze_shot_metrics", pa.Table.from_pylist(metrics, schema=schema))
            join = "LEFT JOIN bronze_shot_metrics b ON b.shot_event_id = s.shot_event_id"
        conditions = ["s.run_id = ?"]
        parameters: list[Any] = [run_id]
        for key, value in configuration.get("filters", {}).items():
            if key == "issue_type":
                conditions.append("EXISTS (SELECT 1 FROM findings f WHERE f.run_id = s.run_id AND f.shot_event_id = s.shot_event_id AND f.issue_type = ?)")
                parameters.append(value)
            elif key == "receipt_id":
                conditions.append("EXISTS (SELECT 1 FROM receipts r WHERE r.run_id = s.run_id AND r.shot_event_id = s.shot_event_id AND r.receipt_id = ?)")
                parameters.append(value)
            elif key in FILTER_COLUMNS and value not in (None, ""):
                conditions.append(FILTER_COLUMNS[key])
                parameters.append(value)
        where = " AND ".join(conditions)
        for grain in configuration["grains"]:
            dimensions = DIMENSIONS[grain]
            selected = [f"{expression} AS {name}" for expression, name in dimensions]
            measures = [MEASURES[name] for name in configuration["measures"] if name in MEASURES]
            if include_bronze and "receipt_count" in configuration["measures"]:
                measures.append("COALESCE(SUM(b.receipt_count), 0) AS receipt_count")
            if include_bronze and "duplicate_receipt_count" in configuration["measures"]:
                measures.append("COALESCE(SUM(b.duplicate_receipt_count), 0) AS duplicate_receipt_count")
            group = ""
            order = ""
            if dimensions:
                expressions = [expression for expression, _ in dimensions]
                group = f" GROUP BY {', '.join(expressions)}"
                order = f" ORDER BY {', '.join(expressions)}"
            sql = f"""
                SELECT {', '.join(selected + measures)}
                FROM shots s
                JOIN households h ON h.household_id = s.household_id
                {join}
                WHERE {where}
                {group}
                {order}
            """
            rows = _rows(connection.execute(sql, parameters))
            output: list[dict[str, Any]] = []
            for row in rows:
                output.append({
                    **row,
                    "run_id": run_id,
                    "grain": grain,
                    "source_layers_json": json.dumps(configuration["source_layers"]),
                    "configuration_id": configuration["configuration_id"],
                    "configuration_version": configuration["version"],
                    "schema_version": SCHEMA_VERSION,
                })
                if len(output) >= 5000:
                    storage.append_batch(run_id, "gold_aggregates", output)
                    aggregate_count += len(output)
                    output.clear()
            if output:
                storage.append_batch(run_id, "gold_aggregates", output)
                aggregate_count += len(output)
        sequence_count = _build_dial_in_summary(storage, connection, run_id, configuration)
    finally:
        connection.close()
    status = "completed" if run.get("counts", {}).get("curated_shots") == run.get("counts", {}).get("expected_transmissions") and run.get("counts", {}).get("quarantined_records", 0) == 0 else "partial"
    source_datasets = ["shots", "households", "users", "machines", "findings", "dial_in_sequences"]
    if include_bronze:
        source_datasets.append("receipts")
    counts = {
        **run.get("counts", {}),
        "gold_aggregate_rows": aggregate_count,
        "gold_dial_in_sequences": sequence_count,
    }
    manifest = create_manifest(
        storage,
        run_id,
        "gold",
        configuration,
        source_datasets,
        ["gold_aggregates", "dial_in_summary", "daily_aggregates", "profile_popularity"],
        counts,
        status,
    )
    storage.update_run(
        run_id,
        status=status,
        counts=counts,
        gold_status=status,
        gold_stale=False,
        completed_stages=["configured", "generation", "bronze", "silver", "gold"],
    )
    return {"manifest": manifest, "counts": counts, "aggregate_count": aggregate_count, "sequence_count": sequence_count, "status": status}


def _build_dial_in_summary(storage: RunStorage, connection: Any, run_id: str, configuration: dict[str, Any]) -> int:
    sweet = configuration["sweet_spot"]
    count = 0
    buffer: list[dict[str, Any]] = []
    for batch in storage.iter_dataset(run_id, "dial_in_sequences"):
        for sequence in batch:
            shot_ids = json.loads(sequence["shot_ids_json"])
            if not shot_ids:
                continue
            placeholders = ",".join("?" for _ in shot_ids)
            shots = _rows(connection.execute(
                f"SELECT shot_event_id, beverage_ratio, duration_s, outcome FROM shots WHERE run_id = ? AND shot_event_id IN ({placeholders}) ORDER BY shot_timestamp_utc, shot_event_id",
                [run_id, *shot_ids],
            ))
            flags = [
                sweet["ratio_min"] <= (shot["beverage_ratio"] if shot["beverage_ratio"] is not None else -1) <= sweet["ratio_max"]
                and sweet["duration_min_s"] <= (shot["duration_s"] if shot["duration_s"] is not None else -1) <= sweet["duration_max_s"]
                and shot["outcome"] == sweet["outcome"]
                for shot in shots
            ]
            reached = any(flags)
            attempts = flags.index(True) + 1 if reached else None
            buffer.append({
                "sequence_id": sequence["sequence_id"],
                "run_id": run_id,
                "user_id": sequence["user_id"],
                "started_at_utc": sequence["started_at_utc"],
                "ended_at_utc": sequence["ended_at_utc"],
                "shot_ids_json": sequence["shot_ids_json"],
                "shot_count": sequence["shot_count"],
                "sweet_spot_reached": reached,
                "attempts_to_sweet_spot": attempts,
                "censored": not reached,
                "detector_version": f"{configuration['configuration_id']}-v{configuration['version']}",
                "source_layers_json": json.dumps(configuration["source_layers"]),
                "configuration_id": configuration["configuration_id"],
                "configuration_version": configuration["version"],
                "schema_version": SCHEMA_VERSION,
            })
            count += 1
            if len(buffer) >= 5000:
                storage.append_batch(run_id, "dial_in_summary", buffer)
                buffer.clear()
    if buffer:
        storage.append_batch(run_id, "dial_in_summary", buffer)
    return count


def gold_rows(storage: RunStorage, run_id: str, grain: str | None = None, limit: int = 100000) -> list[dict[str, Any]]:
    rows = storage.read_dataset(run_id, "gold_aggregates", limit)
    return [row for row in rows if grain is None or row["grain"] == grain][:limit]


def gold_kpis(row: dict[str, Any] | None, run: dict[str, Any]) -> dict[str, Any]:
    if row is None:
        return {"shot_count": 0, "active_users": 0, "active_machines": 0, "shots_per_active_user": 0, "beverage_mass_g": 0, "mean_duration_s": None, "successful_rate": 0, "deviating_rate": 0, "aborted_rate": 0, "transmission_completeness": run.get("counts", {}).get("transmission_completeness")}
    count = row.get("shot_count") or 0
    users = row.get("active_users") or 0
    return {
        **row,
        "shots_per_active_user": count / users if users else 0,
        "successful_rate": (row.get("successful_shots") or 0) / count if count else 0,
        "deviating_rate": (row.get("deviating_shots") or 0) / count if count else 0,
        "aborted_rate": (row.get("aborted_shots") or 0) / count if count else 0,
        "transmission_completeness": run.get("counts", {}).get("transmission_completeness"),
    }


def contributing_filters(row: dict[str, Any], configuration: dict[str, Any]) -> DashboardFilters:
    values = dict(configuration.get("filters", {}))
    for key in ("region", "city", "household_size", "household_id", "machine_id", "user_id", "profile_id", "profile_version", "coffee_id"):
        if row.get(key) is not None:
            values[key] = row[key]
    if row.get("shot_date"):
        values["start_date"] = row["shot_date"]
        values["end_date"] = row["shot_date"]
    return DashboardFilters(**values)


def current_gold_configuration(storage: RunStorage, run_id: str) -> dict[str, Any] | None:
    manifest = latest_manifest(storage, run_id, "gold")
    return manifest.get("configuration") if manifest else None
