from __future__ import annotations

import json
from typing import Any

from beanz import SCHEMA_VERSION
from beanz.curation import CURATED_DATASETS, curate_run, validate_payload
from beanz.detectors import TransparentRuleDetector
from beanz.manifests import create_manifest
from beanz.rules import RuleError, RuleStore, enabled_rule
from beanz.storage import RunStorage
from beanz.util import deterministic_id


def build_silver(storage: RunStorage, run_id: str, rules: dict[str, Any] | None = None, batch_rows: int = 5000) -> dict[str, Any]:
    store = RuleStore(storage.data_root)
    rules = rules or store.load("silver")
    errors = store.validate_silver(rules)
    if errors:
        raise RuleError("; ".join(errors))
    metrics = curate_run(storage, run_id, batch_rows=batch_rows, rules=rules)
    finding_count = 0
    analysis_rule = enabled_rule(rules, "shot_analysis")
    if analysis_rule is not None:
        parameters = analysis_rule["parameters"]
        detector = TransparentRuleDetector(parameters)
        buffer: list[dict[str, Any]] = []
        for shots in storage.iter_dataset(run_id, "shots"):
            shot_map = {row["shot_event_id"]: row for row in shots}
            for finding in detector.detect(shots):
                source_shot = shot_map[finding.shot_event_id]
                buffer.append({
                    "finding_id": deterministic_id(run_id, finding.shot_event_id, detector.detector_id, finding.issue_type, rules["version"]),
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
                    "source_layer": "silver",
                    "rule_set_id": rules["rule_set_id"],
                    "rule_set_version": rules["version"],
                    "rule_id": analysis_rule["rule_id"],
                    "source_receipt_ids_json": source_shot.get("source_receipt_ids_json"),
                    "schema_version": SCHEMA_VERSION,
                })
                finding_count += 1
                if len(buffer) >= 5000:
                    storage.append_batch(run_id, "findings", buffer)
                    buffer.clear()
        if buffer:
            storage.append_batch(run_id, "findings", buffer)
    sequence_count = 0
    sequence_rule = enabled_rule(rules, "dial_in_sequences")
    if sequence_rule is not None:
        sequence_count = _build_sequences(storage, run_id, rules, sequence_rule["parameters"])
    status = "completed" if metrics["curated_shots"] == metrics["expected_transmissions"] and metrics["quarantined_records"] == 0 else "partial"
    counts = {**metrics, "findings": finding_count, "silver_dial_in_sequences": sequence_count}
    manifest = create_manifest(
        storage,
        run_id,
        "silver",
        rules,
        ["receipts"],
        CURATED_DATASETS,
        counts,
        status,
    )
    storage.update_run(run_id, counts=counts, silver_status=status, gold_stale=True)
    return {"metrics": metrics, "manifest": manifest, "finding_count": finding_count, "sequence_count": sequence_count, "status": status}


def _build_sequences(storage: RunStorage, run_id: str, rules: dict[str, Any], parameters: dict[str, Any]) -> int:
    connection = storage.connect(run_id)
    try:
        cursor = connection.execute("""
            WITH ordered AS (
                SELECT s.user_id, s.shot_event_id, s.shot_timestamp_utc,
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
                   LIST(shot_event_id ORDER BY CAST(shot_timestamp_utc AS TIMESTAMPTZ), shot_event_id) AS shot_ids
            FROM numbered
            GROUP BY user_id, sequence_number
            HAVING COUNT(*) >= ?
            ORDER BY user_id, started_at_utc
        """, [run_id, parameters["max_gap_hours"] * 3600, parameters["min_shots"]])
        names = [column[0] for column in cursor.description]
        sequences = [dict(zip(names, row)) for row in cursor.fetchall()]
    finally:
        connection.close()
    rows: list[dict[str, Any]] = []
    for sequence in sequences:
        shot_ids = list(sequence["shot_ids"])
        rows.append({
            "sequence_id": deterministic_id("silver-dial-in-v1", rules["version"], sequence["user_id"], sequence["started_at_utc"], shot_ids),
            "run_id": run_id,
            "user_id": sequence["user_id"],
            "started_at_utc": sequence["started_at_utc"],
            "ended_at_utc": sequence["ended_at_utc"],
            "shot_ids_json": json.dumps(shot_ids),
            "shot_count": sequence["shot_count"],
            "sweet_spot_reached": None,
            "attempts_to_sweet_spot": None,
            "censored": None,
            "detector_version": f"{rules['rule_set_id']}-v{rules['version']}",
            "rule_set_id": rules["rule_set_id"],
            "rule_set_version": rules["version"],
            "schema_version": SCHEMA_VERSION,
        })
    storage.append_batch(run_id, "dial_in_sequences", rows)
    return len(rows)


def preview_silver(storage: RunStorage, run_id: str, rules: dict[str, Any], limit: int = 25) -> dict[str, Any]:
    store = RuleStore(storage.data_root)
    errors = store.validate_silver(rules)
    if errors:
        raise RuleError("; ".join(errors))
    run = storage.load_run(run_id)
    detector = None
    analysis_rule = enabled_rule(rules, "shot_analysis")
    if analysis_rule is not None:
        detector = TransparentRuleDetector(analysis_rule["parameters"])
    seen: set[str] = set()
    samples: list[dict[str, Any]] = []
    duplicates = 0
    quarantined = 0
    valid = 0
    finding_count = 0
    for batch in storage.iter_dataset(run_id, "receipts"):
        for receipt in sorted(batch, key=lambda row: row["arrival_sequence"]):
            if len(samples) >= limit:
                return {"samples": samples, "counts": {"received": len(samples), "valid": valid, "duplicates": duplicates, "quarantined": quarantined, "findings": finding_count}, "rule_set_id": rules["rule_set_id"], "rule_set_version": rules["version"]}
            shot_id = receipt.get("shot_event_id") or "malformed"
            try:
                payload = json.loads(receipt["payload_json"])
            except (json.JSONDecodeError, TypeError):
                payload = None
            errors = validate_payload(payload, receipt, run, rules)
            duplicate = shot_id in seen
            if duplicate:
                duplicates += 1
            if errors:
                quarantined += 1
                samples.append({"receipt_id": receipt["receipt_id"], "shot_id": shot_id, "status": "quarantine", "duplicate": duplicate, "errors": errors, "finding_types": []})
                continue
            seen.add(shot_id)
            valid += 1
            finding_types: list[str] = []
            if detector is not None:
                shot = dict(payload["shot"])
                shot["run_id"] = run_id
                findings = detector.detect([shot])
                finding_types = [finding.issue_type for finding in findings]
                finding_count += len(findings)
            entities = payload.get("entities", {})
            samples.append({
                "receipt_id": receipt["receipt_id"],
                "shot_id": shot_id,
                "status": "duplicate" if duplicate else "curate",
                "duplicate": duplicate,
                "errors": [],
                "entity_ids": {
                    "household_id": entities.get("household", {}).get("household_id"),
                    "user_id": entities.get("user", {}).get("user_id"),
                    "machine_id": entities.get("machine", {}).get("machine_id"),
                },
                "finding_types": finding_types,
            })
    return {"samples": samples, "counts": {"received": len(samples), "valid": valid, "duplicates": duplicates, "quarantined": quarantined, "findings": finding_count}, "rule_set_id": rules["rule_set_id"], "rule_set_version": rules["version"]}
