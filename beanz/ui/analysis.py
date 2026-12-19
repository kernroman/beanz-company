from __future__ import annotations

import json
import statistics
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import streamlit as st

from beanz.analytics import Analytics, DashboardFilters
from beanz.exports import MEASURES, export_aggregate_csv, export_time_series_csv
from beanz.reports import generate_html_report
from beanz.storage import RunStorage
from beanz.visualization import comparison_figure, map_figure, shot_figure, trend_figure

SECTIONS = ["Dashboard", "Shot investigation", "Dial-in & exports", "Report"]


def _drill(shot_id: str) -> None:
    st.session_state["shot_investigation_id"] = shot_id
    st.session_state["analysis_section"] = "Shot investigation"


def _distinct(storage: RunStorage, run_id: str, dataset: str, column: str, run_scoped: bool = True) -> list[Any]:
    connection = storage.connect(run_id)
    try:
        where = " WHERE run_id = ?" if run_scoped else ""
        parameters = [run_id] if run_scoped else []
        cursor = connection.execute(f"SELECT DISTINCT {column} AS value FROM {dataset}{where} ORDER BY value", parameters)
        return [row[0] for row in cursor.fetchall() if row[0] is not None]
    finally:
        connection.close()


def render_analysis(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Analysis")
    storage = RunStorage(data_root)
    runs = [run for run in storage.list_runs() if run["status"] in {"completed", "partial"}]
    if not runs:
        st.info("No completed or partial runs are available. Generate and persist a run in Data Generator first.")
        return
    run_id = st.selectbox("Persisted run", [run["run_id"] for run in runs], format_func=lambda identifier: next(f"{run['name']} — {run['status']}" for run in runs if run["run_id"] == identifier))
    analytics = Analytics(storage, run_id)
    filters = _filters(storage, analytics)
    st.caption("Active filters: " + (json.dumps(filters.active(), sort_keys=True) if filters.active() else "none"))
    section = st.radio("Analysis detail state", SECTIONS, horizontal=True, key="analysis_section")
    if section == "Dashboard":
        _dashboard(analytics, filters, config)
    elif section == "Shot investigation":
        _shot_investigation(storage, analytics, filters, config)
    elif section == "Dial-in & exports":
        _dial_in_and_exports(storage, analytics, filters, runs, config)
    else:
        _report(analytics, filters)


def _filters(storage: RunStorage, analytics: Analytics) -> DashboardFilters:
    run = analytics.run
    simulation = run["configuration"]["simulation"]
    start = date.fromisoformat(simulation["start_date"])
    end = start + timedelta(days=simulation["duration_days"] - 1)
    with st.expander("Dashboard filters", expanded=True):
        date_range = st.date_input("Shot date range", value=(start, end), min_value=start, max_value=end)
        col1, col2, col3 = st.columns(3)
        with col1:
            region = st.selectbox("Region", [None] + _distinct(storage, analytics.run_id, "households", "region", False))
            city = st.selectbox("City", [None] + _distinct(storage, analytics.run_id, "households", "city", False))
            sizes = _distinct(storage, analytics.run_id, "households", "household_size", False)
            household_size = st.selectbox("Household size", [None] + sizes)
        with col2:
            machine_id = st.selectbox("Beans Model T instance", [None] + _distinct(storage, analytics.run_id, "shots", "machine_id"))
            user_id = st.selectbox("Synthetic user", [None] + _distinct(storage, analytics.run_id, "shots", "user_id"))
            profile_id = st.selectbox("Database profile", [None] + _distinct(storage, analytics.run_id, "shots", "profile_id"))
        with col3:
            coffee_id = st.selectbox("Database coffee", [None] + _distinct(storage, analytics.run_id, "shots", "coffee_id"))
            issue_type = st.selectbox("Inferred issue type", [None] + _distinct(storage, analytics.run_id, "findings", "issue_type"))
            shot_id = st.text_input("Shot ID (optional)")
    start_date = date_range[0].isoformat() if isinstance(date_range, tuple) and len(date_range) == 2 else start.isoformat()
    end_date = date_range[1].isoformat() if isinstance(date_range, tuple) and len(date_range) == 2 else end.isoformat()
    return DashboardFilters(
        start_date=start_date,
        end_date=end_date,
        region=region,
        city=city,
        household_size=household_size,
        machine_id=machine_id,
        user_id=user_id,
        profile_id=profile_id,
        coffee_id=coffee_id,
        issue_type=issue_type,
        shot_id=shot_id or None,
    )


def _dashboard(analytics: Analytics, filters: DashboardFilters, config: dict[str, Any]) -> None:
    kpis = analytics.kpis(filters)
    if not kpis["shot_count"]:
        st.info("No curated shots match the active filters. Broaden the filters to continue.")
        return
    columns = st.columns(4)
    columns[0].metric("Curated shots", kpis["shot_count"])
    columns[1].metric("Active users", kpis["active_users"])
    columns[2].metric("Beans Model T instances", kpis["active_machines"])
    columns[3].metric("Shots / active user", f"{kpis['shots_per_active_user']:.2f}")
    columns = st.columns(4)
    columns[0].metric("Beverage mass (g)", f"{kpis['beverage_mass_g']:.1f}")
    columns[1].metric("Mean duration (s)", f"{kpis['mean_duration_s']:.1f}")
    columns[2].metric("Successful / deviating", f"{kpis['successful_rate']:.1%} / {kpis['deviating_rate']:.1%}")
    completeness = kpis["transmission_completeness"]
    columns[3].metric("Transmission completeness", f"{completeness:.1%}" if completeness is not None else "n/a", help=kpis["transmission_scope"])
    st.caption("Rates use filtered curated shots as denominator. Beverage mass sums nonmissing final scale measurements. Completeness is whole-run because missing shots have no filterable shot row.")
    trends = analytics.trends(filters)
    st.plotly_chart(trend_figure(trends), use_container_width=True)
    dimension = st.selectbox("Comparison dimension", ["region", "city", "household_size", "machine_id", "profile_name", "coffee_name"])
    comparison = analytics.comparison(dimension, filters)
    st.plotly_chart(comparison_figure(comparison, dimension), use_container_width=True)
    st.subheader("Offline synthetic Austria map")
    points = analytics.map_points(filters)
    st.plotly_chart(map_figure(points), use_container_width=True)
    st.dataframe(points, use_container_width=True, hide_index=True)
    if points:
        household = st.selectbox("Map household drill-down", [row["household_id"] for row in points], format_func=lambda identifier: next(f"{row['city']} — {row['shot_count']} shots" for row in points if row["household_id"] == identifier))
        household_shots = [row for row in analytics.filtered_shots(filters, 5000) if row["household_id"] == household]
        if household_shots and st.button("Open first shot for map household", on_click=_drill, args=(household_shots[0]["shot_event_id"],)):
            pass
    _findings_and_shots(analytics, filters)


def _findings_and_shots(analytics: Analytics, filters: DashboardFilters) -> None:
    findings = analytics.findings(filters)
    st.subheader("Heuristic findings")
    st.caption("Inferences, not confirmed diagnoses. Ground-truth fault labels are not inputs.")
    if findings:
        selected = st.dataframe(findings, use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="findings_drill_table")
        chosen = selected.get("selection", {}).get("rows", [])
        if chosen and st.button("Open shot from selected finding", on_click=_drill, args=(findings[chosen[0]]["shot_event_id"],)):
            pass
    else:
        st.info("No inferred issues match the active filters.")
    shots = analytics.filtered_shots(filters, config_limit(analytics))
    st.subheader("Contributing shots")
    if shots:
        selected = st.dataframe(shots, use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="shots_drill_table")
        chosen = selected.get("selection", {}).get("rows", [])
        if chosen and st.button("Open selected shot", on_click=_drill, args=(shots[chosen[0]]["shot_event_id"],)):
            pass


def config_limit(analytics: Analytics) -> int:
    return analytics.config["limits"]["max_dashboard_rows"]


def _shot_investigation(storage: RunStorage, analytics: Analytics, filters: DashboardFilters, config: dict[str, Any]) -> None:
    shots = analytics.filtered_shots(filters, config["limits"]["max_dashboard_rows"])
    if not shots:
        st.info("No shot matches the current filters.")
        return
    identifiers = [row["shot_event_id"] for row in shots]
    shot_id = st.selectbox("Shot to investigate", identifiers, key="shot_investigation_id")
    diagnostics = st.checkbox("Show simulation diagnostics and ground truth", value=False, help="Explicitly reveals injected faults and latent physical state; excluded from business analytics by default")
    detail = analytics.shot_detail(shot_id, diagnostics)
    if detail is None:
        st.warning("The selected shot is no longer available in this run")
        return
    shot = detail["shot"]
    st.subheader(f"Shot {shot_id}")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Outcome", shot["outcome"])
    col2.metric("Duration (s)", f"{shot['duration_s']:.2f}")
    col3.metric("Final beverage (g)", f"{shot['final_beverage_g']:.2f}" if shot["final_beverage_g"] is not None else "Missing")
    col4.metric("Resolved profile", f"v{shot['profile_version']}")
    st.json({
        "timestamp_utc": shot["shot_timestamp_utc"],
        "machine": "Beans Model T",
        "machine_id": shot["machine_id"],
        "user_id": shot["user_id"],
        "household_id": shot["household_id"],
        "profile_id": shot["profile_id"],
        "profile_version": shot["profile_version"],
        "coffee_id": shot["coffee_id"],
        "dose_g": shot["dose_g"],
        "grind_size_um": shot["grind_size_um"],
        "end_reason": shot["end_reason"],
        "quality_flags": shot["quality_flags"],
    })
    if detail["profile"]:
        with st.expander("Resolved database profile version"):
            st.json(detail["profile"])
    if detail["telemetry"]:
        st.plotly_chart(shot_figure(detail["telemetry"]), use_container_width=True)
    else:
        st.warning("No telemetry is available for this shot")
    if all(row.get("beverage_weight_g") is None for row in detail["telemetry"]):
        st.warning("Scale measurements are disconnected or missing. They are shown as gaps and are not interpolated.")
    st.subheader("Inferred findings")
    st.dataframe(detail["findings"], use_container_width=True, hide_index=True)
    if diagnostics and detail["ground_truth"]:
        with st.expander("Simulation diagnostics — ground truth, not business evidence", expanded=True):
            st.json(detail["ground_truth"])
            st.dataframe(detail["latent_telemetry"], use_container_width=True, hide_index=True)
    shot_filter = {analytics.run_id: DashboardFilters(shot_id=shot_id)}
    st.download_button(
        "Download shot sensor measurements CSV",
        data=export_time_series_csv(storage, [analytics.run_id], shot_filter, config["analytics"]["max_export_rows"]),
        file_name=f"beanz_{shot_id}_telemetry.csv",
        mime="text/csv",
    )
    st.download_button(
        "Download shot aggregate CSV",
        data=export_aggregate_csv(storage, [analytics.run_id], shot_filter, "shot", list(MEASURES), ["mean", "min", "max"], config["analytics"]["max_export_rows"]),
        file_name=f"beanz_{shot_id}_aggregate.csv",
        mime="text/csv",
    )


def _dial_in_and_exports(storage: RunStorage, analytics: Analytics, filters: DashboardFilters, runs: list[dict[str, Any]], config: dict[str, Any]) -> None:
    sequences = analytics.dial_in_sequences(filters)
    st.subheader("Grind-size dial-in sequences")
    reached = [row["attempts_to_sweet_spot"] for row in sequences if row["sweet_spot_reached"] and row["attempts_to_sweet_spot"] is not None]
    censored = sum(1 for row in sequences if row["censored"])
    col1, col2, col3 = st.columns(3)
    col1.metric("Sequences", len(sequences))
    col2.metric("Mean attempts when reached", f"{statistics.fmean(reached):.2f}" if reached else "n/a")
    col3.metric("Censored / not reached", censored)
    st.caption(f"Maximum gap: {analytics.config['analytics']['max_dial_in_gap_hours']} h. Sweet spot: ratio {analytics.config['analytics']['sweet_spot_ratio_min']}–{analytics.config['analytics']['sweet_spot_ratio_max']}, duration {analytics.config['analytics']['sweet_spot_duration_min_s']}–{analytics.config['analytics']['sweet_spot_duration_max_s']} s, successful outcome.")
    if sequences:
        st.dataframe(sequences, use_container_width=True, hide_index=True)
        sequence_id = st.selectbox("Sequence to inspect", [row["sequence_id"] for row in sequences])
        sequence = next(row for row in sequences if row["sequence_id"] == sequence_id)
        identifiers = set(json.loads(sequence["shot_ids_json"]))
        user_shots = analytics.filtered_shots(DashboardFilters(user_id=sequence["user_id"]), config["limits"]["max_dashboard_rows"])
        st.dataframe([row for row in user_shots if row["shot_event_id"] in identifiers], use_container_width=True, hide_index=True)
    else:
        st.info("No multi-shot dial-in sequences match the active filters.")
    st.subheader("Filtered CSV export")
    st.caption("The active filters are applied to every selected run. Run-specific machine, user, or shot filters can produce an empty additional-run scope rather than silently mixing data.")
    with st.form("export_configuration"):
        run_ids = st.multiselect("Runs to export", [run["run_id"] for run in runs], default=[analytics.run_id])
        mode = st.radio("Export mode", ["aggregate", "time_series"], horizontal=True)
        grain = st.selectbox("Aggregate grain", ["run", "shot"], format_func=lambda value: f"per {value}")
        measures = st.multiselect("Measures", list(MEASURES), default=list(MEASURES))
        statistics_selected = st.multiselect("Statistics", ["mean", "min", "max", "sum"], default=["mean", "min", "max"])
        submitted = st.form_submit_button("Prepare CSV")
        if submitted:
            filter_map = {run_id: filters for run_id in run_ids}
            if mode == "time_series":
                content = export_time_series_csv(storage, run_ids, filter_map, config["analytics"]["max_export_rows"])
            else:
                content = export_aggregate_csv(storage, run_ids, filter_map, grain, measures, statistics_selected, config["analytics"]["max_export_rows"])
            st.session_state["prepared_export"] = (content, f"beanz_{mode}_{analytics.run_id}.csv")
    if st.session_state.get("prepared_export"):
        content, filename = st.session_state["prepared_export"]
        st.download_button("Download prepared CSV", data=content, file_name=filename, mime="text/csv")


def _report(analytics: Analytics, filters: DashboardFilters) -> None:
    st.subheader("Static HTML management report")
    st.caption("Includes run identity, generation timestamp, active filters, KPI definitions, charts, findings, methodology, and representative shot references")
    if st.button("Generate report from current filters"):
        st.session_state["prepared_report"] = generate_html_report(analytics, filters)
    if st.session_state.get("prepared_report"):
        st.download_button("Download HTML report", data=st.session_state["prepared_report"], file_name=f"beanz_report_{analytics.run_id}.html", mime="text/html")
