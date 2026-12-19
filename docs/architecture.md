# Architecture and extension points

## Processing flow

1. `beanz.catalog` reads and atomically writes the authoritative per-record coffee/profile catalogs.
2. `beanz.generation` creates seeded households, users, and one Beans Model T per household. Every user receives one or more database-resolved profile versions.
3. `beanz.physics` integrates each shot at a fixed timestep no greater than 10 ms. Telemetry sampling and diagnostic sampling are independent of the solver.
4. `beanz.transmission` creates bounded batches of append-only bronze receipts, including retries, duplicates, reordering, omissions, and optional malformed payloads.
5. `beanz.curation` streams receipts, validates them against run-time catalog snapshots, quarantines invalid records, deduplicates `(run_id, shot_event_id)`, sorts telemetry, and writes silver plus separate diagnostics.
6. `beanz.detectors` and `beanz.analytics` build idempotent gold findings, aggregates, profile popularity, and dial-in sequences from silver data only.
7. `beanz.exports`, `beanz.reports`, and `beanz.visualization` operate on persisted completed or partial runs. No analytical query mutates bronze or silver.

## Modules

| Module | Responsibility |
|---|---|
| `config.py` | Editable JSON loading, deep overrides, effective physics, field-specific validation |
| `catalog.py` | Safe per-record CSV/JSON/photo persistence and profile version history |
| `profiles.py` | Shared profile schema, targets, ramps, and ending-condition semantics |
| `physics.py` | Coupled hydraulic/thermal/extraction state, faults, sampling, AR(1) observations |
| `generation.py` | Deterministic fleet, behavior, shots, forced faults, and run orchestration |
| `transmission.py` | Scoped batch delivery behavior and raw receipt creation |
| `schemas.py` | Versioned PyArrow schemas and dataset-layer mapping |
| `storage.py` | Bounded Parquet batches, atomic run metadata/deletion, DuckDB views |
| `curation.py` | Payload validation, quarantine, deduplication, silver/diagnostic writes |
| `detectors.py` | Versioned detector interface and standardized findings |
| `analytics.py` | Composed filters, KPIs, maps, drill-down, gold aggregates, dial-in sequences |
| `exports.py` | Filter-scoped aggregate and time-series CSV |
| `reports.py` | Self-contained print-friendly HTML |
| `visualization.py` | Offline Plotly profile, shot, trend, comparison, and Austria map figures |
| `ui/` | The exactly three top-level Streamlit views and their detail states |

## Storage layout

```text
<data_root>/
  coffee/
  profiles/
  runs/<run_id>/
    run.json
    bronze/receipts/part-*.parquet
    quarantine/quarantine/part-*.parquet
    silver/{households,users,machines,user_profile_assignments,shots}/
    silver/telemetry/shot_date=<date>/part-*.parquet
    diagnostics/{ground_truth,latent_telemetry}/
    gold/{findings,daily_aggregates,profile_popularity,dial_in_sequences}/
```

DuckDB relations register the Parquet files directly. Empty datasets receive schema-valid empty views. Telemetry is partitioned by shot date and written in bounded files; curation never requires the full telemetry dataset in memory.

## Extension points

- Implement `detectors.Detector` with `detector_id`, `version`, `analysis_method`, and `detect(curated_shots)`. Return standardized `Finding` objects. Future tabular or time-series foundation-model analyzers can use the same finding schema without changing bronze/silver; `analysis_method` distinguishes model output from `rule_based` output.
- Add detectors to `build_gold` without changing source datasets. Findings remain reproducible and carry evidence and detector versions.
- Add optional physical parameters through `config/default.json` and the relevant versioned schema. Incompatible schema versions fail explicitly rather than being silently reinterpreted.
- Add profile control modes or ending conditions in `profiles.py`, then update the shared validator, solver, preview, and editable JSON schema documentation together.

## Run consistency and deletion

Statuses are `configured`, `running`, `completed`, `failed`, and `partial`. Exceptions mark a run failed and persist the error. A partial run has unresolved expected deliveries or quarantined records and is never represented as a fully complete valid run. Rebuilding resets derived silver/gold datasets before streaming the same bronze receipts, so repetitions do not duplicate records.

Deletion renames the run directory to a private temporary sibling and then removes it. Confirmed deletion therefore removes the complete run from the visible namespace before recursive cleanup; cancelling the UI confirmation performs no operation.
