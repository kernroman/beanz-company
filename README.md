# Beanz Company

Beanz is a local, offline Streamlit application that simulates synthetic Austrian households using the sole **Beans Model T** espresso-machine model (`beans_model_t`). It generates coupled extraction physics and sensor telemetry, simulates imperfect transmission, curates Parquet data with DuckDB, and provides business analytics, shot investigation, dial-in analysis, CSV exports, and static HTML reports.

All people, locations, machines, shots, and findings are synthetic. The physics and diagnostics are for software demonstration only and must not be used to control real equipment.

## Quick start

Python 3.11 or newer is required.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
streamlit run app.py
```

After dependencies are installed, normal operation requires no internet access, external database, paid service, real machine, or Bluetooth connection.

The application has exactly three top-level views, in this order:

1. **Coffee & Profile Database** — create, browse, visualize, and edit the authoritative coffee and profile catalogs.
2. **Data Generator** — validate, execute, monitor, rebuild, and permanently delete simulation runs.
3. **Analysis** — filter persisted runs, inspect KPIs/maps/findings/shots, reveal diagnostics explicitly, analyze dial-in sequences, export CSV, and generate HTML reports.

Shot details and diagnostics are detail states within Analysis, not additional top-level pages.

## Starter catalogs and demo

Starter records are ordinary files, not embedded code catalogs:

- `data/coffee/*.csv` — one coffee per UTF-8 CSV, with optional sibling images.
- `data/profiles/*.json` — Fixed 9 Bar and Flow Pre-infusion with Declining Pressure.
- `data/profiles/versions/` — immutable prior profile versions created by edits.

Generate the supplied 100-household, 30-day, 10 Hz demo with Vienna-weighted geography, independent faults, retries, duplicates, out-of-order arrivals, and missing transmissions:

```bash
beanz --data-root ./data demo
```

The demo is computationally larger than the automated smoke fixture. Generation writes bounded batches and does not wait in real time. Run metadata is stored under `data/runs/<run_id>/`.

Useful CLI commands:

```bash
beanz --data-root ./data validate
beanz --data-root ./data list-runs
beanz --data-root ./data rebuild --run-id <run-id>
beanz --data-root ./data report --run-id <run-id> --output /tmp/beanz-report.html
beanz --config ./my-config.json --data-root ./data generate --name "Custom run"
```

Global options precede the subcommand. Report filters accept a `DashboardFilters` JSON object through `--filters`.

## Configuration

- `config/default.json` centralizes editable machine bounds, validation limits, geography, synthetic behavior, physics, faults, sensor AR(1) channels, transmission, profile defaults, and analytics thresholds.
- `config/demo.json` overrides the default for the acceptance demo.
- `BEANZ_CONFIG` selects another JSON override for Streamlit.
- `BEANZ_DATA_ROOT` selects another catalog/run directory; it defaults to `./data` in the project.

Generation is blocked until configuration and every selected catalog record pass validation. Each run persists its effective configuration and exact coffee/profile-version snapshots.

## Verification

```bash
pytest
```

The suite covers profile and catalog validation, atomic version history, Darcy/flow behavior, coupled physics, phase endings, faults, AR(1) noise, reproducibility, transmission deduplication, missing data, idempotent curation, analytics, CSV exports, reports, generation-to-dashboard flow, and Streamlit navigation smoke tests.

## Documentation

- [Architecture and extension points](docs/architecture.md)
- [Physics and fault semantics](docs/physics.md)
- [Catalog and profile contracts](docs/catalogs.md)
- [Parquet data dictionary](docs/data_dictionary.md)
- [Detector and dial-in rules](docs/detectors.md)
