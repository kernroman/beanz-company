from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from beanz import SCHEMA_VERSION
from beanz.detectors import TransparentRuleDetector
from beanz.storage import RunStorage
from beanz.util import deterministic_id


@dataclass
class DashboardFilters:
    start_date: str | None = None
    end_date: str | None = None
    region: str | None = None
    city: str | None = None
    household_size: int | None = None
    machine_id: str | None = None
    user_id: str | None = None
    profile_id: str | None = None
    coffee_id: str | None = None
    issue_type: str | None = None
    shot_id: str | None = None

    def active(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value not in (None, "")}


def _rows(cursor: Any) -> list[dict[str, Any]]:
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


class Analytics:
    def __init__(self, storage: RunStorage, run_id: str, config: dict[str, Any] | None = None):
        self.storage = storage
        self.run_id = run_id
        self.run = storage.load_run(run_id)
        self.config = config or self.run["configuration"]

    def _filtered(self, filters: DashboardFilters) -> tuple[str, list[Any]]:
        conditions = ["s.run_id = ?"]
        parameters: list[Any] = [self.run_id]
        mapping = {
            "start_date": ("s.shot_date >= ?", filters.start_date),
            "end_date": ("s.shot_date <= ?", filters.end_date),
            "region": ("h.region = ?", filters.region),
            "city": ("h.city = ?", filters.city),
            "household_size": ("h.household_size = ?", filters.household_size),
            "machine_id": ("s.machine_id = ?", filters.machine_id),
            "user_id": ("s.user_id = ?", filters.user_id),
            "profile_id": ("s.profile_id = ?", filters.profile_id),
            "coffee_id": ("s.coffee_id = ?", filters.coffee_id),
            "shot_id": ("s.shot_event_id = ?", filters.shot_id),
        }
        for name, (condition, value) in mapping.items():
            if value not in (None, ""):
                conditions.append(condition)
                parameters.append(value)
        if filters.issue_type:
            conditions.append("EXISTS (SELECT 1 FROM findings f WHERE f.run_id = s.run_id AND f.shot_event_id = s.shot_event_id AND f.issue_type = ?)")
            parameters.append(filters.issue_type)
        cte = f"""
            WITH filtered_shots AS (
                SELECT s.*, h.household_size, h.city, h.region, h.latitude, h.longitude
                FROM shots s
                JOIN households h ON h.household_id = s.household_id
                WHERE {' AND '.join(conditions)}
            )
        """
        return cte, parameters

    def filtered_shots(self, filters: DashboardFilters | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        filters = filters or DashboardFilters()
        cte, parameters = self._filtered(filters)
        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT ?"
            parameters.append(limit)
        connection = self.storage.connect(self.run_id)
        try:
            cursor = connection.execute(cte + f" SELECT * FROM filtered_shots ORDER BY shot_timestamp_utc, shot_event_id{limit_sql}", parameters)
            return _rows(cursor)
        finally:
            connection.close()

    def kpis(self, filters: DashboardFilters | None = None) -> dict[str, Any]:
        filters = filters or DashboardFilters()
        cte, parameters = self._filtered(filters)
        connection = self.storage.connect(self.run_id)
        try:
            row = _rows(connection.execute(cte + """
                SELECT
                    COUNT(*) AS shot_count,
                    COUNT(DISTINCT user_id) AS active_users,
                    COUNT(DISTINCT machine_id) AS active_machines,
                    COALESCE(SUM(final_beverage_g), 0) AS beverage_mass_g,
                    AVG(duration_s) AS mean_duration_s,
                    COUNT(*) FILTER (WHERE outcome = 'successful') AS successful_shots,
                    COUNT(*) FILTER (WHERE outcome = 'completed_deviating') AS deviating_shots,
                    COUNT(*) FILTER (WHERE outcome = 'aborted') AS aborted_shots,
                    COUNT(*) FILTER (WHERE outcome = 'failed') AS failed_shots
                FROM filtered_shots
            """, parameters))[0]
        finally:
            connection.close()
        count = row["shot_count"]
        row["shots_per_active_user"] = count / row["active_users"] if row["active_users"] else 0
        for outcome in ("successful", "deviating", "aborted", "failed"):
            row[f"{outcome}_rate"] = row[f"{outcome}_shots"] / count if count else 0
        row["transmission_completeness"] = self.run.get("counts", {}).get("transmission_completeness")
        row["transmission_scope"] = "Whole run; missing shots cannot be assigned to dashboard filters"
        return row

    def trends(self, filters: DashboardFilters | None = None) -> list[dict[str, Any]]:
        cte, parameters = self._filtered(filters or DashboardFilters())
        connection = self.storage.connect(self.run_id)
        try:
            return _rows(connection.execute(cte + """
                SELECT shot_date, COUNT(*) AS shot_count, COALESCE(SUM(final_beverage_g), 0) AS beverage_mass_g,
                       AVG(duration_s) AS mean_duration_s, COUNT(DISTINCT user_id) AS active_users
                FROM filtered_shots GROUP BY shot_date ORDER BY shot_date
            """, parameters))
        finally:
            connection.close()

    def comparison(self, dimension: str, filters: DashboardFilters | None = None) -> list[dict[str, Any]]:
        columns = {
            "region": "region",
            "city": "city",
            "household_size": "household_size",
            "machine_id": "machine_id",
            "profile_id": "profile_id",
            "profile_name": "profile_name",
            "coffee_id": "coffee_id",
            "coffee_name": "coffee_name",
        }
        if dimension not in columns:
            raise ValueError(f"Unsupported comparison dimension {dimension}")
        column = columns[dimension]
        cte, parameters = self._filtered(filters or DashboardFilters())
        connection = self.storage.connect(self.run_id)
        try:
            return _rows(connection.execute(cte + f"""
                SELECT {column} AS dimension, COUNT(*) AS shot_count, COUNT(DISTINCT user_id) AS active_users,
                       AVG(duration_s) AS mean_duration_s, COALESCE(SUM(final_beverage_g), 0) AS beverage_mass_g
                FROM filtered_shots GROUP BY {column} ORDER BY shot_count DESC, dimension
            """, parameters))
        finally:
            connection.close()

    def map_points(self, filters: DashboardFilters | None = None) -> list[dict[str, Any]]:
        cte, parameters = self._filtered(filters or DashboardFilters())
        connection = self.storage.connect(self.run_id)
        try:
            return _rows(connection.execute(cte + """
                SELECT household_id, city, region, latitude, longitude, COUNT(*) AS shot_count,
                       COUNT(DISTINCT user_id) AS active_users, COUNT(DISTINCT machine_id) AS beans_model_t_instances
                FROM filtered_shots
                GROUP BY household_id, city, region, latitude, longitude
                ORDER BY city, household_id
            """, parameters))
        finally:
            connection.close()

    def findings(self, filters: DashboardFilters | None = None, limit: int = 5000) -> list[dict[str, Any]]:
        cte, parameters = self._filtered(filters or DashboardFilters())
        parameters.extend([self.run_id, limit])
        connection = self.storage.connect(self.run_id)
        try:
            return _rows(connection.execute(cte + """
                SELECT f.* FROM findings f
                JOIN filtered_shots s ON s.run_id = f.run_id AND s.shot_event_id = f.shot_event_id
                WHERE f.run_id = ? ORDER BY f.severity DESC, f.shot_event_id, f.issue_type LIMIT ?
            """, parameters))
        finally:
            connection.close()

    def shot_detail(self, shot_id: str, include_ground_truth: bool = False) -> dict[str, Any] | None:
        shots = self.filtered_shots(DashboardFilters(shot_id=shot_id), 1)
        if not shots:
            return None
        connection = self.storage.connect(self.run_id)
        try:
            telemetry = _rows(connection.execute(
                "SELECT * FROM telemetry WHERE run_id = ? AND shot_event_id = ? ORDER BY elapsed_time_s, sample_index",
                [self.run_id, shot_id],
            ))
            findings = _rows(connection.execute(
                "SELECT * FROM findings WHERE run_id = ? AND shot_event_id = ? ORDER BY issue_type",
                [self.run_id, shot_id],
            ))
            ground_truth = None
            latent = None
            if include_ground_truth:
                ground_truth = _rows(connection.execute(
                    "SELECT * FROM ground_truth WHERE run_id = ? AND shot_event_id = ?",
                    [self.run_id, shot_id],
                ))
                latent = _rows(connection.execute(
                    "SELECT * FROM latent_telemetry WHERE run_id = ? AND shot_event_id = ? ORDER BY elapsed_time_s, sample_index LIMIT 5000",
                    [self.run_id, shot_id],
                ))
        finally:
            connection.close()
        shot = shots[0]
        profile_key = f"{shot['profile_id']}:v{shot['profile_version']}"
        profile = self.run.get("catalog_snapshots", {}).get("profiles", {}).get(profile_key)
        return {
            "shot": shot,
            "telemetry": telemetry,
            "findings": findings,
            "profile": profile,
            "ground_truth": ground_truth[0] if ground_truth else None,
            "latent_telemetry": latent or [],
        }

    def dial_in_sequences(self, filters: DashboardFilters | None = None, limit: int = 5000) -> list[dict[str, Any]]:
        filters = filters or DashboardFilters()
        connection = self.storage.connect(self.run_id)
        try:
            sequences = _rows(connection.execute(
                "SELECT * FROM dial_in_sequences WHERE run_id = ? ORDER BY started_at_utc, user_id LIMIT ?",
                [self.run_id, limit],
            ))
        finally:
            connection.close()
        if not filters.active():
            return sequences
        shot_ids = {row["shot_event_id"] for row in self.filtered_shots(filters)}
        selected = []
        for sequence in sequences:
            identifiers = json.loads(sequence["shot_ids_json"])
            if shot_ids.intersection(identifiers):
                selected.append(sequence)
        return selected


def build_gold(storage: RunStorage, run_id: str, config: dict[str, Any]) -> dict[str, int]:
    for dataset in ("findings", "daily_aggregates", "profile_popularity", "dial_in_sequences"):
        storage.reset_dataset(run_id, dataset)
    detector = TransparentRuleDetector(config)
    finding_buffer: list[dict[str, Any]] = []
    finding_count = 0
    for shots in storage.iter_dataset(run_id, "shots"):
        for finding in detector.detect(shots):
            finding_buffer.append(
                {
                    "finding_id": deterministic_id(run_id, finding.shot_event_id, detector.detector_id, finding.issue_type),
                    "run_id": run_id,
                    "shot_event_id": finding.shot_event_id,
                    "entity_id": finding.entity_id,
                    "detector_id": detector.detector_id,
                    "detector_version": detector.version,
                    "analysis_method": detector.analysis_method,
                    "issue_type": finding.issue_type,
                    "category": finding.category,
                    "severity": finding.severity,
                    "score": finding.score,
                    "evidence_json": json.dumps(finding.evidence, sort_keys=True),
                    "recommendation": finding.recommendation,
                    "schema_version": SCHEMA_VERSION,
                }
            )
            finding_count += 1
            if len(finding_buffer) >= 5000:
                storage.append_batch(run_id, "findings", finding_buffer)
                finding_buffer.clear()
    if finding_buffer:
        storage.append_batch(run_id, "findings", finding_buffer)
    connection = storage.connect(run_id)
    try:
        daily = _rows(connection.execute("""
            SELECT s.shot_date, h.region, h.city, s.profile_id, s.coffee_id,
                   COUNT(*) AS shot_count, COUNT(DISTINCT s.user_id) AS active_users,
                   COUNT(DISTINCT s.machine_id) AS active_machines,
                   COALESCE(SUM(s.final_beverage_g), 0) AS beverage_g,
                   AVG(s.duration_s) AS mean_duration_s,
                   COUNT(*) FILTER (WHERE s.outcome = 'successful') AS successful_shots,
                   COUNT(*) FILTER (WHERE s.outcome = 'completed_deviating') AS deviating_shots,
                   COUNT(*) FILTER (WHERE s.outcome = 'aborted') AS aborted_shots,
                   COUNT(*) FILTER (WHERE s.outcome = 'failed') AS failed_shots
            FROM shots s JOIN households h ON h.household_id = s.household_id
            WHERE s.run_id = ?
            GROUP BY s.shot_date, h.region, h.city, s.profile_id, s.coffee_id
            ORDER BY s.shot_date, h.region, h.city, s.profile_id, s.coffee_id
        """, [run_id]))
        daily_rows = [
            {**row, "run_id": run_id, "detector_version": detector.version, "schema_version": SCHEMA_VERSION}
            for row in daily
        ]
        storage.append_batch(run_id, "daily_aggregates", daily_rows)
        popularity = _rows(connection.execute("""
            SELECT profile_id, profile_version, profile_name, profile_origin, COUNT(*) AS shot_count,
                   COUNT(DISTINCT user_id) AS active_users
            FROM shots WHERE run_id = ?
            GROUP BY profile_id, profile_version, profile_name, profile_origin
            ORDER BY shot_count DESC, profile_id, profile_version
        """, [run_id]))
        popularity_rows = [
            {**row, "run_id": run_id, "detector_version": detector.version, "schema_version": SCHEMA_VERSION}
            for row in popularity
        ]
        storage.append_batch(run_id, "profile_popularity", popularity_rows)
        analytics = config["analytics"]
        gap_seconds = analytics["max_dial_in_gap_hours"] * 3600
        sequences = _rows(connection.execute("""
            WITH ordered AS (
                SELECT s.user_id, s.shot_event_id, s.shot_timestamp_utc, s.beverage_ratio, s.duration_s, s.outcome,
                       LAG(CAST(s.shot_timestamp_utc AS TIMESTAMPTZ)) OVER (
                           PARTITION BY s.user_id ORDER BY CAST(s.shot_timestamp_utc AS TIMESTAMPTZ), s.shot_event_id
                       ) AS previous_ts
                FROM shots s WHERE s.run_id = ?
            ), marked AS (
                SELECT *, CASE WHEN previous_ts IS NULL OR
                    date_diff('second', previous_ts, CAST(shot_timestamp_utc AS TIMESTAMPTZ)) > ?
                    THEN 1 ELSE 0 END AS new_sequence
                FROM ordered
            ), numbered AS (
                SELECT *, SUM(new_sequence) OVER (
                    PARTITION BY user_id ORDER BY CAST(shot_timestamp_utc AS TIMESTAMPTZ), shot_event_id
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                ) AS sequence_number
                FROM marked
            )
            SELECT user_id, sequence_number, MIN(shot_timestamp_utc) AS started_at_utc,
                   MAX(shot_timestamp_utc) AS ended_at_utc, COUNT(*) AS shot_count,
                   LIST(shot_event_id ORDER BY CAST(shot_timestamp_utc AS TIMESTAMPTZ), shot_event_id) AS shot_ids,
                   LIST(CASE WHEN beverage_ratio BETWEEN ? AND ? AND duration_s BETWEEN ? AND ?
                             AND outcome = 'successful' THEN 1 ELSE 0 END
                        ORDER BY CAST(shot_timestamp_utc AS TIMESTAMPTZ), shot_event_id) AS sweet_flags
            FROM numbered
            GROUP BY user_id, sequence_number
            HAVING COUNT(*) >= ?
            ORDER BY user_id, started_at_utc
        """, [
            run_id,
            gap_seconds,
            analytics["sweet_spot_ratio_min"],
            analytics["sweet_spot_ratio_max"],
            analytics["sweet_spot_duration_min_s"],
            analytics["sweet_spot_duration_max_s"],
            analytics["min_sequence_shots"],
        ]))
    finally:
        connection.close()
    sequence_rows: list[dict[str, Any]] = []
    for sequence in sequences:
        flags = list(sequence["sweet_flags"])
        reached = 1 in flags
        attempts = flags.index(1) + 1 if reached else None
        shot_ids = list(sequence["shot_ids"])
        sequence_rows.append(
            {
                "sequence_id": deterministic_id("dial-in-v1", sequence["user_id"], sequence["started_at_utc"], shot_ids),
                "run_id": run_id,
                "user_id": sequence["user_id"],
                "started_at_utc": sequence["started_at_utc"],
                "ended_at_utc": sequence["ended_at_utc"],
                "shot_ids_json": json.dumps(shot_ids),
                "shot_count": sequence["shot_count"],
                "sweet_spot_reached": reached,
                "attempts_to_sweet_spot": attempts,
                "censored": not reached,
                "detector_version": detector.version,
                "schema_version": SCHEMA_VERSION,
            }
        )
    storage.append_batch(run_id, "dial_in_sequences", sequence_rows)
    counts = {"findings": finding_count, "dial_in_sequences": len(sequence_rows)}
    storage.update_run(run_id, detector_version=detector.version, analytics_configuration=analytics, counts={**storage.load_run(run_id).get("counts", {}), **counts})
    return counts
