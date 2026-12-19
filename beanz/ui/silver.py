from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st

from beanz.analytics import Analytics, DashboardFilters
from beanz.processing import layer_state, process_layer
from beanz.rules import RuleError, RuleStore
from beanz.silver import preview_silver
from beanz.storage import RunStorage
from beanz.ui.shared import dashboard_filters, render_processing_status, render_shot_detail

SECTIONS = ["Bronze & quality", "Rules & build", "Curated shots", "Findings & sequences"]


def render_silver(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Silver")
    st.caption("Inspect append-only bronze, apply persisted curation/analysis rules, and build reproducible silver datasets")
    storage = RunStorage(data_root)
    runs = [run for run in storage.list_runs() if run.get("counts", {}).get("generated_shots", 0) > 0]
    if not runs:
        st.info("No persisted bronze run is available. Generate a run in Data Generator first.")
        return
    run_id = st.selectbox("Source run", [run["run_id"] for run in runs], format_func=lambda identifier: next(f"{run['name']} — {run['status']}" for run in runs if run["run_id"] == identifier), key="silver_run")
    run = storage.load_run(run_id)
    state = layer_state(storage, run_id, "silver")
    manifest = state["current_manifest"]
    if manifest:
        st.caption(f"Current successful Silver build {manifest['build_id']} · {manifest['status']} · rules v{manifest['configuration']['version']} · config hash {manifest['configuration_sha256'][:12]}")
    else:
        st.warning("Silver is unbuilt for this run. Generation and page loads never build it.")
    render_processing_status(storage, run_id, "silver")
    counts = run.get("counts", {})
    columns = st.columns(4)
    columns[0].metric("Generated shots", counts.get("generated_shots", 0))
    columns[1].metric("Expected transmissions", counts.get("expected_transmissions", 0))
    columns[2].metric("Received unique", counts.get("received_unique_shots", 0))
    columns[3].metric("Missing transmissions", counts.get("missing_transmissions", 0))
    columns = st.columns(4)
    columns[0].metric("Duplicate deliveries", counts.get("duplicates", 0))
    columns[1].metric("Quarantined records", counts.get("quarantined_records") if counts.get("quarantined_records") is not None else "Unbuilt")
    columns[2].metric("Curated users / households", f"{counts.get('curated_users')} / {counts.get('curated_households')}" if counts.get("curated_users") is not None else "Unbuilt")
    columns[3].metric("Curated shots", counts.get("curated_shots") if counts.get("curated_shots") is not None else "Unbuilt")
    st.caption("Completeness = curated unique shots / expected transmissions. Missing shots are never recreated; duplicates remain in bronze. Curated metrics refer only to the current successful Silver build, not the latest failed attempt.")
    section = st.radio("Silver workflow", SECTIONS, horizontal=True, key="silver_section")
    if section == "Bronze & quality":
        _bronze(storage, run_id)
    elif section == "Rules & build":
        _rules(storage, run_id)
    elif section == "Curated shots":
        analytics = Analytics(storage, run_id)
        filters = dashboard_filters(storage, analytics, "silver_curated")
        st.caption("Layer: silver · Active filters: " + json.dumps(filters.active(), sort_keys=True))
        shots = analytics.filtered_shots(filters, config["limits"]["max_dashboard_rows"])
        st.dataframe(shots, use_container_width=True, hide_index=True)
        render_shot_detail(storage, analytics, filters, config, "silver_curated_detail")
    else:
        _findings(storage, run_id, config)


def _bronze(storage: RunStorage, run_id: str) -> None:
    st.subheader("Append-only bronze receipts")
    col1, col2, col3 = st.columns(3)
    receipt_id = col1.text_input("Receipt ID filter")
    shot_id = col2.text_input("Shot/event ID filter")
    batch_id = col3.text_input("Batch ID filter")
    rows: list[dict[str, Any]] = []
    for batch in storage.iter_dataset(run_id, "receipts"):
        for receipt in sorted(batch, key=lambda row: row["arrival_sequence"]):
            if receipt_id and receipt["receipt_id"] != receipt_id:
                continue
            if shot_id and receipt.get("shot_event_id") != shot_id:
                continue
            if batch_id and receipt.get("batch_id") != batch_id:
                continue
            try:
                json.loads(receipt["payload_json"])
                payload_status = "valid JSON"
            except json.JSONDecodeError:
                payload_status = "malformed JSON"
            rows.append({
                "receipt_id": receipt["receipt_id"],
                "shot_event_id": receipt.get("shot_event_id"),
                "batch_id": receipt["batch_id"],
                "arrival_sequence": receipt["arrival_sequence"],
                "retry_number": receipt["retry_number"],
                "received_at_utc": receipt["received_at_utc"],
                "payload_status": payload_status,
                "payload_bytes": len(receipt["payload_json"]),
            })
            if len(rows) >= 500:
                break
        if len(rows) >= 500:
            break
    st.dataframe(rows, use_container_width=True, hide_index=True)
    st.caption(f"Showing up to 500 matching receipts in arrival order; layer: bronze; filters: {json.dumps({'receipt_id': receipt_id, 'shot_id': shot_id, 'batch_id': batch_id})}")
    quarantine = storage.read_dataset(run_id, "quarantine", 500)
    st.subheader("Quarantine")
    if quarantine:
        st.dataframe(quarantine, use_container_width=True, hide_index=True)
    elif layer_state(storage, run_id, "silver")["current_status"] == "unbuilt":
        st.info("Silver is unbuilt; quarantine results are unavailable")
    else:
        st.info("The current successful Silver build has no quarantined receipts")


def _rules(storage: RunStorage, run_id: str) -> None:
    store = RuleStore(storage.data_root)
    current = store.load("silver")
    st.subheader("Versioned Silver rules")
    st.dataframe([{
        "rule_id": rule["rule_id"],
        "type": rule["type"],
        "version": rule["version"],
        "enabled": rule["enabled"],
        "precedence": rule["precedence"],
        "inputs": ", ".join(rule["inputs"]),
        "outputs": ", ".join(rule["outputs"]),
        "null_policy": rule["null_policy"],
    } for rule in current["rules"]], use_container_width=True, hide_index=True)
    document_text = st.text_area("Silver rule JSON", value=json.dumps(current, indent=2), height=520, key=f"silver_rules_v{current['version']}")
    limit = st.number_input("Bounded preview receipt count", min_value=1, max_value=500, value=25, step=1)
    col1, col2, col3 = st.columns(3)
    validate = col1.button("Validate editor")
    preview = col2.button("Preview bounded sample")
    save = col3.button("Save as new rule version")
    if validate or preview or save:
        try:
            document = json.loads(document_text)
            errors = store.validate_silver(document)
            if errors:
                raise RuleError("\n".join(errors))
            if validate:
                st.success("Silver rules are valid")
            if preview:
                result = preview_silver(storage, run_id, document, int(limit))
                st.json(result["counts"])
                st.dataframe(result["samples"], use_container_width=True, hide_index=True)
                st.caption("Preview is read-only and bounded; it does not write silver or quarantine data")
            if save:
                saved = store.save("silver", document)
                st.success(f"Saved Silver rules version {saved['version']}; no layer was processed")
                st.rerun()
        except (RuleError, ValueError, json.JSONDecodeError) as exc:
            st.error(str(exc))
    st.divider()
    st.subheader("Explicit Bronze → Silver processing")
    comment = st.text_input("Optional comment for this processing attempt", key=f"silver_comment_{run_id}")
    st.caption("Uses the active persisted Silver rules, not unsaved editor changes. Saving rules, selecting a run, and loading this page do not process data.")
    if st.button("Process Bronze → Silver", type="primary", key=f"process_silver_{run_id}"):
        attempt = process_layer(storage, run_id, "silver", comment)
        if attempt["status"] == "failed":
            st.error(f"Silver processing failed; previous current successful output was retained. Errors: {attempt['errors']}")
        else:
            st.success(f"Silver {attempt['status']} · processing run {attempt['processing_run_id']} · build {attempt['output_build_id']}")
            st.warning("Gold is now stale and changes only after its own explicit Process Silver → Gold action.")
        st.json(attempt)


def _findings(storage: RunStorage, run_id: str, config: dict[str, Any]) -> None:
    analytics = Analytics(storage, run_id)
    filters = dashboard_filters(storage, analytics, "silver_findings")
    findings = analytics.findings(filters)
    st.subheader("Silver heuristic findings")
    st.caption("Findings are inferences with detector/rule/source lineage; ground-truth fault fields are not inputs")
    st.dataframe(findings, use_container_width=True, hide_index=True)
    sequences = analytics.dial_in_sequences(filters, config["limits"]["max_dashboard_rows"])
    st.subheader("Rule-governed dial-in sequences")
    st.dataframe(sequences, use_container_width=True, hide_index=True)
    if sequences:
        sequence_id = st.selectbox("Sequence members", [row["sequence_id"] for row in sequences])
        sequence = next(row for row in sequences if row["sequence_id"] == sequence_id)
        identifiers = set(json.loads(sequence["shot_ids_json"]))
        shots = analytics.filtered_shots(DashboardFilters(user_id=sequence["user_id"]), config["limits"]["max_dashboard_rows"])
        st.dataframe([row for row in shots if row["shot_event_id"] in identifiers], use_container_width=True, hide_index=True)
        st.info("Sweet-spot attempts and censoring are calculated in Gold using its own versioned configuration")
