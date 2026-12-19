from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import Any, Iterable, Iterator

from beanz.analytics import Analytics, DashboardFilters
from beanz.processing import layer_state
from beanz.schemas import DATASET_LAYERS, SCHEMAS
from beanz.storage import RunStorage

csv.field_size_limit(64 * 1024 * 1024)

MEASURES = {
    "pressure": "pressure_bar",
    "flow": "flow_ml_s",
    "temperature": "temperature_c",
    "beverage_weight": "beverage_weight_g",
    "shot_duration": "shot_duration_s",
}
ADDITIVE_MEASURES = {"beverage_weight", "shot_duration"}


def ensure_layer_available(storage: RunStorage, run_id: str, layer: str) -> None:
    if layer == "bronze":
        available = bool(storage.dataset_files(run_id, "receipts") or storage.dataset_files(run_id, "generated_shots"))
        if not available:
            raise ValueError(f"Bronze is unavailable/missing for run {run_id}")
        return
    if layer not in {"silver", "gold"}:
        raise ValueError(f"Unsupported export layer {layer}")
    state = layer_state(storage, run_id, layer)
    if not state["output_available"] and state["current_manifest"] is None:
        latest = state["latest_attempt"]
        detail = f"; latest attempt {latest['processing_run_id']} is {latest['status']}" if latest else ""
        raise ValueError(f"{layer.title()} is unavailable/unbuilt for run {run_id}{detail}")


TIME_SERIES_COLUMNS = [
    "layer",
    "run_id",
    "shot_id",
    "receipt_id",
    "sample_index",
    "elapsed_time_s",
    "phase_id",
    "control_mode",
    "pressure_bar",
    "flow_ml_s",
    "temperature_c",
    "beverage_weight_g",
    "timestamp_utc",
    "pressure_target_bar",
    "flow_target_ml_s",
]


@dataclass
class Statistics:
    count: int = 0
    total: float = 0.0
    minimum: float | None = None
    maximum: float | None = None

    def add(self, value: float | None) -> None:
        if value is None:
            return
        self.count += 1
        self.total += value
        self.minimum = value if self.minimum is None else min(self.minimum, value)
        self.maximum = value if self.maximum is None else max(self.maximum, value)

    def get(self, statistic: str) -> float | None:
        if not self.count:
            return None
        if statistic == "mean":
            return self.total / self.count
        if statistic == "min":
            return self.minimum
        if statistic == "max":
            return self.maximum
        if statistic == "sum":
            return self.total
        raise ValueError(f"Unsupported statistic {statistic}")


def _number(value: Any) -> str:
    if value is None:
        return ""
    return f"{float(value):.6f}"


def _csv(columns: list[str], rows: Iterable[dict[str, Any]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\r\n", extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return output.getvalue()


def combine_csv(documents: Iterable[str]) -> str:
    columns: list[str] = []
    rows: list[dict[str, str]] = []
    for document in documents:
        reader = csv.DictReader(io.StringIO(document))
        for column in reader.fieldnames or []:
            if column not in columns:
                columns.append(column)
        rows.extend(dict(row) for row in reader)
    return _csv(columns, rows)


def _selected_shots(storage: RunStorage, run_ids: list[str], filters: dict[str, DashboardFilters], maximum_rows: int) -> dict[str, list[dict[str, Any]]]:
    selected: dict[str, list[dict[str, Any]]] = {}
    for run_id in run_ids:
        ensure_layer_available(storage, run_id, "silver")
        analytics = Analytics(storage, run_id)
        rows = analytics.filtered_shots(filters.get(run_id, DashboardFilters()), maximum_rows + 1)
        if len(rows) > maximum_rows:
            raise ValueError(f"Export scope for run {run_id} exceeds {maximum_rows} shots; narrow the filters")
        selected[run_id] = rows
    return selected


def _validate_statistics(measures: list[str], statistics: list[str]) -> None:
    unknown = set(measures) - set(MEASURES)
    if unknown:
        raise ValueError(f"measures: unsupported {', '.join(sorted(unknown))}")
    if not measures or not statistics:
        raise ValueError("Choose at least one measure and one statistic")
    invalid_stats = set(statistics) - {"mean", "min", "max", "sum"}
    if invalid_stats:
        raise ValueError(f"statistics: unsupported {', '.join(sorted(invalid_stats))}")
    if "sum" in statistics and set(measures) - ADDITIVE_MEASURES:
        raise ValueError("sum is only available for beverage weight and shot duration")


def export_aggregate_csv(
    storage: RunStorage,
    run_ids: list[str],
    filters: dict[str, DashboardFilters],
    grain: str,
    measures: list[str],
    statistics: list[str],
    maximum_rows: int = 100000,
) -> str:
    if grain not in {"run", "shot"}:
        raise ValueError("grain: choose per run or per shot")
    _validate_statistics(measures, statistics)
    selected = _selected_shots(storage, run_ids, filters, maximum_rows)
    keys = [(run_id, row["shot_event_id"] if grain == "shot" else None) for run_id, rows in selected.items() for row in rows]
    if grain == "run":
        keys = [(run_id, None) for run_id in run_ids]
    accumulators = {key: {measure: Statistics() for measure in measures} for key in keys}
    for run_id, rows in selected.items():
        for row in rows:
            key = (run_id, row["shot_event_id"] if grain == "shot" else None)
            if key not in accumulators:
                continue
            if "beverage_weight" in measures:
                accumulators[key]["beverage_weight"].add(row.get("final_beverage_g"))
            if "shot_duration" in measures:
                accumulators[key]["shot_duration"].add(row.get("duration_s"))
    sample_measures = [measure for measure in ("pressure", "flow", "temperature") if measure in measures]
    if sample_measures:
        for run_id, rows in selected.items():
            shot_keys = {row["shot_event_id"]: (run_id, row["shot_event_id"] if grain == "shot" else None) for row in rows}
            for batch in storage.iter_dataset(run_id, "telemetry"):
                for row in batch:
                    key = shot_keys.get(row["shot_event_id"])
                    if key not in accumulators:
                        continue
                    for measure in sample_measures:
                        accumulators[key][measure].add(row.get(MEASURES[measure]))
    columns = ["layer", "run_id"] + (["shot_id"] if grain == "shot" else []) + [
        f"{statistic}_{MEASURES[measure]}" for measure in measures for statistic in statistics
    ]
    output_rows: list[dict[str, Any]] = []
    for key in keys:
        run_id, shot_id = key
        row: dict[str, Any] = {"layer": "silver", "run_id": run_id, "shot_id": shot_id}
        for measure in measures:
            for statistic in statistics:
                row[f"{statistic}_{MEASURES[measure]}"] = _number(accumulators[key][measure].get(statistic))
        output_rows.append(row)
    return _csv(columns, output_rows)


def export_time_series_csv(
    storage: RunStorage,
    run_ids: list[str],
    filters: dict[str, DashboardFilters],
    maximum_rows: int = 100000,
) -> str:
    selected = _selected_shots(storage, run_ids, filters, maximum_rows)
    output_rows: list[dict[str, Any]] = []
    for run_id, rows in selected.items():
        identifiers = {row["shot_event_id"] for row in rows}
        for batch in storage.iter_dataset(run_id, "telemetry"):
            for row in batch:
                if row["shot_event_id"] not in identifiers:
                    continue
                if len(output_rows) >= maximum_rows:
                    raise ValueError(f"Time-series export exceeds {maximum_rows} rows; narrow the filters or select a shot")
                output_rows.append(_telemetry_export_row("silver", run_id, row, ""))
    return _csv(TIME_SERIES_COLUMNS, output_rows)


def _telemetry_export_row(layer: str, run_id: str, row: dict[str, Any], receipt_id: str) -> dict[str, Any]:
    return {
        "layer": layer,
        "run_id": run_id,
        "shot_id": row.get("shot_event_id") or row.get("shot_id"),
        "receipt_id": receipt_id,
        "sample_index": _number(row.get("sample_index")),
        "elapsed_time_s": _number(row.get("elapsed_time_s")),
        "phase_id": row.get("phase_id") or "",
        "control_mode": row.get("control_mode") or "",
        "pressure_bar": _number(row.get("pressure_bar")),
        "flow_ml_s": _number(row.get("flow_ml_s")),
        "temperature_c": _number(row.get("temperature_c")),
        "beverage_weight_g": _number(row.get("beverage_weight_g")),
        "timestamp_utc": row.get("timestamp_utc") or "",
        "pressure_target_bar": _number(row.get("pressure_target_bar")),
        "flow_target_ml_s": _number(row.get("flow_target_ml_s")),
    }


def _issue_shot_ids(storage: RunStorage, run_id: str, issue_type: str | None) -> set[str] | None:
    if not issue_type:
        return None
    connection = storage.connect(run_id)
    try:
        return {row[0] for row in connection.execute("SELECT shot_event_id FROM findings WHERE run_id = ? AND issue_type = ?", [run_id, issue_type]).fetchall()}
    finally:
        connection.close()


def _bronze_matches(receipt: dict[str, Any], payload: dict[str, Any], filters: DashboardFilters, issue_shots: set[str] | None) -> bool:
    shot = payload.get("shot", {})
    entities = payload.get("entities", {})
    household = entities.get("household", {})
    if filters.receipt_id and receipt.get("receipt_id") != filters.receipt_id:
        return False
    if filters.shot_id and shot.get("shot_event_id") != filters.shot_id:
        return False
    if filters.start_date and shot.get("shot_date", "") < filters.start_date:
        return False
    if filters.end_date and shot.get("shot_date", "") > filters.end_date:
        return False
    for field, expected in (("machine_id", filters.machine_id), ("user_id", filters.user_id), ("profile_id", filters.profile_id), ("profile_version", filters.profile_version), ("coffee_id", filters.coffee_id), ("household_id", filters.household_id)):
        if expected is not None and shot.get(field) != expected:
            return False
    for field, expected in (("region", filters.region), ("city", filters.city), ("household_size", filters.household_size)):
        if expected is not None and household.get(field) != expected:
            return False
    if issue_shots is not None and shot.get("shot_event_id") not in issue_shots:
        return False
    return True


def _iter_bronze(storage: RunStorage, run_id: str, filters: DashboardFilters) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    ensure_layer_available(storage, run_id, "bronze")
    issue_shots = _issue_shot_ids(storage, run_id, filters.issue_type)
    for batch in storage.iter_dataset(run_id, "receipts"):
        for receipt in sorted(batch, key=lambda row: row["arrival_sequence"]):
            try:
                payload = json.loads(receipt["payload_json"])
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(payload, dict) or not isinstance(payload.get("shot"), dict) or not isinstance(payload.get("telemetry"), list):
                continue
            if _bronze_matches(receipt, payload, filters, issue_shots):
                yield receipt, payload


def export_bronze_time_series_csv(storage: RunStorage, run_ids: list[str], filters: dict[str, DashboardFilters], maximum_rows: int = 100000) -> str:
    rows: list[dict[str, Any]] = []
    for run_id in run_ids:
        for receipt, payload in _iter_bronze(storage, run_id, filters.get(run_id, DashboardFilters())):
            for sample in payload["telemetry"]:
                if not isinstance(sample, dict):
                    continue
                if len(rows) >= maximum_rows:
                    raise ValueError(f"Time-series export exceeds {maximum_rows} rows; narrow the filters")
                row = dict(sample)
                row["shot_event_id"] = payload["shot"]["shot_event_id"]
                rows.append(_telemetry_export_row("bronze", run_id, row, receipt["receipt_id"]))
    return _csv(TIME_SERIES_COLUMNS, rows)


def export_bronze_aggregate_csv(
    storage: RunStorage,
    run_ids: list[str],
    filters: dict[str, DashboardFilters],
    grain: str,
    measures: list[str],
    statistics: list[str],
    maximum_rows: int = 100000,
) -> str:
    if grain not in {"run", "shot", "receipt"}:
        raise ValueError("Bronze grain: choose run, shot, or receipt")
    _validate_statistics(measures, statistics)
    accumulators: dict[tuple[str, str | None, str | None], dict[str, Statistics]] = {}
    receipt_ids: dict[tuple[str, str | None, str | None], list[str]] = {}
    for run_id in run_ids:
        for receipt, payload in _iter_bronze(storage, run_id, filters.get(run_id, DashboardFilters())):
            shot_id = payload["shot"]["shot_event_id"]
            key = (run_id, shot_id if grain in {"shot", "receipt"} else None, receipt["receipt_id"] if grain == "receipt" else None)
            if key not in accumulators:
                if len(accumulators) >= maximum_rows:
                    raise ValueError(f"Bronze aggregate exceeds {maximum_rows} groups; narrow the filters")
                accumulators[key] = {measure: Statistics() for measure in measures}
                receipt_ids[key] = []
            receipt_ids[key].append(receipt["receipt_id"])
            shot = payload["shot"]
            if "beverage_weight" in measures:
                accumulators[key]["beverage_weight"].add(shot.get("final_beverage_g"))
            if "shot_duration" in measures:
                accumulators[key]["shot_duration"].add(shot.get("duration_s"))
            for sample in payload["telemetry"]:
                if not isinstance(sample, dict):
                    continue
                for measure in ("pressure", "flow", "temperature"):
                    if measure in measures:
                        accumulators[key][measure].add(sample.get(MEASURES[measure]))
    columns = ["layer", "run_id", "shot_id", "receipt_id", "receipt_ids_json", "receipt_count"] + [
        f"{statistic}_{MEASURES[measure]}" for measure in measures for statistic in statistics
    ]
    rows: list[dict[str, Any]] = []
    for (run_id, shot_id, receipt_id), measures_value in accumulators.items():
        row: dict[str, Any] = {
            "layer": "bronze",
            "run_id": run_id,
            "shot_id": shot_id,
            "receipt_id": receipt_id,
            "receipt_ids_json": json.dumps(receipt_ids[(run_id, shot_id, receipt_id)]),
            "receipt_count": _number(len(receipt_ids[(run_id, shot_id, receipt_id)])),
        }
        for measure in measures:
            for statistic in statistics:
                row[f"{statistic}_{MEASURES[measure]}"] = _number(measures_value[measure].get(statistic))
        rows.append(row)
    return _csv(columns, rows)


def _table_row_matches(row: dict[str, Any], filters: DashboardFilters, grain: str | None) -> bool:
    if grain is not None and row.get("grain") != grain:
        return False
    if filters.shot_id:
        identifiers = {row.get("shot_event_id"), row.get("shot_id")} - {None}
        if identifiers:
            if filters.shot_id not in identifiers:
                return False
        elif row.get("shot_ids_json"):
            if filters.shot_id not in json.loads(row["shot_ids_json"]):
                return False
        else:
            return False
    if filters.receipt_id:
        if row.get("receipt_id") == filters.receipt_id:
            pass
        elif row.get("source_receipt_ids_json") and filters.receipt_id in json.loads(row["source_receipt_ids_json"]):
            pass
        else:
            return False
    direct_fields = {
        "region": filters.region,
        "city": filters.city,
        "household_size": filters.household_size,
        "household_id": filters.household_id,
        "machine_id": filters.machine_id,
        "user_id": filters.user_id,
        "profile_id": filters.profile_id,
        "profile_version": filters.profile_version,
        "coffee_id": filters.coffee_id,
        "issue_type": filters.issue_type,
    }
    for field, expected in direct_fields.items():
        if expected is not None and row.get(field) != expected:
            return False
    date_value = row.get("shot_date") or str(row.get("shot_timestamp_utc") or row.get("received_at_utc") or "")[:10]
    if filters.start_date and (not date_value or date_value < filters.start_date):
        return False
    if filters.end_date and (not date_value or date_value > filters.end_date):
        return False
    return True


def _validate_table_filters(dataset: str, filters: DashboardFilters) -> None:
    columns = set(SCHEMAS[dataset].names)
    direct = {
        "region": filters.region,
        "city": filters.city,
        "household_size": filters.household_size,
        "household_id": filters.household_id,
        "machine_id": filters.machine_id,
        "user_id": filters.user_id,
        "profile_id": filters.profile_id,
        "profile_version": filters.profile_version,
        "coffee_id": filters.coffee_id,
        "issue_type": filters.issue_type,
    }
    for field, value in direct.items():
        if value is not None and field not in columns:
            raise ValueError(f"Filter {field} is not available for dataset {dataset}; choose a compatible layer/table")
    if filters.shot_id and not {"shot_event_id", "shot_id", "shot_ids_json"}.intersection(columns):
        raise ValueError(f"Shot filtering is not available for dataset {dataset}")
    if filters.receipt_id and not {"receipt_id", "source_receipt_ids_json"}.intersection(columns):
        raise ValueError(f"Receipt filtering is not available for dataset {dataset}")
    if (filters.start_date or filters.end_date) and not {"shot_date", "shot_timestamp_utc", "received_at_utc"}.intersection(columns):
        raise ValueError(f"Date filtering is not available for dataset {dataset}")


def export_table_csv(
    storage: RunStorage,
    run_id: str,
    layer: str,
    dataset: str,
    filters: DashboardFilters | None = None,
    grain: str | None = None,
    maximum_rows: int = 100000,
) -> str:
    filters = filters or DashboardFilters()
    if dataset not in SCHEMAS or DATASET_LAYERS[dataset] != layer:
        raise ValueError(f"Dataset {dataset} is not available in layer {layer}")
    ensure_layer_available(storage, run_id, layer)
    _validate_table_filters(dataset, filters)
    columns = ["layer"] + list(SCHEMAS[dataset].names)
    rows: list[dict[str, Any]] = []
    for batch in storage.iter_dataset(run_id, dataset):
        for source in batch:
            if not _table_row_matches(source, filters, grain):
                continue
            if len(rows) >= maximum_rows:
                raise ValueError(f"Export exceeds {maximum_rows} rows; narrow the scope")
            row: dict[str, Any] = {"layer": layer}
            for column in SCHEMAS[dataset].names:
                value = source.get(column)
                if value is None:
                    row[column] = ""
                elif isinstance(value, bool):
                    row[column] = "true" if value else "false"
                elif isinstance(value, (int, float)):
                    row[column] = _number(value)
                elif isinstance(value, (dict, list)):
                    row[column] = json.dumps(value, sort_keys=True)
                else:
                    row[column] = str(value)
            rows.append(row)
    return _csv(columns, rows)


def count_table_rows(storage: RunStorage, run_id: str, dataset: str, filters: DashboardFilters | None = None, grain: str | None = None, maximum_rows: int = 100000) -> int:
    filters = filters or DashboardFilters()
    if dataset not in SCHEMAS:
        raise ValueError(f"Unknown dataset {dataset}")
    ensure_layer_available(storage, run_id, DATASET_LAYERS[dataset])
    _validate_table_filters(dataset, filters)
    count = 0
    for batch in storage.iter_dataset(run_id, dataset):
        for row in batch:
            if _table_row_matches(row, filters, grain):
                count += 1
                if count > maximum_rows:
                    raise ValueError(f"Export exceeds {maximum_rows} rows; narrow the scope")
    return count
