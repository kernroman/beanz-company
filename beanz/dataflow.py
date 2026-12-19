from __future__ import annotations

import json
from typing import Any, Iterable

from beanz.processing import layer_state, list_attempts
from beanz.storage import RunStorage


class LineageBuilder:
    def __init__(self, limit: int):
        self.limit = limit
        self.nodes: list[dict[str, Any]] = []
        self.edges: list[dict[str, Any]] = []
        self.node_ids: set[str] = set()
        self.edge_ids: set[str] = set()
        self.truncated = False

    def node(self, identifier: str, **values: Any) -> bool:
        if identifier in self.node_ids:
            return True
        if len(self.nodes) >= self.limit:
            self.truncated = True
            return False
        self.nodes.append({"id": identifier, **values})
        self.node_ids.add(identifier)
        return True

    def edge(self, identifier: str, source: str, target: str, **values: Any) -> None:
        if identifier in self.edge_ids or source not in self.node_ids or target not in self.node_ids:
            return
        self.edges.append({"id": identifier, "source": source, "target": target, **values})
        self.edge_ids.add(identifier)


def _selected(shot_id: str, machine_id: str | None, selected_machine: str | None, selected_shot: str | None) -> bool:
    return (selected_machine is None or machine_id == selected_machine) and (selected_shot is None or shot_id == selected_shot)


def _shot_node(builder: LineageBuilder, run_id: str, row: dict[str, Any], status: str, registry_status: str) -> str:
    shot_id = row["shot_event_id"]
    machine_id = row.get("machine_id")
    identifier = f"shot:{run_id}:{shot_id}"
    builder.node(
        identifier,
        type="shot",
        layer="bronze",
        run_id=run_id,
        status=status,
        label=f"Shot {shot_id[:8]}\n{status}",
        machine_id=machine_id,
        shot_id=shot_id,
        details={
            "shot_id": shot_id,
            "machine_id": machine_id,
            "user_id": row.get("user_id"),
            "household_id": row.get("household_id"),
            "profile_id": row.get("profile_id"),
            "profile_version": row.get("profile_version"),
            "coffee_id": row.get("coffee_id"),
            "shot_timestamp_utc": row.get("shot_timestamp_utc"),
            "transmission_status": status,
            "generated_shot_registry_status": registry_status,
            "payload_sha256": row.get("payload_sha256"),
        },
    )
    if machine_id:
        machine_node = f"machine:{run_id}:{machine_id}"
        builder.node(
            machine_node,
            type="machine",
            layer="bronze",
            run_id=run_id,
            status="persisted",
            label=f"Beanz BaristaMasta Bro\n{machine_id}",
            machine_id=machine_id,
            details={"machine_id": machine_id, "machine_model_id": row.get("machine_model_id"), "machine_model_name": row.get("machine_model_name")},
        )
        builder.edge(
            f"edge:{run_id}:{machine_id}:{shot_id}:generated",
            machine_node,
            identifier,
            type="generated_shot",
            status=status,
            run_id=run_id,
            machine_id=machine_id,
            shot_id=shot_id,
            details={"link_basis": "persisted generated-shot registry or receipt payload"},
        )
    return identifier


def _attempt_node(builder: LineageBuilder, attempt: dict[str, Any]) -> str:
    run_id = attempt["run_id"]
    layer = attempt["layer"]
    processing_run_id = attempt["processing_run_id"]
    identifier = f"{layer}_attempt:{run_id}:{processing_run_id}"
    builder.node(
        identifier,
        type="processing_attempt",
        layer=layer,
        run_id=run_id,
        status=attempt["status"],
        label=f"{layer.title()} attempt\n{processing_run_id[:8]}\n{attempt['status']}",
        processing_run_id=processing_run_id,
        build_id=attempt.get("output_build_id"),
        user_comment=attempt.get("user_comment"),
        started_at_utc=attempt.get("started_at_utc"),
        ended_at_utc=attempt.get("ended_at_utc"),
        details=attempt,
    )
    if attempt.get("output_build_id"):
        build_node = f"{layer}_build:{run_id}:{attempt['output_build_id']}"
        builder.node(
            build_node,
            type="layer_build",
            layer=layer,
            run_id=run_id,
            status=attempt["status"],
            label=f"{layer.title()} build\n{attempt['output_build_id'][:8]}",
            processing_run_id=processing_run_id,
            build_id=attempt["output_build_id"],
            user_comment=attempt.get("user_comment"),
            started_at_utc=attempt.get("started_at_utc"),
            ended_at_utc=attempt.get("ended_at_utc"),
            details={
                "build_id": attempt["output_build_id"],
                "processing_run_id": processing_run_id,
                "output_manifest_hash": attempt.get("output_manifest_hash"),
                "output_lineage": attempt.get("output_lineage"),
                "rule_configuration_sha256": attempt.get("rule_configuration_sha256"),
            },
        )
        builder.edge(
            f"edge:{run_id}:{processing_run_id}:output",
            identifier,
            build_node,
            type="produced_output",
            status=attempt["status"],
            run_id=run_id,
            processing_run_id=processing_run_id,
            build_id=attempt["output_build_id"],
            details={"link_basis": "immutable attempt output_build_id"},
        )
    return identifier


def _layer_nodes(builder: LineageBuilder, storage: RunStorage, run: dict[str, Any]) -> None:
    run_id = run["run_id"]
    run_node = f"run:{run_id}"
    builder.node(
        run_node,
        type="generation_run",
        layer="bronze",
        run_id=run_id,
        status=run.get("status", "unknown"),
        label=f"Generation run\n{run.get('name', run_id)}",
        started_at_utc=run.get("started_at_utc"),
        ended_at_utc=run.get("completed_at_utc"),
        details=run,
    )
    bronze_files = storage.dataset_files(run_id, "receipts") or storage.dataset_files(run_id, "generated_shots")
    bronze_status = "persisted" if bronze_files else "missing"
    bronze_node = f"bronze:{run_id}"
    builder.node(
        bronze_node,
        type="layer",
        layer="bronze",
        run_id=run_id,
        status=bronze_status,
        label=f"Bronze\n{bronze_status}",
        details={"run_id": run_id, "receipt_files": len(storage.dataset_files(run_id, "receipts")), "generated_shot_files": len(storage.dataset_files(run_id, "generated_shots")), "counts": run.get("counts", {})},
    )
    builder.edge(f"edge:{run_id}:bronze", run_node, bronze_node, type="contains_layer", status=bronze_status, run_id=run_id, details={"link_basis": "persisted run and Bronze datasets"})
    for layer in ("silver", "gold"):
        state = layer_state(storage, run_id, layer)
        status = state["current_status"]
        identifier = f"{layer}:{run_id}:current"
        builder.node(
            identifier,
            type="current_layer",
            layer=layer,
            run_id=run_id,
            status=status,
            label=f"Current {layer.title()}\n{status}",
            processing_run_id=state["current_processing_run_id"],
            build_id=state["current_build_id"],
            started_at_utc=state["current_attempt"].get("started_at_utc") if state["current_attempt"] else None,
            ended_at_utc=state["current_attempt"].get("ended_at_utc") if state["current_attempt"] else None,
            details={key: value for key, value in state.items() if key not in {"current_attempt", "latest_attempt", "current_manifest"}},
        )
        if state["current_build_id"]:
            build_node = f"{layer}_build:{run_id}:{state['current_build_id']}"
            builder.node(
                build_node,
                type="layer_build",
                layer=layer,
                run_id=run_id,
                status=status,
                label=f"Current {layer.title()} build\n{state['current_build_id'][:8]}",
                processing_run_id=state["current_processing_run_id"],
                build_id=state["current_build_id"],
                details={"build_id": state["current_build_id"], "processing_run_id": state["current_processing_run_id"], "current_manifest": state["current_manifest"]},
            )
            builder.edge(
                f"edge:{run_id}:{layer}:current:{state['current_build_id']}",
                build_node,
                identifier,
                type="current_successful_output",
                status=status,
                run_id=run_id,
                processing_run_id=state["current_processing_run_id"],
                build_id=state["current_build_id"],
                details={"link_basis": "run metadata current successful build pointer"},
            )


def _attempt_edges(builder: LineageBuilder, storage: RunStorage, run_id: str, attempts: list[dict[str, Any]]) -> None:
    states = {layer: layer_state(storage, run_id, layer) for layer in ("silver", "gold")}
    for attempt in attempts:
        layer = attempt["layer"]
        processing_run_id = attempt["processing_run_id"]
        attempt_node = f"{layer}_attempt:{run_id}:{processing_run_id}"
        _attempt_node(builder, attempt)
        if layer == "silver":
            builder.edge(
                f"edge:{run_id}:{processing_run_id}:bronze_source",
                f"bronze:{run_id}",
                attempt_node,
                type="bronze_source_scope",
                status=attempt["status"],
                run_id=run_id,
                processing_run_id=processing_run_id,
                details={"source_scope": attempt.get("source_scope"), "source_hash": attempt.get("source_hash"), "source_lineage": attempt.get("source_lineage")},
            )
            continue
        silver_source = attempt.get("source_layer_versions", {}).get("silver", {})
        source_build_id = silver_source.get("build_id")
        if source_build_id:
            source_build_node = f"silver_build:{run_id}:{source_build_id}"
            if source_build_node not in builder.node_ids:
                builder.node(
                    source_build_node,
                    type="layer_build",
                    layer="silver",
                    run_id=run_id,
                    status=silver_source.get("status", "persisted_source"),
                    label=f"Silver source build\n{source_build_id[:8]}",
                    processing_run_id=silver_source.get("processing_run_id"),
                    build_id=source_build_id,
                    details={"link_basis": "Gold attempt source_layer_versions", "silver_source": silver_source},
                )
            builder.edge(
                f"edge:{run_id}:{processing_run_id}:silver_source",
                source_build_node,
                attempt_node,
                type="silver_source_build",
                status=attempt["status"],
                run_id=run_id,
                processing_run_id=processing_run_id,
                build_id=source_build_id,
                details={"source_processing_run_id": silver_source.get("processing_run_id"), "source_manifest_hash": attempt.get("source_manifest_hash"), "source_hash": attempt.get("source_hash")},
            )
        if "bronze" in attempt.get("source_scope", {}).get("layers", []):
            builder.edge(
                f"edge:{run_id}:{processing_run_id}:optional_bronze_source",
                f"bronze:{run_id}",
                attempt_node,
                type="optional_bronze_source",
                status=attempt["status"],
                run_id=run_id,
                processing_run_id=processing_run_id,
                details={"source_scope": attempt.get("source_scope"), "source_hash": attempt.get("source_hash")},
            )
    for layer in ("silver", "gold"):
        state = states[layer]
        if not state["current_build_id"]:
            continue
        current_build = f"{layer}_build:{run_id}:{state['current_build_id']}"
        current_layer = f"{layer}:{run_id}:current"
        builder.edge(
            f"edge:{run_id}:{layer}:current_output",
            current_build,
            current_layer,
            type="current_successful_output",
            status=state["current_status"],
            run_id=run_id,
            processing_run_id=state["current_processing_run_id"],
            build_id=state["current_build_id"],
            details={"link_basis": "current successful pointer; latest failed attempts are excluded"},
        )


def build_lineage(
    storage: RunStorage,
    run_ids: Iterable[str],
    machine_id: str | None = None,
    shot_id: str | None = None,
    node_limit: int = 5000,
) -> dict[str, Any]:
    if node_limit < 1:
        raise ValueError("node_limit must be positive")
    builder = LineageBuilder(node_limit)
    all_attempts: list[dict[str, Any]] = []
    selected_run_ids = list(dict.fromkeys(run_ids))
    for run_id in selected_run_ids:
        run = storage.load_run(run_id)
        _layer_nodes(builder, storage, run)
        attempts = list_attempts(storage, run_id)
        all_attempts.extend(attempts)
        _attempt_edges(builder, storage, run_id, attempts)
        shot_machines: dict[str, str] = {}
        for batch in storage.iter_dataset(run_id, "generated_shots"):
            for row in batch:
                if row.get("machine_id"):
                    shot_machines[row["shot_event_id"]] = row["machine_id"]
                if _selected(row["shot_event_id"], row.get("machine_id"), machine_id, shot_id):
                    _shot_node(builder, run_id, row, row.get("transmission_status", "unknown"), "persisted")
        for batch in storage.iter_dataset(run_id, "receipts"):
            for receipt in batch:
                receipt_shot_id = receipt.get("shot_event_id")
                if not receipt_shot_id:
                    continue
                payload: dict[str, Any] = {}
                try:
                    decoded = json.loads(receipt["payload_json"])
                    if isinstance(decoded, dict):
                        payload = decoded
                except (json.JSONDecodeError, TypeError):
                    pass
                payload_shot = payload.get("shot", {}) if isinstance(payload.get("shot"), dict) else {}
                entities = payload.get("entities", {}) if isinstance(payload.get("entities"), dict) else {}
                machine_entity = entities.get("machine", {}) if isinstance(entities.get("machine"), dict) else {}
                payload_machine = payload_shot.get("machine_id") or machine_entity.get("machine_id")
                row_machine = shot_machines.get(receipt_shot_id) or payload_machine
                if not _selected(receipt_shot_id, row_machine, machine_id, shot_id):
                    continue
                shot_node = _shot_node(builder, run_id, {
                    "shot_event_id": receipt_shot_id,
                    "machine_id": row_machine,
                    "machine_model_id": payload_shot.get("machine_model_id"),
                    "user_id": payload_shot.get("user_id"),
                    "household_id": payload_shot.get("household_id"),
                    "profile_id": payload_shot.get("profile_id"),
                    "profile_version": payload_shot.get("profile_version"),
                    "coffee_id": payload_shot.get("coffee_id"),
                    "shot_timestamp_utc": payload_shot.get("shot_timestamp_utc"),
                }, "received", "persisted" if receipt_shot_id in shot_machines else "absent")
                receipt_node = f"receipt:{run_id}:{receipt['receipt_id']}"
                builder.node(
                    receipt_node,
                    type="receipt",
                    layer="bronze",
                    run_id=run_id,
                    status="received",
                    label=f"Receipt\n{receipt['receipt_id'][:8]}",
                    receipt_id=receipt["receipt_id"],
                    shot_id=receipt_shot_id,
                    machine_id=row_machine,
                    started_at_utc=receipt.get("received_at_utc"),
                    details=receipt,
                )
                builder.edge(
                    f"edge:{run_id}:{receipt['receipt_id']}:transmission",
                    shot_node,
                    receipt_node,
                    type="bronze_receipt",
                    status="received",
                    run_id=run_id,
                    shot_id=receipt_shot_id,
                    receipt_id=receipt["receipt_id"],
                    details={"received_at_utc": receipt.get("received_at_utc"), "arrival_sequence": receipt.get("arrival_sequence")},
                )
                builder.edge(
                    f"edge:{run_id}:{receipt['receipt_id']}:bronze",
                    receipt_node,
                    f"bronze:{run_id}",
                    type="stored_in_bronze",
                    status="received",
                    run_id=run_id,
                    receipt_id=receipt["receipt_id"],
                    details={"link_basis": "persisted Bronze receipt"},
                )
        silver_state = layer_state(storage, run_id, "silver")
        current_silver_build = silver_state["current_build_id"]
        for batch in storage.iter_dataset(run_id, "shots"):
            for shot in batch:
                if not _selected(shot["shot_event_id"], shot.get("machine_id"), machine_id, shot_id):
                    continue
                silver_shot_node = f"silver_shot:{run_id}:{shot['shot_event_id']}"
                builder.node(
                    silver_shot_node,
                    type="shot",
                    layer="silver",
                    run_id=run_id,
                    status=silver_state["current_status"],
                    label=f"Silver shot\n{shot['shot_event_id'][:8]}",
                    machine_id=shot.get("machine_id"),
                    shot_id=shot["shot_event_id"],
                    processing_run_id=silver_state["current_processing_run_id"],
                    build_id=current_silver_build,
                    details=shot,
                )
                if current_silver_build:
                    builder.edge(
                        f"edge:{run_id}:{shot['shot_event_id']}:silver_member",
                        silver_shot_node,
                        f"silver_build:{run_id}:{current_silver_build}",
                        type="current_silver_member",
                        status=silver_state["current_status"],
                        run_id=run_id,
                        shot_id=shot["shot_event_id"],
                        processing_run_id=silver_state["current_processing_run_id"],
                        build_id=current_silver_build,
                        details={"link_basis": "persisted current Silver shot dataset and current build pointer"},
                    )
                for receipt_id in json.loads(shot.get("source_receipt_ids_json") or "[]"):
                    builder.edge(
                        f"edge:{run_id}:{receipt_id}:{shot['shot_event_id']}:curate",
                        f"receipt:{run_id}:{receipt_id}",
                        silver_shot_node,
                        type="curated_from_receipt",
                        status="persisted",
                        run_id=run_id,
                        shot_id=shot["shot_event_id"],
                        receipt_id=receipt_id,
                        details={"link_basis": "shot.source_receipt_ids_json"},
                    )
    return {
        "read_only": True,
        "nodes": builder.nodes,
        "edges": builder.edges,
        "attempts": sorted(all_attempts, key=lambda row: row.get("started_at_utc", ""), reverse=True),
        "truncated": builder.truncated,
        "node_limit": node_limit,
        "filters": {"run_ids": selected_run_ids, "machine_id": machine_id, "shot_id": shot_id},
    }
