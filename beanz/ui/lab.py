from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from beanz.catalog import Catalog
from beanz.lab import (
    FAULT_MODE_CONFIGURED,
    FAULT_MODE_NONE,
    FAULT_MODE_SELECTED,
    LAB_FAULT_MODES,
    LabError,
    LabService,
    lab_aggregate_csv,
    lab_fault_options,
    lab_time_series_csv,
)
from beanz.visualization import shot_figure

FAULT_MODE_LABELS = {
    FAULT_MODE_CONFIGURED: "Configured probabilities",
    FAULT_MODE_NONE: "No potential errors",
    FAULT_MODE_SELECTED: "Selected potential errors",
}


def _fault_label(fault: str) -> str:
    return fault.replace("_", " ").capitalize()


def render_lab(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Lab")
    st.caption("One explicit Beanz BaristaMasta Bro shot with active Silver then Gold rules evaluated only in memory")
    st.info("Lab shots are ephemeral by default. Simulation and CSV downloads create no run or layer records and never process persisted Bronze, Silver, or Gold data.")
    catalog = Catalog(data_root, config)
    coffees = catalog.list_coffees()
    profiles = catalog.list_profiles()
    for error in coffees.errors + profiles.errors:
        st.error(error)
    col1, col2, col3 = st.columns(3)
    with col1:
        coffee_id = st.selectbox(
            "Database coffee (exactly one)",
            [None, *[row["coffee_id"] for row in coffees.records]],
            format_func=lambda value: "Select a coffee" if value is None else next(row["coffee_name"] for row in coffees.records if row["coffee_id"] == value),
            disabled=bool(coffees.errors) or not coffees.records,
        )
    with col2:
        profile_id = st.selectbox(
            "Database profile (exactly one)",
            [None, *[row["profile_id"] for row in profiles.records]],
            format_func=lambda value: "Select a profile" if value is None else next(f"{row['name']} v{row['version']}" for row in profiles.records if row["profile_id"] == value),
            disabled=bool(profiles.errors) or not profiles.records,
        )
    with col3:
        seed = st.number_input("Effective random seed", min_value=0, value=config["simulation"]["seed"], step=1)
    with st.expander("Potential error controls", expanded=True):
        fault_mode = st.radio(
            "Potential error mode",
            LAB_FAULT_MODES,
            format_func=lambda value: FAULT_MODE_LABELS[value],
            horizontal=True,
            key="lab_fault_mode",
        )
        selected_faults = st.multiselect(
            "Selected potential errors",
            lab_fault_options(config),
            default=[],
            format_func=_fault_label,
            disabled=fault_mode != FAULT_MODE_SELECTED,
            key="lab_selected_faults",
        )
        if fault_mode == FAULT_MODE_CONFIGURED:
            st.caption("Uses the editable configured probability for each shot/measurement error and any configured forced fault. Random outcomes remain diagnostic ground truth.")
        elif fault_mode == FAULT_MODE_NONE:
            st.caption("Injects no potential errors, overriding configured probabilities and forced-fault settings for this Lab shot.")
        else:
            st.caption("Injects exactly the selected errors, overriding configured probabilities and forced-fault settings for this Lab shot.")
        if fault_mode == FAULT_MODE_SELECTED and not selected_faults:
            st.warning("Select at least one potential error, or choose another mode")
        st.caption("Transmission failure remains a Data Generator control because Lab has no transmission step. Control changes apply only when Simulate Shot is activated.")
    simulate_disabled = coffee_id is None or profile_id is None or bool(coffees.errors or profiles.errors) or (fault_mode == FAULT_MODE_SELECTED and not selected_faults)
    if st.button("Simulate Shot", type="primary", disabled=simulate_disabled):
        try:
            result = LabService(data_root, config).simulate(
                coffee_id,
                profile_id,
                int(seed),
                fault_mode=fault_mode,
                selected_faults=selected_faults,
            )
            st.session_state["lab_result"] = result
            st.session_state.pop("lab_saved_run_id", None)
        except (LabError, ValueError) as exc:
            st.error(str(exc))
    result = st.session_state.get("lab_result")
    if not result:
        st.info("Select one coffee and one profile, then activate Simulate Shot. Changing selections does not start simulation.")
        return
    _render_result(data_root, result)


def _render_result(data_root: Path, result: dict[str, Any]) -> None:
    silver = result["silver"]
    gold = result["gold"]
    shot = silver["shot"] or result["payload"]["shot"]
    telemetry = silver["telemetry"] or result["payload"]["telemetry"]
    st.subheader(f"Lab shot {result['shot_id']}")
    st.caption(f"Coffee {result['coffee']['coffee_name']} ({result['coffee']['coffee_id']}) · profile {result['profile']['name']} v{result['profile']['version']} · model Beanz BaristaMasta Bro")
    columns = st.columns(4)
    columns[0].metric("Outcome", shot["outcome"])
    columns[1].metric("Duration (s)", f"{shot['duration_s']:.3f}")
    columns[2].metric("Final beverage (g)", f"{shot['final_beverage_g']:.3f}" if shot.get("final_beverage_g") is not None else "Unavailable")
    columns[3].metric("Physical pressure maximum (bar)", "10.0")
    st.json({
        "layer": "lab",
        "lab_run_id": result["lab_run_id"],
        "lab_receipt_id": result["lab_receipt_id"],
        "shot_id": result["shot_id"],
        "effective_seed": result["effective_seed"],
        "input_seed": result["input_seed"],
        "noise_seed": result["noise_seed"],
        "potential_error_control": result.get("fault_control") or {"mode": FAULT_MODE_CONFIGURED, "selected_faults": []},
        "household_id": shot["household_id"],
        "user_id": shot["user_id"],
        "machine_id": shot["machine_id"],
        "machine_model_id": shot["machine_model_id"],
        "shot_timestamp_utc": shot["shot_timestamp_utc"],
        "shot_inputs": result["shot_inputs"],
        "shot_outcome_and_summary": shot,
        "synthetic_context": result["context"],
    })
    with st.expander("Effective simulation configuration and physical invariants"):
        st.json(result["configuration"])
        st.json(result["effective_physics"])
    if telemetry:
        st.plotly_chart(shot_figure(telemetry), use_container_width=True)
    else:
        st.warning("No telemetry is available; missing samples are not interpolated")
    st.subheader("Complete telemetry and in-memory Silver result")
    st.dataframe(telemetry, use_container_width=True, hide_index=True)
    st.json({
        "status": silver["status"],
        "rule_set_id": silver["rule_set_id"],
        "rule_set_version": silver["rule_set_version"],
        "rule_set_hash": silver["rule_set_hash"],
        "metrics": silver.get("metrics"),
        "errors": silver["errors"],
        "quality_flags": shot.get("quality_flags"),
        "evaluation_scope": "this Lab shot only; no persisted layer reads or writes",
    })
    st.dataframe(silver["findings"], use_container_width=True, hide_index=True)
    st.subheader("In-memory Gold result")
    st.json({
        "status": gold["status"],
        "configuration_id": gold["configuration_id"],
        "configuration_version": gold["configuration_version"],
        "configuration_hash": gold["configuration_hash"],
        "source_layers": gold["source_layers"],
        "evaluation_scope": "the one-shot in-memory Silver result only",
    })
    if gold["rows"]:
        st.dataframe(gold["rows"], use_container_width=True, hide_index=True)
    else:
        st.warning("No Gold scalar row is available for this shot under the active filters and Silver result; unavailable is not zero")
    st.dataframe(gold["unavailable_outputs"], use_container_width=True, hide_index=True)
    st.dataframe(silver["unavailable_outputs"], use_container_width=True, hide_index=True)
    with st.expander("Simulation diagnostics — ground truth, not Silver/Gold business evidence"):
        st.json(result["ground_truth"])
    st.subheader("Ephemeral Lab CSV")
    mode = st.radio("CSV mode", ["aggregate", "time_series"], format_func=lambda value: "Aggregate statistics (one shot-grain row)" if value == "aggregate" else "Individual sensor measurements (one row per sample)", horizontal=True, key="lab_csv_mode")
    content = lab_aggregate_csv(result) if mode == "aggregate" else lab_time_series_csv(result)
    st.download_button(
        "Download Lab CSV",
        data=content,
        file_name=f"beanz_lab_{mode}_{result['shot_id']}.csv",
        mime="text/csv",
        help="UTF-8 RFC 4180 CSV with layer=lab, Lab run/shot keys, six-decimal measurements, and explicit unavailable outputs; no source data is mutated",
    )
    st.divider()
    st.subheader("Optional explicit Bronze persistence")
    if result.get("saved_run_id"):
        st.success(f"Saved as Bronze run {result['saved_run_id']}. Silver and Gold remain unbuilt and were not processed.")
        return
    run_name = st.text_input("One-shot Bronze run name", value=f"Lab one-shot {result['shot_id'][:8]}", key=f"lab_save_name_{result['lab_run_id']}")
    st.caption("This separate action stores the exact Lab payload as one completed Bronze run with one receipt. It never invokes Silver or Gold processing.")
    if st.button("Save to Bronze as one-shot run", key=f"lab_save_{result['lab_run_id']}"):
        try:
            saved = LabService(data_root, result["configuration"]).save_to_bronze(result, run_name)
            st.session_state["lab_result"] = result
            st.session_state["lab_saved_run_id"] = saved["run_id"]
            st.success(f"Saved Bronze run {saved['run_id']}; Silver and Gold were not processed")
        except (LabError, ValueError) as exc:
            st.error(str(exc))
