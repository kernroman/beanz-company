from __future__ import annotations

import copy
import json
import statistics
from pathlib import Path
from typing import Any

import streamlit as st

from beanz.analytics import Analytics
from beanz.gold import contributing_filters, gold_kpis, gold_rows
from beanz.manifests import latest_manifest
from beanz.processing import layer_state, process_layer
from beanz.reports import generate_html_report
from beanz.rules import RuleError, RuleStore
from beanz.storage import RunStorage
from beanz.ui.shared import dashboard_filters, filters_from_mapping, render_processing_status, render_shot_detail
from beanz.visualization import comparison_figure, map_figure, trend_figure

SECTIONS = ["Build & rules", "Dashboard", "Shots & findings", "Dial-in & report"]
GRAIN_DIMENSION = {
    "coffee": "coffee_name",
    "profile": "profile_name",
    "user": "user_id",
    "time_period": "shot_date",
    "region": "city",
    "household": "household_id",
    "household_size": "household_size",
    "machine": "machine_id",
}


def _drill(shot_id: str) -> None:
    st.session_state["gold_section"] = "Shots & findings"
    st.session_state["gold_detail_detail_shot"] = shot_id


def render_gold(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Gold")
    st.caption("Build and explore versioned business aggregates from Silver and explicitly selected optional Bronze inputs")
    storage = RunStorage(data_root)
    runs = [run for run in storage.list_runs() if run.get("counts", {}).get("generated_shots", 0) > 0]
    if not runs:
        st.info("No persisted run is available. Generate Bronze in Data Generator first.")
        return
    run_id = st.selectbox("Gold run scope", [run["run_id"] for run in runs], format_func=lambda identifier: next(f"{run['name']} — {run['status']}" for run in runs if run["run_id"] == identifier), key="gold_run")
    run = storage.load_run(run_id)
    state = layer_state(storage, run_id, "gold")
    manifest = state["current_manifest"]
    silver_state = layer_state(storage, run_id, "silver")
    if silver_state["current_status"] == "unbuilt":
        st.warning("Silver is unbuilt. Gold processing can be attempted, but it will fail until Silver has a current successful build.")
    if manifest:
        st.caption(f"Current successful Gold build {manifest['build_id']} · {manifest['status']} · configuration v{manifest['configuration']['version']} · sources {', '.join(manifest['configuration']['source_layers'])}")
    else:
        st.warning("Gold is unbuilt for this run")
    if run.get("gold_stale") and manifest:
        st.warning("Silver changed after this Gold build; the current Gold output is stale until explicitly processed again.")
    render_processing_status(storage, run_id, "gold")
    section = st.radio("Gold workflow", SECTIONS, horizontal=True, key="gold_section")
    if section == "Build & rules":
        _build(storage, run_id)
    elif section == "Dashboard":
        _dashboard(storage, run_id, config)
    elif section == "Shots & findings":
        _shots(storage, run_id, config)
    else:
        _dial_in_and_report(storage, run_id)


def _build(storage: RunStorage, run_id: str) -> None:
    store = RuleStore(storage.data_root)
    current = store.load("gold")
    analytics = Analytics(storage, run_id)
    st.subheader("Versioned Gold configuration")
    source_layers = st.multiselect("Source layers", ["silver", "bronze"], default=current["source_layers"], help="Silver is required. Bronze is used only when explicitly selected.")
    grains = st.multiselect("Aggregate grains", list(GRAIN_DIMENSION) + ["run"], default=current["grains"])
    measures = st.multiselect("Measures", ["shot_count", "active_users", "active_machines", "beverage_mass_g", "mean_duration_s", "successful_shots", "deviating_shots", "aborted_shots", "failed_shots", "receipt_count", "duplicate_receipt_count"], default=current["measures"])
    filters = dashboard_filters(storage, analytics, "gold_build")
    sweet_spot = st.text_area("Sweet-spot JSON", value=json.dumps(current["sweet_spot"], indent=2), key=f"gold_sweet_v{current['version']}")
    denominators = st.text_area("KPI denominator definitions JSON", value=json.dumps(current["denominators"], indent=2), key=f"gold_denominators_v{current['version']}")
    with st.expander("Current persisted configuration and latest manifest"):
        st.json(current)
        st.json(latest_manifest(storage, run_id, "gold"))
    col1, col2 = st.columns(2)
    validate = col1.button("Validate configuration")
    save = col2.button("Save as new version")
    if validate or save:
        try:
            candidate = copy.deepcopy(current)
            candidate.update({
                "source_layers": source_layers,
                "grains": grains,
                "measures": measures,
                "filters": filters.active(),
                "sweet_spot": json.loads(sweet_spot),
                "denominators": json.loads(denominators),
            })
            errors = store.validate_gold(candidate)
            if errors:
                raise RuleError("\n".join(errors))
            if candidate["filters"].get("receipt_id") and "bronze" not in candidate["source_layers"]:
                raise RuleError("Receipt filters require explicit bronze source selection")
            if validate:
                st.success("Gold configuration is valid")
            if save:
                saved = store.save("gold", candidate)
                st.success(f"Saved Gold configuration version {saved['version']}; no layer was processed")
                st.rerun()
        except (RuleError, ValueError, json.JSONDecodeError) as exc:
            st.error(str(exc))
    st.divider()
    st.subheader("Explicit Silver → Gold processing")
    comment = st.text_input("Optional comment for this processing attempt", key=f"gold_comment_{run_id}")
    st.caption("Uses the active persisted Gold configuration and current successful Silver build. Unsaved widget changes, configuration saves, Silver processing, run selection, and page loads do not process Gold.")
    if st.button("Process Silver → Gold", type="primary", key=f"process_gold_{run_id}"):
        attempt = process_layer(storage, run_id, "gold", comment)
        if attempt["status"] == "failed":
            st.error(f"Gold processing failed; previous current successful output was retained. Errors: {attempt['errors']}")
        else:
            st.success(f"Gold {attempt['status']} · processing run {attempt['processing_run_id']} · build {attempt['output_build_id']} · {attempt['counts'].get('gold_aggregate_rows')} aggregate rows")
        st.json(attempt)


def _dashboard(storage: RunStorage, run_id: str, config: dict[str, Any]) -> None:
    manifest = latest_manifest(storage, run_id, "gold")
    if not manifest:
        st.info("Build Gold before opening the dashboard")
        return
    configuration = manifest["configuration"]
    run = storage.load_run(run_id)
    rows = gold_rows(storage, run_id, limit=config["analytics"]["max_export_rows"])
    run_row = next((row for row in rows if row["grain"] == "run"), None)
    kpis = gold_kpis(run_row, run)
    st.caption(f"Sources: {configuration['source_layers']} · configuration {configuration['configuration_id']} v{configuration['version']} · filters {json.dumps(configuration.get('filters', {}), sort_keys=True)}")
    with st.expander("KPI definitions, denominators, and build lineage"):
        st.json(configuration["denominators"])
        st.json({"build_id": manifest["build_id"], "configuration_sha256": manifest["configuration_sha256"], "input_hash": manifest["input_hash"], "input_lineage": manifest["input_lineage"]})
    columns = st.columns(4)
    columns[0].metric("Curated shots", kpis["shot_count"])
    columns[1].metric("Active users", kpis["active_users"])
    columns[2].metric("Beanz BaristaMasta Bro instances", kpis["active_machines"])
    columns[3].metric("Shots / active user", f"{kpis['shots_per_active_user']:.2f}")
    columns = st.columns(4)
    columns[0].metric("Beverage mass (g)", f"{kpis['beverage_mass_g']:.1f}")
    columns[1].metric("Mean duration (s)", f"{kpis['mean_duration_s']:.1f}" if kpis["mean_duration_s"] is not None else "n/a")
    columns[2].metric("Success / deviation / abort", f"{kpis['successful_rate']:.1%} / {kpis['deviating_rate']:.1%} / {kpis['aborted_rate']:.1%}")
    completeness = kpis["transmission_completeness"]
    columns[3].metric("Transmission completeness", f"{completeness:.1%}" if completeness is not None else "n/a")
    if "bronze" in configuration["source_layers"]:
        st.caption(f"Optional bronze contributions in the run grain: {run_row.get('receipt_count') if run_row else 0} receipts, {run_row.get('duplicate_receipt_count') if run_row else 0} repeat deliveries")
    else:
        st.caption("Bronze is not a source in this build; receipt measures are unavailable and remain null")
    time_rows = sorted((row for row in rows if row["grain"] == "time_period"), key=lambda row: row["shot_date"])
    if time_rows:
        st.plotly_chart(trend_figure(time_rows), use_container_width=True)
    grains = [grain for grain in configuration["grains"] if grain in GRAIN_DIMENSION]
    if grains:
        grain = st.selectbox("Persisted aggregate grain", grains)
        selected = [row for row in rows if row["grain"] == grain]
        dimension = GRAIN_DIMENSION[grain]
        chart_rows = [{"dimension": row.get(dimension), "shot_count": row.get("shot_count"), "active_users": row.get("active_users"), "beverage_mass_g": row.get("beverage_mass_g"), "mean_duration_s": row.get("mean_duration_s")} for row in selected]
        st.plotly_chart(comparison_figure(chart_rows, grain), use_container_width=True)
        selection = st.dataframe(selected, use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key=f"gold_aggregate_{grain}")
        chosen = selection.get("selection", {}).get("rows", [])
        if chosen:
            row = selected[chosen[0]]
            if st.button("Drill aggregate to contributing shot"):
                filters = contributing_filters(row, configuration)
                shots = Analytics(storage, run_id).filtered_shots(filters, 1)
                if shots:
                    _drill(shots[0]["shot_event_id"])
                    st.rerun()
    household_rows = [row for row in rows if row["grain"] == "household"]
    if household_rows:
        st.subheader("Offline synthetic Austria map")
        map_rows = [{**row, "beanz_baristamasta_bro_instances": row["active_machines"]} for row in household_rows]
        st.plotly_chart(map_figure(map_rows), use_container_width=True)
        household = st.selectbox("Map household drill-down", [row["household_id"] for row in household_rows])
        row = next(row for row in household_rows if row["household_id"] == household)
        if st.button("Open map household's first curated shot"):
            shots = Analytics(storage, run_id).filtered_shots(contributing_filters(row, configuration), 1)
            if shots:
                _drill(shots[0]["shot_event_id"])
                st.rerun()
    with st.expander("User behavior, coffee preferences, and custom-profile adoption"):
        for behavior_grain in ("coffee", "profile", "user", "household_size"):
            behavior_rows = [row for row in rows if row["grain"] == behavior_grain]
            if behavior_rows:
                st.markdown(f"**{behavior_grain.replace('_', ' ').title()}**")
                st.dataframe(behavior_rows, use_container_width=True, hide_index=True)


def _shots(storage: RunStorage, run_id: str, config: dict[str, Any]) -> None:
    manifest = latest_manifest(storage, run_id, "gold")
    configuration = manifest["configuration"] if manifest else RuleStore(storage.data_root).load("gold")
    filters = filters_from_mapping(configuration.get("filters", {}))
    analytics = Analytics(storage, run_id)
    st.caption("Drill context preserves the Gold build filters: " + json.dumps(filters.active(), sort_keys=True))
    st.dataframe(analytics.findings(filters), use_container_width=True, hide_index=True)
    render_shot_detail(storage, analytics, filters, config, "gold_detail")


def _dial_in_and_report(storage: RunStorage, run_id: str) -> None:
    manifest = latest_manifest(storage, run_id, "gold")
    configuration = manifest["configuration"] if manifest else RuleStore(storage.data_root).load("gold")
    filters = filters_from_mapping(configuration.get("filters", {}))
    analytics = Analytics(storage, run_id)
    sequences = storage.read_dataset(run_id, "dial_in_summary", 5000)
    if filters.active():
        shot_ids = {row["shot_event_id"] for row in analytics.filtered_shots(filters)}
        sequences = [row for row in sequences if shot_ids.intersection(json.loads(row["shot_ids_json"]))]
    reached = [row["attempts_to_sweet_spot"] for row in sequences if row["sweet_spot_reached"] and row["attempts_to_sweet_spot"] is not None]
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Sequences", len(sequences))
    col2.metric("Mean attempts when reached", f"{statistics.fmean(reached):.2f}" if reached else "n/a")
    col3.metric("Median attempts when reached", f"{statistics.median(reached):.2f}" if reached else "n/a")
    col4.metric("Censored / not reached", sum(1 for row in sequences if row["censored"]))
    st.caption(f"Gold sweet spot: {json.dumps(configuration['sweet_spot'], sort_keys=True)}")
    st.dataframe(sequences, use_container_width=True, hide_index=True)
    if sequences:
        sequence_id = st.selectbox("Gold sequence members", [row["sequence_id"] for row in sequences])
        sequence = next(row for row in sequences if row["sequence_id"] == sequence_id)
        identifiers = set(json.loads(sequence["shot_ids_json"]))
        shots = analytics.filtered_shots(type(filters)(user_id=sequence["user_id"]), 5000)
        st.dataframe([row for row in shots if row["shot_event_id"] in identifiers], use_container_width=True, hide_index=True)
    st.subheader("Static HTML report from current Gold filters")
    if st.button("Generate Gold HTML report"):
        st.session_state["gold_report"] = generate_html_report(analytics, filters)
    if st.session_state.get("gold_report"):
        st.download_button("Download Gold HTML report", data=st.session_state["gold_report"], file_name=f"beanz_gold_{run_id}.html", mime="text/html")
