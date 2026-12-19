# Architecture and extension points

## Processing flow

1. `beanz.catalog` reads and atomically updates the shared `coffee/coffees.csv` and `profiles/profiles.json` catalogs, including embedded profile version history and separate photos.
2. `beanz.generation` creates seeded households, users, and one Beanz BaristaMasta Bro per household. Each shot payload carries its shot, telemetry, diagnostics, and the household/user/machine/assignment evidence needed for later curation.
3. `beanz.physics` integrates each shot at a fixed timestep no greater than 10 ms, with physical pressure, commands, ripple, and sensor observations capped at 10 bar. Telemetry and diagnostic sampling are independent of the solver. `build_shot_inputs` is shared by generation and Lab.
4. `beanz.transmission` creates bounded batches of append-only Bronze receipts, including retries, duplicates, reordering, omissions, and optional malformed payloads. Generation also writes a Bronze `generated_shots` registry entry for every payload, with final `received` or `missing` status and payload hash.
5. Generation finishes at the Bronze stage. It does not call Silver or Gold, and no page load, run selection, or rule save calls them either.
6. `beanz.processing` implements explicit Silver/Gold activations. It allocates a globally unique attempt UUID before work, snapshots source and rule/configuration identities and hashes, backs up derived destination state, and writes one immutable attempt manifest. Failures and aborts restore the previous current successful output while retaining the attempt record.
7. `beanz.curation` and `beanz.silver` stream received Bronze receipts through the active Silver rules during **Process Bronze → Silver**. They validate, normalize, resolve entities only from received evidence, deduplicate canonical shots, order telemetry, apply quality flags, quarantine invalid records, and build Silver findings and dial-in sequences. The generated-shot registry is never used to recreate missing transmissions.
8. `beanz.gold` builds configurable Parquet aggregates during **Process Silver → Gold**, using the current successful Silver build and, only when explicitly selected, Bronze receipt metrics. Silver processing does not automatically trigger Gold.
9. `beanz.manifests` hashes exact rule content and input files, assigns deterministic output build IDs, and retains input/output lineage, schema versions, counts, and status. Attempt manifests under `silver_builds/` and `gold_builds/` are separate from these deterministic output manifests.
10. `beanz.lab` simulates exactly one shot on explicit activation and evaluates active Silver then Gold rules against only that in-memory result. Its potential-error controls support configured probabilities, no faults, or exactly selected faults, with the control retained in result/CSV/Bronze-save provenance. It does not instantiate run storage unless the separate Bronze save action is activated. Multi-shot/group-context outputs are explicitly unavailable.
11. `beanz.dataflow` reads persisted registry, receipt, curated-lineage, build, and attempt records to produce nodes and edges. It has no processing path and creates no inferred links.
12. `beanz.exports`, `beanz.reports`, and `beanz.visualization` read persisted layers without mutating them. Export retains layer/run/shot/receipt/aggregate-grain provenance and rejects unavailable/unbuilt layers explicitly.

## Modules

| Module | Responsibility |
|---|---|
| `config.py` | Editable JSON loading, effective physics, field validation, and the fixed 10-bar contract |
| `catalog.py` | Shared CSV/JSON/photo persistence and embedded profile version history |
| `profiles.py` | Shared profile schema, targets, ramps, and ending-condition semantics |
| `physics.py` | Coupled hydraulic/thermal/extraction state, faults, sampling, AR(1) observations |
| `generation.py` | Deterministic fleet, behavior, payloads, shared shot inputs, Bronze registry, and run orchestration |
| `transmission.py` | Scoped batch delivery behavior, raw receipts, and explicit missing-shot IDs |
| `rules.py` | Silver/Gold rule validation, atomic edits, and immutable version history |
| `schemas.py` | Versioned PyArrow schemas and dataset-layer mapping |
| `storage.py` | Bounded Parquet batches, atomic run metadata/deletion, DuckDB views; construction itself is read-only |
| `processing.py` | Explicit attempt UUIDs/comments, immutable provenance, current/latest pointers, backup and rollback |
| `curation.py` | Rule-driven payload validation, entity resolution, deduplication, and Silver dataset construction |
| `silver.py` | Silver findings, sequence identification, deterministic manifests, and bounded read-only previews |
| `gold.py` | Configurable aggregates, optional Bronze metrics, sweet-spot summaries, and deterministic manifests |
| `manifests.py` | Configuration/source hashes, deterministic build IDs, and immutable output lineage |
| `lab.py` | Ephemeral one-shot simulation, configurable potential-error injection and provenance, in-memory Silver/Gold evaluation, Lab CSVs, optional explicit Bronze save |
| `dataflow.py` | Read-only persisted lineage nodes, edges, and attempt provenance |
| `detectors.py` | Versioned detector interface and standardized findings |
| `analytics.py` | Composed shot filters, KPIs, maps, and drill-down queries |
| `exports.py` | Layer-aware aggregate, sensor, and selected-table CSV exports with availability checks |
| `reports.py` | Self-contained print-friendly HTML |
| `visualization.py` | Offline Plotly profile, shot, trend, comparison, and Austria map figures |
| `ui/` | Exactly seven top-level Streamlit views and their detail states |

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
    bronze/{receipts,generated_shots}/part-*.parquet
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
    manifests/
      silver/<build_id>.json
      gold/<build_id>.json
      silver_builds/<processing_run_id>.json
      gold_builds/<processing_run_id>.json
```

DuckDB relations register Parquet files directly. Empty datasets receive schema-valid empty views. Telemetry is partitioned by shot date and written in bounded files. Silver entity resolution and canonical shot creation use only received payloads; generation does not write Silver entities directly.

`run.json` stores independent `processing.<layer>.current_*` and `latest_*` pointers. Current pointers identify successful output available to analytics/export. Latest pointers identify the most recent attempt even when it failed or was aborted. Data Flow reads both without changing them.

## Extension points

- Implement `detectors.Detector` with `detector_id`, `version`, `analysis_method`, and `detect(curated_shots)`. Return standardized `Finding` objects. Future tabular or time-series foundation-model analyzers can use the same finding schema without changing Bronze/Silver; `analysis_method` distinguishes model output from `rule_based` output.
- Add versioned Silver rules for new validation, normalization, resolution, quality, analysis, or sequence behavior. Required identity, ordering, and ground-truth exclusions remain validated invariants. Saving a rule does not process a layer.
- Add Gold grains/measures in `gold.py` and the shared validator, then expose them through `gold_rules.json`. Optional Bronze inputs must be explicit in `source_layers` and the resulting attempt/output manifests.
- Add optional physical parameters through `config/default.json` and versioned schemas. The Beanz BaristaMasta Bro hard 10-bar maximum cannot be overridden.
- Extend Lab's in-memory evaluation without calling persisted build services. Extend Data Flow only from stable persisted identifiers and lineage; never synthesize a missing edge.

## Run consistency and deletion

Generation statuses are `configured`, `running`, `completed`, and `failed`. Silver/Gold attempt statuses are `completed`, `partial`, `failed`, and `aborted`; a partial attempt is successful output with unresolved expected deliveries or quarantined records, not a fully complete valid dataset. Current successful status remains separate from latest-attempt status.

Explicit processing resets only derived destination datasets and restores them from backup if the attempt fails or is aborted. Repeated identical inputs/configuration do not duplicate records or mutate Bronze/Silver sources. Every activation has a new attempt UUID even when the deterministic output build ID is unchanged.

Deletion renames the entire run directory to a private temporary sibling and then removes it, including Bronze, Silver, Gold, diagnostics, quarantine, registry data, and every manifest. Cancelling the UI confirmation performs no operation.
