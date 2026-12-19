from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st

from beanz.dataflow import build_lineage
from beanz.storage import RunStorage


def _dot(value: Any) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _graph(lineage: dict[str, Any], maximum_nodes: int = 250) -> str:
    nodes = lineage["nodes"][:maximum_nodes]
    identifiers = {node["id"] for node in nodes}
    lines = ["digraph BeanzDataFlow {", "rankdir=LR;", 'node [shape=box, style="rounded,filled", fillcolor="#eef4ff", fontname="Helvetica"];', 'edge [fontname="Helvetica", fontsize=9];']
    for node in nodes:
        color = "#ffd6d6" if node["status"] == "failed" else "#eeeeee" if node["status"] in {"missing", "unbuilt"} else "#eef4ff"
        lines.append(f"{_dot(node['id'])} [label={_dot(node['label'])}, fillcolor={_dot(color)}];")
    for edge in lineage["edges"]:
        if edge["source"] not in identifiers or edge["target"] not in identifiers:
            continue
        lines.append(f"{_dot(edge['source'])} -> {_dot(edge['target'])} [label={_dot(edge['type'] + chr(10) + edge['status'])}];")
    lines.append("}")
    return "\n".join(lines)


def render_data_flow(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Data Flow")
    st.caption("Read-only persisted lineage from machine instances and shots through Bronze, explicit Silver attempts, and explicit Gold attempts")
    st.info("This view never processes or rebuilds a layer and never invents missing links. Missing transmissions, unbuilt layers, failed attempts, and absent provenance remain explicit states.")
    storage = RunStorage(data_root)
    runs = storage.list_runs()
    if not runs:
        st.info("No persisted runs are available. Data Flow does not create one.")
        return
    run_ids = st.multiselect("Generation runs", [run["run_id"] for run in runs], default=[runs[0]["run_id"]], format_func=lambda identifier: next(f"{run['name']} ({identifier})" for run in runs if run["run_id"] == identifier))
    if not run_ids:
        st.info("Select at least one persisted generation run")
        return
    col1, col2, col3 = st.columns(3)
    machine_id = col1.text_input("Machine instance ID filter (optional)")
    shot_id = col2.text_input("Shot/event ID filter (optional)")
    node_limit = col3.number_input("Maximum graph nodes", min_value=100, max_value=20000, value=5000, step=100)
    lineage = build_lineage(storage, run_ids, machine_id or None, shot_id or None, int(node_limit))
    if lineage["truncated"]:
        st.warning(f"The graph reached its {node_limit} node limit. Narrow the run/machine/shot filters; omitted nodes are not represented as missing lineage.")
    columns = st.columns(4)
    columns[0].metric("Persisted nodes", len(lineage["nodes"]))
    columns[1].metric("Persisted edges", len(lineage["edges"]))
    columns[2].metric("Processing attempts", len(lineage["attempts"]))
    columns[3].metric("Read-only", "Yes")
    st.subheader("Lineage graph")
    st.caption("Graph rendering is bounded to 250 nodes; tables and drill-down retain the full filtered bound. Edges exist only when both persisted endpoints are present.")
    st.graphviz_chart(_graph(lineage))
    st.subheader("Processing provenance")
    attempts = lineage["attempts"]
    if attempts:
        st.dataframe([{
            "run_id": attempt["run_id"],
            "layer": attempt["layer"],
            "processing_run_id": attempt["processing_run_id"],
            "status": attempt["status"],
            "user_comment": attempt.get("user_comment") or "No comment",
            "started_at_utc": attempt["started_at_utc"],
            "ended_at_utc": attempt["ended_at_utc"],
            "output_build_id": attempt.get("output_build_id"),
            "rule_set_id": attempt.get("rule_set_id"),
            "rule_set_version": attempt.get("rule_set_version"),
            "configuration_id": attempt.get("configuration_id"),
            "configuration_version": attempt.get("configuration_version"),
            "errors": "; ".join(attempt.get("errors", [])),
        } for attempt in attempts], use_container_width=True, hide_index=True)
        attempt_id = st.selectbox("Inspect processing attempt", [attempt["processing_run_id"] for attempt in attempts], format_func=lambda identifier: next(f"{attempt['layer']} · {attempt['status']} · {identifier}" for attempt in attempts if attempt["processing_run_id"] == identifier))
        st.json(next(attempt for attempt in attempts if attempt["processing_run_id"] == attempt_id))
    else:
        st.info("No Silver or Gold processing attempt manifests are persisted for this scope")
    st.subheader("Nodes")
    st.dataframe([{key: node.get(key) for key in ("id", "type", "layer", "run_id", "status", "machine_id", "shot_id", "receipt_id", "processing_run_id", "build_id", "user_comment", "started_at_utc", "ended_at_utc")} for node in lineage["nodes"]], use_container_width=True, hide_index=True)
    if lineage["nodes"]:
        node_id = st.selectbox("Inspect node", [node["id"] for node in lineage["nodes"]])
        st.json(next(node for node in lineage["nodes"] if node["id"] == node_id))
    st.subheader("Edges")
    st.dataframe([{key: edge.get(key) for key in ("id", "source", "target", "type", "status", "run_id", "shot_id", "receipt_id", "processing_run_id", "build_id")} for edge in lineage["edges"]], use_container_width=True, hide_index=True)
    if lineage["edges"]:
        edge_id = st.selectbox("Inspect edge", [edge["id"] for edge in lineage["edges"]])
        st.json(next(edge for edge in lineage["edges"] if edge["id"] == edge_id))
