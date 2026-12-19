from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import streamlit as st

from beanz.analytics import Analytics, DashboardFilters
from beanz.processing import layer_state
from beanz.storage import RunStorage
from beanz.visualization import shot_figure


def distinct(storage: RunStorage, run_id: str, dataset: str, column: str, run_scoped: bool = True) -> list[Any]:
    connection = storage.connect(run_id)
    try:
        where = " WHERE run_id = ?" if run_scoped else ""
        parameters = [run_id] if run_scoped else []
        cursor = connection.execute(f"SELECT DISTINCT {column} AS value FROM {dataset}{where} ORDER BY value", parameters)
        return [row[0] for row in cursor.fetchall() if row[0] is not None]
    finally:
        connection.close()


def _select(label: str, options: list[Any], key: str) -> Any:
    return st.selectbox(label, [None, *options], format_func=lambda value: "All" if value is None else str(value), key=key)


def dashboard_filters(storage: RunStorage, analytics: Analytics, prefix: str, include_receipt: bool = True) -> DashboardFilters:
    simulation = analytics.run["configuration"]["simulation"]
    start = date.fromisoformat(simulation["start_date"])
    end = start + timedelta(days=simulation["duration_days"] - 1)
    with st.expander("Composable source filters", expanded=True):
        date_range = st.date_input("Shot date range", value=(start, end), min_value=start, max_value=end, key=f"{prefix}_dates")
        col1, col2, col3 = st.columns(3)
        with col1:
            region = _select("Region", distinct(storage, analytics.run_id, "households", "region", False), f"{prefix}_region")
            city = _select("City", distinct(storage, analytics.run_id, "households", "city", False), f"{prefix}_city")
            household_size = _select("Household size", distinct(storage, analytics.run_id, "households", "household_size", False), f"{prefix}_size")
        with col2:
            machine_id = _select("Beanz BaristaMasta Bro instance", distinct(storage, analytics.run_id, "shots", "machine_id"), f"{prefix}_machine")
            user_id = _select("Synthetic user", distinct(storage, analytics.run_id, "shots", "user_id"), f"{prefix}_user")
            profile_id = _select("Database profile", distinct(storage, analytics.run_id, "shots", "profile_id"), f"{prefix}_profile")
        with col3:
            coffee_id = _select("Database coffee", distinct(storage, analytics.run_id, "shots", "coffee_id"), f"{prefix}_coffee")
            issue_type = _select("Inferred issue type", distinct(storage, analytics.run_id, "findings", "issue_type"), f"{prefix}_issue")
            shot_id = st.text_input("Shot/event ID (optional)", key=f"{prefix}_shot")
            receipt_id = st.text_input("Receipt ID (optional)", key=f"{prefix}_receipt") if include_receipt else ""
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
        receipt_id=receipt_id or None,
    )


def filters_from_mapping(values: dict[str, Any]) -> DashboardFilters:
    supported = {field: values.get(field) for field in DashboardFilters.__dataclass_fields__}
    return DashboardFilters(**supported)


def render_processing_status(storage: RunStorage, run_id: str, layer: str) -> None:
    state = layer_state(storage, run_id, layer)
    st.subheader(f"{layer.title()} processing status")
    col1, col2, col3 = st.columns(3)
    col1.metric("Current successful layer", state["current_status"])
    col2.metric("Latest attempt", state["latest_status"])
    col3.metric("Current processing-run ID", state["current_processing_run_id"] or "None")
    latest = state["latest_attempt"]
    if latest:
        st.json({
            "processing_run_id": latest["processing_run_id"],
            "user_comment": latest["user_comment"] or "No comment",
            "started_at_utc": latest["started_at_utc"],
            "ended_at_utc": latest["ended_at_utc"],
            "status": latest["status"],
            "source_scope": latest["source_scope"],
            "source_hash": latest["source_hash"],
            "rule_set_id": latest["rule_set_id"],
            "rule_set_version": latest["rule_set_version"],
            "configuration_id": latest["configuration_id"],
            "configuration_version": latest["configuration_version"],
            "counts": latest["counts"],
            "errors": latest["errors"],
        })
        if latest["status"] == "failed" and state["current_processing_run_id"]:
            st.warning("The latest attempt failed. The separately identified current successful output was retained; this failed attempt is not current output.")
    else:
        st.info("No explicit processing attempt has been recorded for this run and layer.")


def render_shot_detail(storage: RunStorage, analytics: Analytics, filters: DashboardFilters, config: dict[str, Any], prefix: str) -> str | None:
    shots = analytics.filtered_shots(filters, config["limits"]["max_dashboard_rows"])
    if not shots:
        st.info("No curated shot matches the active source filters.")
        return None
    identifiers = [row["shot_event_id"] for row in shots]
    shot_id = st.selectbox("Curated shot to investigate", identifiers, key=f"{prefix}_detail_shot")
    diagnostics = st.checkbox("Show simulation diagnostics and ground truth", key=f"{prefix}_diagnostics", help="Explicitly reveals injected faults and latent state; ordinary Silver/Gold analysis excludes them")
    detail = analytics.shot_detail(shot_id, diagnostics)
    if detail is None:
        st.warning("The selected shot is no longer available")
        return None
    shot = detail["shot"]
    st.subheader(f"Shot {shot_id}")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Outcome", shot["outcome"])
    col2.metric("Duration (s)", f"{shot['duration_s']:.2f}")
    col3.metric("Final beverage (g)", f"{shot['final_beverage_g']:.2f}" if shot["final_beverage_g"] is not None else "Missing")
    col4.metric("Resolved profile", f"v{shot['profile_version']}")
    st.json({
        "layer": "silver",
        "timestamp_utc": shot["shot_timestamp_utc"],
        "machine": "Beanz BaristaMasta Bro",
        "machine_id": shot["machine_id"],
        "user_id": shot["user_id"],
        "household_id": shot["household_id"],
        "profile_id": shot["profile_id"],
        "profile_version": shot["profile_version"],
        "coffee_id": shot["coffee_id"],
        "dose_g": shot["dose_g"],
        "grind_size_um": shot["grind_size_um"],
        "silver_rule_set_id": shot.get("silver_rule_set_id"),
        "silver_rule_set_version": shot.get("silver_rule_set_version"),
        "source_receipt_ids_json": shot.get("source_receipt_ids_json"),
        "quality_flags": shot["quality_flags"],
    })
    if detail["profile"]:
        with st.expander("Resolved shared-catalog profile version"):
            st.json(detail["profile"])
    if detail["telemetry"]:
        st.plotly_chart(shot_figure(detail["telemetry"]), use_container_width=True)
    else:
        st.warning("No telemetry is available for this shot")
    if detail["telemetry"] and all(row.get("beverage_weight_g") is None for row in detail["telemetry"]):
        st.warning("Scale measurements are missing and are shown as gaps without interpolation")
    st.subheader("Silver findings and rule provenance")
    st.dataframe(detail["findings"], use_container_width=True, hide_index=True)
    if diagnostics and detail["ground_truth"]:
        with st.expander("Simulation diagnostics — ground truth, not business evidence", expanded=True):
            st.json(detail["ground_truth"])
            st.dataframe(detail["latent_telemetry"], use_container_width=True, hide_index=True)
    return shot_id
