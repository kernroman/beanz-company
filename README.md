# Beanz Company

Beanz is a local, offline Streamlit application that simulates synthetic Austrian households using the sole **Beans Model T** espresso-machine model (`beans_model_t`). It generates coupled extraction physics and sensor telemetry, simulates imperfect transmission, curates Parquet data with DuckDB, and provides layer-specific curation, business analytics, shot investigation, dial-in analysis, and provenance-preserving exports.

All people, locations, machines, shots, and findings are synthetic. The physics and diagnostics are for software demonstration only and must not be used to control real equipment. The pump's hard physical maximum is **10 bar**, including controller commands, faults, ripple, and pressure-sensor observations.

## Quick start

Python 3.11 or newer is required.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
streamlit run app.py
```

After dependencies are installed, normal operation requires no internet access, external database, paid service, real machine, or Bluetooth connection.

The single navigation control exposes exactly five top-level views, in this order:

1. **Coffee & Profile Database** — manage the authoritative shared coffee CSV and profile JSON catalogs.
2. **Data Generator** — validate, execute, monitor, rebuild, and permanently delete simulation runs.
3. **Silver** — inspect bronze receipts/quarantine, edit and preview versioned curation/analysis rules, and build curated entities, shots, telemetry, findings, and sequences from received bronze only.
4. **Gold** — build configurable business aggregates from Silver and explicitly selected optional Bronze inputs; explore KPIs, maps, findings, shots, dial-in censoring, manifests, and HTML reports.
5. **Export** — preview and download selected runs, shots, receipts, layers, and dataset tables as aggregate-statistic, sensor-measurement, or layer-table CSV.

Shot details and diagnostics remain in-view workflows. Silver and Gold use persisted data, and Export never mutates source layers.

## Shared catalogs, rules, and demo

Starter records and configurations are ordinary files, not embedded code catalogs:

- `data/coffee/coffees.csv` — all coffee records, one per row, with optional sibling images.
- `data/profiles/profiles.json` — all current profiles plus immutable `version_history` records.
- `data/rules/silver_rules.json` — validation, normalization, entity resolution, canonical identity, ordering, quality, analysis, and sequence rules.
- `data/rules/gold_rules.json` — source layers, grains, measures, filters, denominators, and sweet-spot settings.
- `data/rules/history/` — immutable prior rule/configuration versions created by edits.

Generate the supplied 100-household, 30-day, 10 Hz demo with Vienna-weighted geography, independent faults, retries, duplicates, out-of-order arrivals, and missing transmissions:

```bash
beanz --data-root ./data demo
```

Generation writes bounded bronze batches and invokes the default Silver and Gold builds. The Silver and Gold views can subsequently preview, version, and rebuild those layers independently. Every build writes a manifest under `data/runs/<run_id>/manifests/` with exact configuration content, configuration/source hashes, schema versions, counts, status, and output lineage.

Useful CLI commands:

```bash
beanz --data-root ./data validate
beanz --data-root ./data list-runs
beanz --data-root ./data rebuild --run-id <run-id>
beanz --data-root ./data report --run-id <run-id> --output /tmp/beanz-report.html
beanz --config ./my-config.json --data-root ./data generate --name "Custom run"
```

Global options precede the subcommand. Report filters accept a `DashboardFilters` JSON object through `--filters`. Rule editing and layer-specific builds are available in the Silver and Gold views.

## Configuration

- `config/default.json` centralizes editable machine bounds, validation limits, geography, synthetic behavior, physics, faults, sensor AR(1) channels, transmission, profile defaults, and legacy detector defaults.
- `config/demo.json` overrides the default for the acceptance demo.
- `data/rules/*.json` is authoritative for Silver curation/analysis and Gold aggregation behavior.
- `BEANZ_CONFIG` selects another JSON override for Streamlit.
- `BEANZ_DATA_ROOT` selects another catalog/rule/run directory; it defaults to `./data` in the project.

Generation is blocked until configuration and every selected catalog record pass validation. Each run persists its effective configuration and exact coffee/profile-version snapshots. Rule edits create new versions; builds retain the exact rule content and source lineage rather than rewriting prior manifests.

## Verification

```bash
pytest
```

The suite covers shared catalogs, profile/rule version history, the 10-bar cap, Darcy/flow behavior, coupled physics, phase endings, faults, AR(1) noise, reproducibility, transmission deduplication, missing data, idempotent curation, rule previews, source manifests, optional-bronze Gold builds, layer-aware exports, and persisted-run Streamlit smoke tests.

## Documentation

- [Architecture and extension points](docs/architecture.md)
- [Physics and fault semantics](docs/physics.md)
- [Shared catalog and profile contracts](docs/catalogs.md)
- [Parquet data dictionary](docs/data_dictionary.md)
- [Silver/Gold rules, detectors, and manifests](docs/detectors.md)
