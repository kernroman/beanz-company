from __future__ import annotations

import copy
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from beanz import SCHEMA_VERSION, __version__
from beanz.curation import CURATED_DATASETS
from beanz.gold import build_gold
from beanz.manifests import document_hash, file_hash, lineage, latest_manifest
from beanz.rules import RuleError, RuleStore
from beanz.silver import build_silver
from beanz.storage import RunStorage
from beanz.util import atomic_write_json, new_id, read_json, utc_now

GOLD_DATASETS = ["gold_aggregates", "dial_in_summary", "daily_aggregates", "profile_popularity"]
LAYERS = {"silver", "gold"}


class ProcessingError(RuntimeError):
    pass


def _attempt_dir(storage: RunStorage, run_id: str, layer: str) -> Path:
    return storage.run_dir(run_id) / "manifests" / f"{layer}_builds"


def attempt_path(storage: RunStorage, run_id: str, layer: str, processing_run_id: str) -> Path:
    if layer not in LAYERS:
        raise ProcessingError(f"Unknown processing layer {layer}")
    try:
        uuid.UUID(processing_run_id)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ProcessingError("processing_run_id must be a UUID") from exc
    return _attempt_dir(storage, run_id, layer) / f"{processing_run_id}.json"


def _write_immutable_attempt(storage: RunStorage, run_id: str, layer: str, record: dict[str, Any]) -> None:
    path = attempt_path(storage, run_id, layer, record["processing_run_id"])
    if path.exists():
        raise ProcessingError(f"Processing attempt {record['processing_run_id']} already exists and is immutable")
    atomic_write_json(path, record)


def _new_processing_run_id(storage: RunStorage) -> str:
    while True:
        candidate = new_id()
        uuid.UUID(candidate)
        existing = list(storage.runs_root.glob(f"*/manifests/*_builds/{candidate}.json"))
        if not existing:
            return candidate


def _output_datasets(layer: str) -> list[str]:
    return list(CURATED_DATASETS) if layer == "silver" else list(GOLD_DATASETS)


def _capture_backup(storage: RunStorage, run_id: str, layer: str, destination: Path) -> None:
    for dataset in _output_datasets(layer):
        source = storage.dataset_dir(run_id, dataset)
        if source.exists():
            shutil.copytree(source, destination / "datasets" / dataset)
    manifest_dir = storage.run_dir(run_id) / "manifests" / layer
    if manifest_dir.exists():
        shutil.copytree(manifest_dir, destination / "manifest")
    shutil.copy2(storage.run_dir(run_id) / "run.json", destination / "run.json")


def _restore_backup(storage: RunStorage, run_id: str, layer: str, backup: Path, original_run: dict[str, Any]) -> None:
    for dataset in _output_datasets(layer):
        storage.reset_dataset(run_id, dataset)
        saved = backup / "datasets" / dataset
        if saved.exists():
            destination = storage.dataset_dir(run_id, dataset)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(saved, destination)
    manifest_dir = storage.run_dir(run_id) / "manifests" / layer
    if manifest_dir.exists():
        shutil.rmtree(manifest_dir)
    saved_manifest = backup / "manifest"
    if saved_manifest.exists():
        manifest_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(saved_manifest, manifest_dir)
    atomic_write_json(storage.run_dir(run_id) / "run.json", original_run)


def _source_details(storage: RunStorage, run_id: str, layer: str, configuration: dict[str, Any] | None) -> dict[str, Any]:
    run = storage.load_run(run_id)
    if layer == "silver":
        datasets = ["receipts"]
        source_lineage = lineage(storage, run_id, datasets)
        source_hash = document_hash({
            "run_id": run_id,
            "layer": "bronze",
            "generation_configuration": run.get("configuration"),
            "catalog_snapshots": run.get("catalog_snapshots"),
            "lineage": source_lineage,
        })
        return {
            "source_scope": {"run_ids": [run_id], "layers": ["bronze"]},
            "source_run_ids": [run_id],
            "source_manifest_hash": None,
            "source_hash": source_hash,
            "source_lineage": source_lineage,
            "source_layer_versions": {"bronze": {"run_id": run_id, "schema_version": SCHEMA_VERSION}},
        }
    silver_manifest = latest_manifest(storage, run_id, "silver")
    if silver_manifest is None:
        raise RuleError("Silver is unbuilt; activate Process Bronze → Silver before processing Gold")
    include_bronze = isinstance(configuration, dict) and "bronze" in configuration.get("source_layers", [])
    datasets = ["shots", "households", "users", "machines", "findings", "dial_in_sequences"]
    layers = ["silver"]
    if include_bronze:
        datasets.append("receipts")
        layers.append("bronze")
    source_lineage = lineage(storage, run_id, datasets)
    build_id = silver_manifest["build_id"]
    manifest_path = storage.run_dir(run_id) / "manifests" / "silver" / f"{build_id}.json"
    manifest_hash = file_hash(manifest_path)
    processing = run.get("processing", {}).get("silver", {})
    silver_processing_run_id = processing.get("current_processing_run_id")
    source_hash = document_hash({
        "silver_manifest_sha256": manifest_hash,
        "silver_processing_run_id": silver_processing_run_id,
        "source_layers": layers,
        "lineage": source_lineage,
    })
    return {
        "source_scope": {"run_ids": [run_id], "layers": layers},
        "source_run_ids": [run_id],
        "source_manifest_hash": manifest_hash,
        "source_hash": source_hash,
        "source_lineage": source_lineage,
        "source_layer_versions": {
            "silver": {
                "build_id": build_id,
                "processing_run_id": silver_processing_run_id,
                "input_hash": silver_manifest.get("input_hash"),
                "status": silver_manifest.get("status"),
            },
            **({"bronze": {"run_id": run_id, "schema_version": SCHEMA_VERSION}} if include_bronze else {}),
        },
    }


def _identity_fields(layer: str, configuration: Any) -> dict[str, Any]:
    if not isinstance(configuration, dict):
        configuration_hash = document_hash(configuration) if configuration is not None else None
        return {
            "rule_set_id": None,
            "rule_set_version": None,
            "rule_set_hash": None,
            "configuration_id": None,
            "configuration_version": None,
            "configuration_hash": None,
            "rule_configuration": configuration,
            "rule_configuration_sha256": configuration_hash,
        }
    configuration_hash = document_hash(configuration)
    if layer == "silver":
        return {
            "rule_set_id": configuration.get("rule_set_id"),
            "rule_set_version": configuration.get("version"),
            "rule_set_hash": configuration_hash,
            "configuration_id": None,
            "configuration_version": None,
            "configuration_hash": None,
            "rule_configuration": configuration,
            "rule_configuration_sha256": configuration_hash,
        }
    return {
        "rule_set_id": None,
        "rule_set_version": None,
        "rule_set_hash": None,
        "configuration_id": configuration.get("configuration_id"),
        "configuration_version": configuration.get("version"),
        "configuration_hash": configuration_hash,
        "rule_configuration": configuration,
        "rule_configuration_sha256": configuration_hash,
    }


def _update_run_after_attempt(
    storage: RunStorage,
    run_id: str,
    layer: str,
    attempt: dict[str, Any],
    result: dict[str, Any] | None,
) -> None:
    run = storage.load_run(run_id)
    processing = copy.deepcopy(run.get("processing", {}))
    previous = processing.get(layer, {})
    succeeded = result is not None
    if succeeded:
        current = {
            "current_processing_run_id": attempt["processing_run_id"],
            "current_build_id": attempt["output_build_id"],
            "current_status": attempt["status"],
            "current_ended_at_utc": attempt["ended_at_utc"],
        }
    else:
        current = {
            "current_processing_run_id": previous.get("current_processing_run_id"),
            "current_build_id": previous.get("current_build_id"),
            "current_status": previous.get("current_status", "unbuilt"),
            "current_ended_at_utc": previous.get("current_ended_at_utc"),
        }
    processing[layer] = {
        **current,
        "latest_processing_run_id": attempt["processing_run_id"],
        "latest_status": attempt["status"],
        "latest_started_at_utc": attempt["started_at_utc"],
        "latest_ended_at_utc": attempt["ended_at_utc"],
        "latest_user_comment": attempt["user_comment"],
        "latest_errors": attempt["errors"],
    }
    layers = copy.deepcopy(run.get("layers", {}))
    layers[layer] = {
        "current_status": current["current_status"],
        "last_attempt_status": attempt["status"],
        "current_processing_run_id": current["current_processing_run_id"],
        "last_processing_run_id": attempt["processing_run_id"],
    }
    changes: dict[str, Any] = {
        "processing": processing,
        "layers": layers,
        f"{layer}_processing_run_id": attempt["processing_run_id"],
        f"{layer}_latest_status": attempt["status"],
        f"{layer}_last_run": {
            "processing_run_id": attempt["processing_run_id"],
            "user_comment": attempt["user_comment"],
            "started_at_utc": attempt["started_at_utc"],
            "ended_at_utc": attempt["ended_at_utc"],
            "status": attempt["status"],
            "errors": attempt["errors"],
        },
    }
    if succeeded:
        assert result is not None
        builds = dict(run.get("builds", {}))
        builds[layer] = attempt["output_build_id"]
        counts = dict(run.get("counts", {}))
        counts.update(attempt.get("counts", {}))
        stages = list(run.get("completed_stages", ["configured", "generation", "bronze"]))
        if layer not in stages:
            stages.append(layer)
        changes.update({
            "builds": builds,
            "counts": counts,
            "completed_stages": stages,
            f"{layer}_status": attempt["status"],
            f"{layer}_current_processing_run_id": attempt["processing_run_id"],
        })
        if layer == "silver":
            changes["gold_stale"] = True
            changes["silver_rule_set_id"] = attempt["rule_set_id"]
            changes["silver_rule_set_version"] = attempt["rule_set_version"]
        else:
            changes["status"] = attempt["status"]
            changes["gold_stale"] = False
    storage.update_run(run_id, **changes)


def process_layer(
    storage: RunStorage,
    run_id: str,
    layer: str,
    user_comment: str | None = None,
    configuration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if layer not in LAYERS:
        raise ProcessingError(f"Unknown processing layer {layer}")
    storage.load_run(run_id)
    processing_run_id = _new_processing_run_id(storage)
    started_at = utc_now()
    original_run = copy.deepcopy(storage.load_run(run_id))
    configuration_snapshot: dict[str, Any] | None = None
    source_details: dict[str, Any] = {
        "source_scope": {"run_ids": [run_id], "layers": ["bronze" if layer == "silver" else "silver"]},
        "source_run_ids": [run_id],
        "source_manifest_hash": None,
        "source_hash": None,
        "source_lineage": [],
        "source_layer_versions": {},
    }
    counts: dict[str, Any] = {}
    result: dict[str, Any] | None = None
    try:
        if user_comment is not None and not isinstance(user_comment, str):
            raise TypeError("user_comment must be text or null")
        normalized_comment = user_comment if user_comment is None or user_comment.strip() else None
        store = RuleStore(storage.data_root)
        store.ensure_defaults()
        configuration_snapshot = configuration or read_json(store.path(layer))
        source_details = _source_details(storage, run_id, layer, configuration_snapshot)
        errors = store.validate(layer, configuration_snapshot)
        if errors:
            raise RuleError("; ".join(errors))
        with tempfile.TemporaryDirectory(prefix=f".{layer}-processing-", dir=storage.data_root) as temporary:
            backup = Path(temporary)
            _capture_backup(storage, run_id, layer, backup)
            try:
                if layer == "silver":
                    result = build_silver(storage, run_id, configuration_snapshot)
                else:
                    result = build_gold(storage, run_id, configuration_snapshot)
                counts = dict(result.get("counts", {}))
                manifest = result["manifest"]
                ended_at = utc_now()
                attempt = {
                    "schema_version": SCHEMA_VERSION,
                    "implementation_version": __version__,
                    "processing_run_id": processing_run_id,
                    "run_id": run_id,
                    "layer": layer,
                    "user_comment": normalized_comment,
                    "started_at_utc": started_at,
                    "ended_at_utc": ended_at,
                    "status": result["status"],
                    **source_details,
                    **_identity_fields(layer, configuration_snapshot),
                    "counts": counts,
                    "errors": [],
                    "output_build_id": manifest["build_id"],
                    "output_manifest_hash": file_hash(storage.run_dir(run_id) / "manifests" / layer / f"{manifest['build_id']}.json"),
                    "output_lineage": manifest.get("output_lineage", []),
                }
                _update_run_after_attempt(storage, run_id, layer, attempt, result)
                _write_immutable_attempt(storage, run_id, layer, attempt)
                return attempt
            except BaseException:
                _restore_backup(storage, run_id, layer, backup, original_run)
                raise
    except BaseException as exc:
        ended_at = utc_now()
        status = "aborted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed"
        attempt = {
            "schema_version": SCHEMA_VERSION,
            "implementation_version": __version__,
            "processing_run_id": processing_run_id,
            "run_id": run_id,
            "layer": layer,
            "user_comment": user_comment if isinstance(user_comment, str) and user_comment.strip() else None,
            "started_at_utc": started_at,
            "ended_at_utc": ended_at,
            "status": status,
            **source_details,
            **_identity_fields(layer, configuration_snapshot),
            "counts": counts,
            "errors": [f"{type(exc).__name__}: {exc}"],
            "output_build_id": None,
            "output_manifest_hash": None,
            "output_lineage": [],
        }
        _write_immutable_attempt(storage, run_id, layer, attempt)
        _update_run_after_attempt(storage, run_id, layer, attempt, None)
        if status == "aborted":
            raise
        return attempt


def latest_attempt(storage: RunStorage, run_id: str, layer: str) -> dict[str, Any] | None:
    run = storage.load_run(run_id)
    processing_run_id = run.get("processing", {}).get(layer, {}).get("latest_processing_run_id")
    if not processing_run_id:
        return None
    path = attempt_path(storage, run_id, layer, processing_run_id)
    return read_json(path) if path.exists() else None


def current_attempt(storage: RunStorage, run_id: str, layer: str) -> dict[str, Any] | None:
    run = storage.load_run(run_id)
    processing_run_id = run.get("processing", {}).get(layer, {}).get("current_processing_run_id")
    if not processing_run_id:
        return None
    path = attempt_path(storage, run_id, layer, processing_run_id)
    return read_json(path) if path.exists() else None


def list_attempts(storage: RunStorage, run_id: str | None = None, layer: str | None = None) -> list[dict[str, Any]]:
    if layer is not None and layer not in LAYERS:
        raise ProcessingError(f"Unknown processing layer {layer}")
    runs = [storage.load_run(run_id)] if run_id is not None else storage.list_runs()
    records: list[dict[str, Any]] = []
    for run in runs:
        for candidate_layer in ([layer] if layer else ["silver", "gold"]):
            directory = _attempt_dir(storage, run["run_id"], candidate_layer)
            if not directory.exists():
                continue
            for path in directory.glob("*.json"):
                try:
                    records.append(read_json(path))
                except (OSError, ValueError):
                    continue
    return sorted(records, key=lambda record: record.get("started_at_utc", ""), reverse=True)


def layer_state(storage: RunStorage, run_id: str, layer: str) -> dict[str, Any]:
    run = storage.load_run(run_id)
    processing = run.get("processing", {}).get(layer, {})
    current = current_attempt(storage, run_id, layer)
    latest = latest_attempt(storage, run_id, layer)
    current_build_id = processing.get("current_build_id") or run.get("builds", {}).get(layer)
    current_status = processing.get("current_status") or run.get(f"{layer}_status") or ("completed" if current_build_id else "unbuilt")
    return {
        "run_id": run_id,
        "layer": layer,
        "current_status": current_status,
        "current_build_id": current_build_id,
        "current_processing_run_id": processing.get("current_processing_run_id"),
        "latest_status": processing.get("latest_status", "not_run"),
        "latest_processing_run_id": processing.get("latest_processing_run_id"),
        "current_attempt": current,
        "latest_attempt": latest,
        "current_manifest": latest_manifest(storage, run_id, layer),
        "output_available": any(storage.dataset_files(run_id, dataset) for dataset in _output_datasets(layer)),
    }
