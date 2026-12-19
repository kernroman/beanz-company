# Architecture and extension points

## Processing flow

1. `beanz.catalog` reads and atomically updates the shared `coffee/coffees.csv` and `profiles/profiles.json` catalogs, including embedded profile version history and separate photos.
2. `beanz.generation` creates seeded households, users, and one Beans Model T per household. Each shot payload carries its shot, telemetry, diagnostics, and the household/user/machine/assignment evidence needed for later curation.
3. `beanz.physics` integrates each shot at a fixed timestep no greater than 10 ms, with physical pressure, commands, ripple, and sensor observations capped at 10 bar. Telemetry and diagnostic sampling are independent of the solver.
4. `beanz.transmission` creates bounded batches of append-only bronze receipts, including retries, duplicates, reordering, omissions, and optional malformed payloads.
5. `beanz.rules` validates and versions editable Silver/Gold JSON configurations. Atomic updates preserve immutable history.
6. `beanz.curation` and `beanz.silver` stream bronze receipts through the active Silver rules. They validate, normalize, resolve entities only from received evidence, deduplicate canonical shots, order telemetry, apply quality flags, quarantine invalid records, and build Silver findings and dial-in sequences. Missing transmissions are never recreated.
7. `beanz.gold` builds configurable Parquet aggregates from Silver and, only when explicitly selected, Bronze receipt metrics. Gold computes sweet-spot attempts and censoring from Silver sequences under its own versioned configuration.
8. `beanz.manifests` hashes exact rule content and input files, assigns deterministic build IDs, and retains input/output lineage, schema versions, counts, and status. Changing rules or inputs creates a new build ID without rewriting prior manifests.
9. `beanz.exports`, `beanz.reports`, and `beanz.visualization` read persisted layers without mutating them. Export retains layer/run/shot/receipt/aggregate-grain provenance.

## Modules

| Module | Responsibility |
|---|---|
| `config.py` | Editable JSON loading, effective physics, field validation, and the fixed 10-bar contract |
| `catalog.py` | Shared CSV/JSON/photo persistence and embedded profile version history |
| `profiles.py` | Shared profile schema, targets, ramps, and ending-condition semantics |
| `physics.py` | Coupled hydraulic/thermal/extraction state, faults, sampling, AR(1) observations |
| `generation.py` | Deterministic fleet, behavior, payloads, forced faults, and run orchestration |
| `transmission.py` | Scoped batch delivery behavior and raw receipt creation |
| `rules.py` | Silver/Gold rule validation, atomic edits, and immutable version history |
| `schemas.py` | Versioned PyArrow schemas and dataset-layer mapping |
| `storage.py` | Bounded Parquet batches, atomic run metadata/deletion, DuckDB views |
| `curation.py` | Rule-driven payload validation, entity resolution, deduplication, and silver writes |
| `silver.py` | Silver findings, sequence identification, manifests, and bounded read-only previews |
| `gold.py` | Configurable aggregates, optional bronze metrics, sweet-spot summaries, and manifests |
| `manifests.py` | Configuration/source hashes, deterministic build IDs, and immutable lineage |
| `detectors.py` | Versioned detector interface and standardized findings |
| `analytics.py` | Composed shot filters, KPIs, maps, and drill-down queries |
| `exports.py` | Layer-aware aggregate, sensor, and selected-table CSV exports |
| `reports.py` | Self-contained print-friendly HTML |
| `visualization.py` | Offline Plotly profile, shot, trend, comparison, and Austria map figures |
| `ui/` | The exactly five top-level Streamlit views and their detail states |

## Storage layout

```text
<data_root>/
  coffee/coffees.csv
  coffee/<coffee_id>.<image-extension>
  profiles/profiles.json
  rules/
    silver_rules.json
    gold_rules.json
    history/
  runs/<run_id>/
    run.json
    bronze/receipts/part-*.parquet
    quarantine/quarantine/part-*.parquet
    silver/
      {households,users,machines,user_profile_assignments}/
      shots/
      telemetry/shot_date=<date>/part-*.parquet
      findings/
      dial_in_sequences/
    diagnostics/{ground_truth,latent_telemetry}/
    gold/
      gold_aggregates/
      dial_in_summary/
    manifests/{silver,gold}/<build_id>.json
```

DuckDB relations register Parquet files directly. Empty datasets receive schema-valid empty views. Telemetry is partitioned by shot date and written in bounded files. Silver entity resolution and canonical shot creation use only received payloads; generation does not write silver entities directly.

## Extension points

- Implement `detectors.Detector` with `detector_id`, `version`, `analysis_method`, and `detect(curated_shots)`. Return standardized `Finding` objects. Future tabular or time-series foundation-model analyzers can use the same finding schema without changing bronze/silver; `analysis_method` distinguishes model output from `rule_based` output.
- Add versioned Silver rules for new validation, normalization, resolution, quality, analysis, or sequence behavior. Required identity, ordering, and ground-truth exclusions remain validated invariants.
- Add Gold grains/measures in `gold.py` and the shared validator, then expose them through `gold_rules.json`. Optional Bronze inputs must be explicit in `source_layers` and the resulting manifest.
- Add optional physical parameters through `config/default.json` and versioned schemas. The Beans Model T hard 10-bar maximum cannot be overridden.

## Run consistency and deletion

Statuses are `configured`, `running`, `completed`, `failed`, and `partial`. Exceptions mark a run failed and persist the error. A partial run has unresolved expected deliveries or quarantined records and is never represented as a fully complete valid run. Rebuilds use exact manifest configurations and reset only derived destination datasets, so repeated builds do not duplicate records or mutate bronze/silver sources.

Deletion renames the entire run directory to a private temporary sibling and then removes it, including bronze, silver, gold, diagnostics, quarantine, and every manifest. Cancelling the UI confirmation performs no operation.
