from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

import streamlit as st

from beanz.analytics import Analytics, DashboardFilters
from beanz.exports import (
    MEASURES,
    combine_csv,
    count_table_rows,
    export_aggregate_csv,
    export_bronze_aggregate_csv,
    export_bronze_time_series_csv,
    export_table_csv,
    export_time_series_csv,
)
from beanz.schemas import DATASET_LAYERS
from beanz.storage import RunStorage
from beanz.ui.shared import dashboard_filters


def render_export(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Export")
    st.caption("Read persisted Bronze, Silver, and Gold scopes without mutating source layers")
    storage = RunStorage(data_root)
    runs = [run for run in storage.list_runs() if run.get("counts", {}).get("generated_shots", 0) > 0]
    if not runs:
        st.info("No persisted runs are available to export")
        return
    run_ids = st.multiselect("Runs to export", [run["run_id"] for run in runs], default=[runs[0]["run_id"]])
    if not run_ids:
        st.info("Select at least one run")
        return
    layers = st.multiselect("Source layers", ["bronze", "silver", "gold"], default=["silver"])
    if not layers:
        st.info("Select at least one layer")
        return
    mode = st.radio("Export mode", ["aggregate", "time_series", "dataset_table"], format_func=lambda value: {"aggregate": "Aggregate statistics", "time_series": "Individual sensor measurements", "dataset_table": "Selected dataset table"}[value], horizontal=True, key="export_mode")
    analytics = Analytics(storage, run_ids[0])
    filters = dashboard_filters(storage, analytics, "export_filters")
    st.caption("The same explicit filters are offered to every selected run. Empty additional-run scopes are not filled or mixed. Active filters: " + json.dumps(filters.active(), sort_keys=True))
    grain = "run"
    measures = list(MEASURES)
    statistics = ["mean", "min", "max"]
    dataset = "shots"
    table_filters = DashboardFilters()
    table_grain = None
    if mode == "aggregate":
        grain = st.selectbox("Aggregate grain", ["run", "shot", "receipt"], format_func=lambda value: f"per {value}", help="Receipt grain is available only for bronze")
        measures = st.multiselect("Measures", list(MEASURES), default=list(MEASURES))
        statistics = st.multiselect("Statistics", ["mean", "min", "max", "sum"], default=["mean", "min", "max"])
        if "gold" in layers:
            st.info("Gold aggregate exports preserve persisted values, dimension keys, and build-time filters. Statistic, date, issue, shot, and receipt widgets apply only to Silver/Bronze; direct Gold dimension filters remain applicable.")
    elif mode == "time_series":
        if "gold" in layers:
            st.error("Gold does not persist sensor samples. Select Silver and/or Bronze for time-series export; no values will be fabricated")
        st.caption("Silver emits curated samples. Bronze emits every matching receipt's samples, including duplicates, with receipt_id. Missing measurements remain empty")
    else:
        if len(layers) != 1:
            st.error("Selected dataset table mode requires exactly one layer")
        layer = layers[0]
        datasets = sorted(name for name, layer_name in DATASET_LAYERS.items() if layer_name == layer)
        dataset = st.selectbox("Dataset entity/table", datasets)
        col1, col2, col3 = st.columns(3)
        shot_id = col1.text_input("Shot/event ID filter (if applicable)")
        receipt_id = col2.text_input("Receipt ID filter (if applicable)")
        partition = col3.text_input("Partition / shot_date (YYYY-MM-DD)")
        table_grain = st.text_input("Gold aggregate grain filter (optional)") or None
        table_filters = DashboardFilters(shot_id=shot_id or None, receipt_id=receipt_id or None, start_date=partition or None, end_date=partition or None)
        st.caption("Only filters supported by the selected table are accepted; incompatible filters produce an explicit error rather than being ignored")
    if st.button("Preview and prepare CSV", type="primary", disabled=mode == "time_series" and "gold" in layers or mode == "dataset_table" and len(layers) != 1):
        try:
            documents: list[str] = []
            for run_id in run_ids:
                for layer in layers:
                    if mode == "aggregate" and layer == "silver":
                        if grain == "receipt":
                            raise ValueError("Receipt grain is available only for bronze")
                        documents.append(export_aggregate_csv(storage, [run_id], {run_id: filters}, grain, measures, statistics, config["analytics"]["max_export_rows"]))
                    elif mode == "aggregate" and layer == "bronze":
                        documents.append(export_bronze_aggregate_csv(storage, [run_id], {run_id: filters}, grain, measures, statistics, config["analytics"]["max_export_rows"]))
                    elif mode == "aggregate" and layer == "gold":
                        gold_filters = DashboardFilters(
                            region=filters.region,
                            city=filters.city,
                            household_size=filters.household_size,
                            household_id=filters.household_id,
                            machine_id=filters.machine_id,
                            user_id=filters.user_id,
                            profile_id=filters.profile_id,
                            profile_version=filters.profile_version,
                            coffee_id=filters.coffee_id,
                        )
                        documents.append(export_table_csv(storage, run_id, "gold", "gold_aggregates", gold_filters, table_grain, config["analytics"]["max_export_rows"]))
                    elif mode == "time_series" and layer == "silver":
                        documents.append(export_time_series_csv(storage, [run_id], {run_id: filters}, config["analytics"]["max_export_rows"]))
                    elif mode == "time_series" and layer == "bronze":
                        documents.append(export_bronze_time_series_csv(storage, [run_id], {run_id: filters}, config["analytics"]["max_export_rows"]))
                    elif mode == "dataset_table":
                        documents.append(export_table_csv(storage, run_id, layer, dataset, table_filters, table_grain, config["analytics"]["max_export_rows"]))
            content = combine_csv(documents)
            rows = list(csv.DictReader(io.StringIO(content)))
            st.session_state["prepared_layer_export"] = (content, f"beanz_{mode}_{run_ids[0]}.csv")
            st.success(f"Prepared {len(rows)} rows across runs {run_ids} and layers {layers}")
            st.caption(f"Keys and scope: mode={mode}, grain={grain if mode == 'aggregate' else table_grain}, dataset={dataset if mode == 'dataset_table' else 'sensor/aggregate records'}, filters={filters.active() if mode != 'dataset_table' else table_filters.active()}")
            st.dataframe(rows[:100], use_container_width=True, hide_index=True)
            if len(rows) > 100:
                st.caption("Preview shows the first 100 rows; the download contains the full bounded scope")
        except (ValueError, json.JSONDecodeError) as exc:
            st.error(str(exc))
    if st.session_state.get("prepared_layer_export"):
        content, filename = st.session_state["prepared_layer_export"]
        st.download_button("Download prepared layer-aware CSV", data=content, file_name=filename, mime="text/csv")
    if mode == "dataset_table" and len(layers) == 1:
        try:
            counts = {run_id: count_table_rows(storage, run_id, dataset, table_filters, table_grain, config["analytics"]["max_export_rows"]) for run_id in run_ids}
            st.caption(f"Estimated dataset-table row counts before download: {counts}")
        except ValueError as exc:
            st.error(str(exc))
