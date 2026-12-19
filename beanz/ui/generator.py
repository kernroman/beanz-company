from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from typing import Any

import streamlit as st

from beanz.catalog import Catalog
from beanz.config import ConfigError, deep_merge, validate_simulation
from beanz.generation import GenerationService
from beanz.storage import RunStorage


def render_generator(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Data Generator")
    st.info("Every household receives exactly one Beanz BaristaMasta Bro (`beanz_baristamasta_bro`). No other model or variant exists.")
    catalog = Catalog(data_root, config)
    coffees = catalog.list_coffees()
    profiles = catalog.list_profiles()
    st.caption(f"Catalog choices loaded from disk: {len(coffees.records)} coffees and {len(profiles.records)} profiles")
    for error in coffees.errors + profiles.errors:
        st.error(error)
    run_config = copy.deepcopy(config)
    simulation = run_config["simulation"]
    with st.form("generation_configuration"):
        run_name = st.text_input("Run name", value="Beanz synthetic month")
        col1, col2, col3 = st.columns(3)
        with col1:
            households = st.number_input("Households / Beanz BaristaMasta Bro instances", min_value=config["limits"]["min_households"], max_value=config["limits"]["max_households"], value=simulation["households"], step=1)
            min_people = st.number_input("Minimum people per household", min_value=config["limits"]["min_people"], max_value=config["limits"]["max_people"], value=simulation["min_people"], step=1)
            max_people = st.number_input("Maximum people per household", min_value=config["limits"]["min_people"], max_value=config["limits"]["max_people"], value=simulation["max_people"], step=1)
        with col2:
            start_date = st.date_input("Simulated start date", value=date.fromisoformat(simulation["start_date"]))
            duration = st.number_input("Duration (days)", min_value=config["limits"]["min_duration_days"], max_value=config["limits"]["max_duration_days"], value=simulation["duration_days"], step=1)
            seed = st.number_input("Random seed", min_value=0, value=simulation["seed"], step=1)
        with col3:
            activity = st.number_input("Mean shots per user per day", min_value=0.0, value=simulation["shots_per_user_day_mean"], step=0.05)
            sampling = st.number_input("Telemetry sampling rate (Hz)", min_value=config["limits"]["min_sampling_rate_hz"], max_value=config["limits"]["max_sampling_rate_hz"], value=simulation["telemetry_sampling_rate_hz"], step=1.0)
            timestep = st.number_input("Physics timestep (s)", min_value=0.001, max_value=config["limits"]["max_physics_timestep_s"], value=simulation["physics_timestep_s"], step=0.001, format="%.3f")
        vienna_weight = st.slider("Vienna geographic concentration", 0.0, 1.0, simulation["vienna_weight"], 0.05)
        advanced_value = {
            key: simulation[key]
            for key in (
                "profile_weights", "coffee_weights", "fault_probabilities", "transmission", "dose_g",
                "target_beverage_g", "basket_volume_ml", "water_availability_ml", "grind_size_um",
                "tamp_pressure_n", "tamp_quality", "puck_bed_porosity", "coffee_age_days", "batch_size",
                "forced_fault_shot_index", "forced_fault", "daypart_weights", "weekend_multiplier",
            )
        }
        advanced = st.text_area("Advanced simulation settings (editable JSON)", value=json.dumps(advanced_value, indent=2), height=360, help="Edit profile/coffee weights, independent fault probabilities, transmission behavior, preparation inputs, and deterministic forced faults here.")
        validate_submitted = st.form_submit_button("Validate configuration")
        generate_submitted = st.form_submit_button("Validate and generate", type="primary")
    if validate_submitted or generate_submitted:
        try:
            advanced_settings = json.loads(advanced)
            if not isinstance(advanced_settings, dict):
                raise ConfigError("Advanced settings: expected a JSON object")
            simulation.update({
                "households": int(households),
                "min_people": int(min_people),
                "max_people": int(max_people),
                "start_date": start_date.isoformat(),
                "duration_days": int(duration),
                "seed": int(seed),
                "shots_per_user_day_mean": float(activity),
                "telemetry_sampling_rate_hz": float(sampling),
                "physics_timestep_s": float(timestep),
                "vienna_weight": float(vienna_weight),
            })
            run_config["simulation"] = deep_merge(simulation, advanced_settings)
            errors = validate_simulation(run_config, [row["coffee_id"] for row in coffees.records], [row["profile_id"] for row in profiles.records])
            if errors:
                raise ConfigError("\n".join(errors))
            st.session_state["validated_generator_config"] = run_config
            st.success("Configuration is valid and ready to generate.")
            if generate_submitted:
                service = GenerationService(str(data_root), run_config)
                progress = st.progress(0.0)
                status = st.empty()
                def update(stage: str, completed: int, total: int | None, message: str) -> None:
                    fraction = min(1.0, completed / total) if total else 0.5
                    progress.progress(fraction, text=f"{stage}: {message}")
                    status.caption(message)
                run = service.generate(run_name, run_config, update)
                st.session_state["last_run_id"] = run["run_id"]
                st.success(f"Bronze {run['status']}: {run['counts']['generated_shots']} generated shots, {run['counts']['received_unique_shots']} received unique shots, {run['counts']['missing_transmissions']} missing transmissions. Silver and Gold remain unbuilt until their explicit processing actions.")
                st.rerun()
        except (ConfigError, ValueError, json.JSONDecodeError) as exc:
            st.error(str(exc))
    _run_management(data_root)


def _run_management(data_root: Path) -> None:
    storage = RunStorage(data_root)
    runs = storage.list_runs()
    st.subheader("Persistent simulation runs")
    if not runs:
        st.info("No runs are stored yet. Completed runs remain available after restart.")
        return
    st.dataframe([{
        "run_id": run["run_id"],
        "name": run["name"],
        "status": run["status"],
        "generated": run.get("counts", {}).get("generated_shots"),
        "curated": run.get("counts", {}).get("curated_shots") if run.get("counts", {}).get("curated_shots") is not None else "Unbuilt",
        "duplicates": run.get("counts", {}).get("duplicates"),
        "missing": run.get("counts", {}).get("missing_transmissions"),
        "created_utc": run.get("created_at_utc"),
    } for run in runs], use_container_width=True, hide_index=True)
    selected_id = st.selectbox("Run to inspect or manage", [run["run_id"] for run in runs], format_func=lambda identifier: next(f"{run['name']} — {run['status']}" for run in runs if run["run_id"] == identifier))
    selected = storage.load_run(selected_id)
    st.json({"status": selected["status"], "counts": selected.get("counts"), "completed_stages": selected.get("completed_stages"), "errors": selected.get("errors")})
    st.info("This run writes Bronze only. Use the explicit Process Bronze → Silver and Process Silver → Gold buttons in their own views; no downstream layer changes here.")
    st.warning("Deletion is permanent and cascades to metadata, receipts, shots, telemetry, diagnostics, findings, and every other run child file.")
    confirmed = st.checkbox(f"Confirm permanent deletion of {selected['name']} ({selected_id})")
    if st.button("Delete selected run", disabled=not confirmed, type="secondary"):
        storage.delete_run(selected_id)
        st.success("Run and all child data deleted")
        st.rerun()
