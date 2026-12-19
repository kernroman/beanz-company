from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any, Iterator

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from beanz.schemas import DATASET_LAYERS, SCHEMAS
from beanz.util import atomic_write_json, new_id, read_json

SAFE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")


class StorageError(ValueError):
    pass


class RunStorage:
    def __init__(self, data_root: str | Path):
        self.data_root = Path(data_root)
        self.runs_root = self.data_root / "runs"
        self.runs_root.mkdir(parents=True, exist_ok=True)
        self._counters: dict[tuple[str, str, str], int] = {}

    def run_dir(self, run_id: str) -> Path:
        if not SAFE_NAME.fullmatch(run_id):
            raise StorageError("run_id: unsafe run identifier")
        return self.runs_root / run_id

    def create_run(self, metadata: dict[str, Any]) -> None:
        run_id = metadata.get("run_id", "")
        path = self.run_dir(run_id)
        if path.exists():
            raise StorageError(f"Run {run_id} already exists")
        path.mkdir(parents=True)
        atomic_write_json(path / "run.json", metadata)

    def load_run(self, run_id: str) -> dict[str, Any]:
        path = self.run_dir(run_id) / "run.json"
        if not path.exists():
            raise StorageError(f"Run {run_id} does not exist")
        return read_json(path)

    def list_runs(self) -> list[dict[str, Any]]:
        runs: list[dict[str, Any]] = []
        for path in sorted(self.runs_root.glob("*/run.json")):
            try:
                runs.append(read_json(path))
            except (OSError, ValueError):
                continue
        return sorted(runs, key=lambda run: run.get("created_at_utc", ""), reverse=True)

    def update_run(self, run_id: str, **changes: Any) -> dict[str, Any]:
        metadata = self.load_run(run_id)
        metadata.update(changes)
        atomic_write_json(self.run_dir(run_id) / "run.json", metadata)
        return metadata

    def delete_run(self, run_id: str) -> None:
        path = self.run_dir(run_id)
        if not path.exists():
            raise StorageError(f"Run {run_id} does not exist")
        temporary = self.runs_root / f".deleting-{new_id()}"
        os.replace(path, temporary)
        shutil.rmtree(temporary)

    def dataset_dir(self, run_id: str, dataset: str, partition: str | None = None) -> Path:
        if dataset not in SCHEMAS or not SAFE_NAME.fullmatch(dataset):
            raise StorageError(f"Unknown dataset {dataset}")
        layer = DATASET_LAYERS[dataset]
        path = self.run_dir(run_id) / layer / dataset
        if partition:
            if not SAFE_NAME.fullmatch(partition):
                raise StorageError("Unsafe partition name")
            path /= partition
        return path

    def _write_table(self, path: Path, rows: list[dict[str, Any]], dataset: str) -> None:
        if not rows:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist(rows, schema=SCHEMAS[dataset])
        temporary = path.with_name(f".{path.name}.{new_id()}.tmp")
        try:
            pq.write_table(table, temporary, compression="zstd")
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()

    def append_batch(
        self,
        run_id: str,
        dataset: str,
        rows: list[dict[str, Any]],
        partition_field: str | None = None,
    ) -> None:
        groups: dict[str, list[dict[str, Any]]] = {"": rows}
        if partition_field:
            groups = {}
            for row in rows:
                partition = str(row.get(partition_field) or "unknown")
                if not SAFE_NAME.fullmatch(partition):
                    raise StorageError(f"Unsafe {partition_field} partition value")
                groups.setdefault(partition, []).append(row)
        for partition, group in groups.items():
            if not group:
                continue
            key = (run_id, dataset, partition)
            if key not in self._counters:
                directory = self.dataset_dir(run_id, dataset, partition)
                self._counters[key] = len(list(directory.glob("part-*.parquet"))) if directory.exists() else 0
            index = self._counters[key]
            directory = self.dataset_dir(run_id, dataset, partition)
            self._write_table(directory / f"part-{index:05d}.parquet", group, dataset)
            self._counters[key] = index + 1

    def replace_dataset(self, run_id: str, dataset: str, rows: list[dict[str, Any]]) -> None:
        directory = self.dataset_dir(run_id, dataset)
        temporary = directory.with_name(f".{directory.name}-{new_id()}.tmp")
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir(parents=True)
        self._write_table(temporary / "part-00000.parquet", rows, dataset)
        backup = directory.with_name(f".{directory.name}-{new_id()}.old")
        if directory.exists():
            os.replace(directory, backup)
        os.replace(temporary, directory)
        if backup.exists():
            shutil.rmtree(backup)
        self._counters.pop((run_id, dataset, ""), None)

    def reset_dataset(self, run_id: str, dataset: str) -> None:
        directory = self.dataset_dir(run_id, dataset)
        if directory.exists():
            shutil.rmtree(directory)
        for key in list(self._counters):
            if key[0] == run_id and key[1] == dataset:
                del self._counters[key]

    def dataset_files(self, run_id: str, dataset: str) -> list[Path]:
        directory = self.dataset_dir(run_id, dataset)
        if not directory.exists():
            return []
        return sorted(directory.rglob("part-*.parquet"))

    def iter_dataset(self, run_id: str, dataset: str, batch_size: int = 5000) -> Iterator[list[dict[str, Any]]]:
        for path in self.dataset_files(run_id, dataset):
            parquet = pq.ParquetFile(path)
            for batch in parquet.iter_batches(batch_size=batch_size):
                yield batch.to_pylist()

    def read_dataset(self, run_id: str, dataset: str, limit: int | None = None) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for batch in self.iter_dataset(run_id, dataset):
            rows.extend(batch)
            if limit is not None and len(rows) >= limit:
                return rows[:limit]
        return rows

    def connect(self, run_id: str) -> duckdb.DuckDBPyConnection:
        connection = duckdb.connect()
        registered: set[str] = set()
        for dataset, layer in DATASET_LAYERS.items():
            files = self.dataset_files(run_id, dataset)
            view = dataset
            if files:
                file_strings = [str(path) for path in files]
                connection.read_parquet(file_strings, union_by_name=True).create_view(view)
            else:
                empty_name = f"_{dataset}_empty"
                connection.register(empty_name, pa.Table.from_pylist([], schema=SCHEMAS[dataset]))
                connection.execute(f"CREATE VIEW {view} AS SELECT * FROM {empty_name}")
            registered.add(view)
        return connection

    def count(self, run_id: str, dataset: str) -> int:
        connection = self.connect(run_id)
        try:
            return int(connection.execute(f"SELECT COUNT(*) FROM {dataset}").fetchone()[0])
        finally:
            connection.close()
