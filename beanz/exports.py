from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Any, Iterable

from beanz.analytics import Analytics, DashboardFilters
from beanz.storage import RunStorage

MEASURES = {
    "pressure": "pressure_bar",
    "flow": "flow_ml_s",
    "temperature": "temperature_c",
    "beverage_weight": "beverage_weight_g",
    "shot_duration": "shot_duration_s",
}
ADDITIVE_MEASURES = {"beverage_weight", "shot_duration"}
TIME_SERIES_COLUMNS = [
    "run_id",
    "shot_id",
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


def _selected_shots(
    storage: RunStorage,
    run_ids: list[str],
    filters: dict[str, DashboardFilters],
    maximum_rows: int,
) -> dict[str, list[dict[str, Any]]]:
    selected: dict[str, list[dict[str, Any]]] = {}
    for run_id in run_ids:
        analytics = Analytics(storage, run_id)
        rows = analytics.filtered_shots(filters.get(run_id, DashboardFilters()), maximum_rows + 1)
        if len(rows) > maximum_rows:
            raise ValueError(f"Export scope for run {run_id} exceeds {maximum_rows} shots; narrow the filters")
        selected[run_id] = rows
    return selected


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
    unknown = set(measures) - set(MEASURES)
    if unknown:
        raise ValueError(f"measures: unsupported {', '.join(sorted(unknown))}")
    if not measures or not statistics:
        raise ValueError("Choose at least one measure and one statistic")
    invalid_stats = set(statistics) - {"mean", "min", "max", "sum"}
    if invalid_stats:
        raise ValueError(f"statistics: unsupported {', '.join(sorted(invalid_stats))}")
    if "sum" in statistics:
        invalid = set(measures) - ADDITIVE_MEASURES
        if invalid:
            raise ValueError("sum is only available for beverage weight and shot duration")
    selected = _selected_shots(storage, run_ids, filters, maximum_rows)
    keys = [(run_id, row["shot_event_id"] if grain == "shot" else None) for run_id, rows in selected.items() for row in rows]
    if grain == "run":
        keys = [(run_id, None) for run_id in run_ids]
    accumulators = {
        key: {measure: Statistics() for measure in measures}
        for key in keys
    }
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
    columns = ["run_id"] + (["shot_id"] if grain == "shot" else []) + [
        f"{statistic}_{MEASURES[measure]}" for measure in measures for statistic in statistics
    ]
    output_rows: list[dict[str, Any]] = []
    for key in keys:
        run_id, shot_id = key
        row: dict[str, Any] = {"run_id": run_id, "shot_id": shot_id}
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
                output_rows.append(
                    {
                        "run_id": run_id,
                        "shot_id": row["shot_event_id"],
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
                )
    return _csv(TIME_SERIES_COLUMNS, output_rows)
