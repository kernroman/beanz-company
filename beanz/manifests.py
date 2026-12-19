from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from beanz import SCHEMA_VERSION, __version__
from beanz.schemas import DATASET_LAYERS
from beanz.storage import RunStorage
from beanz.util import atomic_write_json, deterministic_id, read_json, utc_now


def document_hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def lineage(storage: RunStorage, run_id: str, datasets: Iterable[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    run_dir = storage.run_dir(run_id)
    for dataset in sorted(set(datasets)):
        files = storage.dataset_files(run_id, dataset)
        rows.append({
            "layer": DATASET_LAYERS[dataset],
            "dataset": dataset,
            "schema_version": SCHEMA_VERSION,
            "file_count": len(files),
            "files": [
                {
                    "path": str(path.relative_to(run_dir)),
                    "sha256": file_hash(path),
                    "bytes": path.stat().st_size,
                }
                for path in files
            ],
        })
    return rows


def create_manifest(
    storage: RunStorage,
    run_id: str,
    layer: str,
    configuration: dict[str, Any],
    source_datasets: Iterable[str],
    output_datasets: Iterable[str],
    counts: dict[str, Any],
    status: str,
) -> dict[str, Any]:
    if layer not in {"silver", "gold"}:
        raise ValueError("Manifest layer must be silver or gold")
    inputs = lineage(storage, run_id, source_datasets)
    configuration_hash = document_hash(configuration)
    input_hash = document_hash({"implementation_version": __version__, "configuration_sha256": configuration_hash, "inputs": inputs})
    build_id = deterministic_id("beanz-build-v1", run_id, layer, input_hash)
    path = storage.run_dir(run_id) / "manifests" / layer / f"{build_id}.json"
    if path.exists():
        manifest = read_json(path)
        builds = dict(storage.load_run(run_id).get("builds", {}))
        builds[layer] = build_id
        storage.update_run(run_id, builds=builds)
        return manifest
    manifest = {
        "implementation_version": __version__,
        "build_id": build_id,
        "run_id": run_id,
        "layer": layer,
        "status": status,
        "build_timestamp_utc": utc_now(),
        "schema_version": SCHEMA_VERSION,
        "configuration": configuration,
        "configuration_sha256": configuration_hash,
        "input_lineage": inputs,
        "input_hash": input_hash,
        "output_schema_versions": {dataset: SCHEMA_VERSION for dataset in sorted(set(output_datasets))},
        "output_lineage": lineage(storage, run_id, output_datasets),
        "counts": counts,
    }
    atomic_write_json(path, manifest)
    builds = dict(storage.load_run(run_id).get("builds", {}))
    builds[layer] = build_id
    storage.update_run(run_id, builds=builds)
    return manifest


def latest_manifest(storage: RunStorage, run_id: str, layer: str) -> dict[str, Any] | None:
    run = storage.load_run(run_id)
    build_id = run.get("builds", {}).get(layer)
    if build_id:
        path = storage.run_dir(run_id) / "manifests" / layer / f"{build_id}.json"
        if path.exists():
            return read_json(path)
    directory = storage.run_dir(run_id) / "manifests" / layer
    if not directory.exists():
        return None
    paths = sorted(directory.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    return read_json(paths[0]) if paths else None
