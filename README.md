# Beanz Company

Beanz is a local, offline Streamlit application that simulates synthetic Austrian households using the sole **Beanz BaristaMasta Bro** espresso-machine model (`beanz_baristamasta_bro`). It generates coupled extraction physics and sensor telemetry, simulates imperfect transmission, and provides explicit Bronze → Silver → Gold processing, isolated one-shot experiments, layer-specific exports, and read-only lineage.

All people, locations, machines, shots, and findings are synthetic. The physics and diagnostics are for software demonstration only and must not be used to control real equipment. The pump's hard physical maximum is **10 bar**, including controller commands, faults, ripple, and pressure-sensor observations.

The authoritative requirements are in [the version 9 specification](docs/beanz-specification_v9.md).

## Quick start

Python 3.11 or newer is required.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
streamlit run app.py
```

After dependencies are installed, normal operation requires no internet access, external database, paid service, real machine, or Bluetooth connection.

The single navigation control exposes exactly seven top-level views, in this order:

1. **Coffee & Profile Database** — manage the authoritative shared coffee CSV and profile JSON catalogs.
2. **Data Generator** — validate, execute, monitor, inspect, and permanently delete Bronze generation runs.
3. **Silver** — inspect Bronze receipts and generated-shot transmission states, edit/preview versioned rules, and explicitly activate **Process Bronze → Silver** with an optional attempt comment.
4. **Gold** — edit/version aggregation configuration and explicitly activate **Process Silver → Gold** with an optional attempt comment; explore current successful KPIs, maps, findings, shots, dial-in censoring, manifests, and HTML reports.
5. **Lab** — select exactly one database coffee and profile, control potential shot/measurement errors, explicitly simulate one ephemeral shot, evaluate active Silver then Gold rules only in memory, inspect all telemetry/results, and download Lab CSVs. A separate **Save to Bronze as one-shot run** action is optional.
6. **Export** — preview and download selected persisted runs, shots, receipts, layers, and dataset tables as aggregate-statistic, sensor-measurement, or layer-table CSV. Unbuilt layers are reported as unavailable/unbuilt.
7. **Data Flow** — inspect read-only machine/shot/receipt/Bronze/Silver/Gold nodes and edges, including generation run IDs, processing-run IDs, comments, timestamps, and explicit missing/unbuilt/failed states.

Shot details and diagnostics remain in-view workflows. Silver and Gold use persisted data except for Lab's isolated one-shot evaluation. Export and Data Flow never mutate source layers or initiate processing.

## Bronze-only generation and explicit processing

Starter records and configurations are ordinary files, not embedded code catalogs:

- `data/coffee/coffees.csv` — all coffee records, one per row, with optional sibling images.
- `data/profiles/profiles.json` — all current profiles plus immutable `version_history` records.
- `data/rules/silver_rules.json` — validation, normalization, entity resolution, canonical identity, ordering, quality, analysis, and sequence rules.
- `data/rules/gold_rules.json` — source layers, grains, measures, filters, denominators, and sweet-spot settings.
- `data/rules/history/` — immutable prior rule/configuration versions created by edits.

Generate the supplied 100-household, 30-day, 10 Hz Bronze demo with Vienna-weighted geography, independent faults, retries, duplicates, out-of-order arrivals, and missing transmissions:

```bash
beanz --data-root ./data demo
```

Generation writes only run metadata, append-only Bronze receipts, and the Bronze `generated_shots` registry. The registry records each generated shot's received/missing transmission state so Data Flow can show omissions without reconstructing them. Generation never invokes Silver or Gold. Page loads, run selection, rule/configuration saves, Lab simulation, and Lab CSV downloads also never invoke persisted layer processing.

Silver curation uses received Bronze receipts only; it never fills missing shots from the registry. Gold uses the current successful Silver build and only explicitly selected optional Bronze inputs. Each button activation creates a globally unique UUID `processing_run_id`, even when validation or execution fails.

Useful CLI commands:

```bash
beanz --data-root ./data validate
beanz --data-root ./data list-runs
beanz --data-root ./data report --run-id <run-id> --output /tmp/beanz-report.html
beanz --config ./my-config.json --data-root ./data generate --name "Custom run"
```

Global options precede the subcommand. Report filters accept a `DashboardFilters` JSON object through `--filters`. Persisted layer processing is intentionally performed through the explicit Silver and Gold view buttons, not a generation/rebuild CLI command.

## Attempt provenance and current output

Each run separates:

- **Current successful layer:** the build ID, processing-run ID, status, and datasets currently available for analytics/export.
- **Latest attempt:** the most recent explicit activation, including its UUID, nullable `user_comment`, start/end UTC, source/rule/configuration identities and hashes, counts, errors, and `completed`, `partial`, `failed`, or `aborted` status.

Immutable attempt records are stored at:

```text
data/runs/<run_id>/manifests/silver_builds/<processing_run_id>.json
data/runs/<run_id>/manifests/gold_builds/<processing_run_id>.json
```

Deterministic output manifests remain separate under `manifests/silver/` and `manifests/gold/`. Repeating identical inputs and configuration reproduces dataset content and the deterministic build ID, but every explicit activation receives a new attempt UUID and immutable record. A failed or aborted rebuild restores the prior derived destination state and current pointer while retaining its own failed/aborted attempt record. Bronze inputs are never mutated by processing.

## Configuration

- `config/default.json` centralizes editable machine bounds, validation limits, geography, synthetic behavior, physics, faults, sensor AR(1) channels, transmission, profile defaults, and detector defaults.
- `config/demo.json` overrides the default for the acceptance demo.
- `data/rules/*.json` is authoritative for Silver curation/analysis and Gold aggregation behavior.
- `BEANZ_CONFIG` selects another JSON override for Streamlit.
- `BEANZ_DATA_ROOT` selects another catalog/rule/run directory; it defaults to `./data` in the project.

Generation is blocked until configuration and every selected catalog record pass validation. Each run persists its effective configuration and exact coffee/profile-version snapshots. Rule edits create new versions without processing data; attempts snapshot the exact active rule content or configuration and source lineage.

## Lab and Data Flow

Lab uses the same shot-input construction, physical engine, sensor configuration, seeded AR(1) noise, and 10-bar invariants as Data Generator. **Potential error controls** offer configured probabilities, no errors, or exactly selected errors. The latter two modes override configured probabilities and forced-fault settings; changing a control does not simulate until **Simulate Shot** is activated. Transmission failure remains a Data Generator control because Lab has no transmission step.

Lab simulation and both CSV modes create no run or layer records by default. CSV rows use `layer=lab` with Lab run/shot IDs plus `fault_mode` and `selected_faults_json`; optional Bronze-save metadata retains the same control. Multi-shot and group-context outputs are marked unavailable rather than zero. Random fault outcomes and other ground truth appear only in the explicit diagnostics expander.

Data Flow reads persisted generated-shot registry rows, receipts, current curated source-receipt links, deterministic builds, and immutable attempt manifests. It creates no placeholder receipts, missing-shot curation, processing links, or layer outputs. Filters and refreshes are read-only.

## Verification

```bash
pytest
python -m compileall -q beanz app.py
pip check
```

The suite covers shared catalogs, profile/rule version history, the 10-bar cap, coupled physics, faults, AR(1) noise, reproducibility, Bronze-only generation, missing-shot registry facts, explicit/idempotent processing, immutable failed/aborted attempts and rollback, unbuilt exports, optional-Bronze Gold builds, ephemeral Lab simulation/CSVs/save behavior, all Lab potential-error modes and their provenance, read-only Data Flow lineage, layer-aware exports, and seven-view Streamlit smoke tests.

## Documentation

- [Version 9 specification](docs/beanz-specification_v9.md)
- [Version 8 specification (previous)](docs/beanz-specification_v8.md)
- [Architecture and extension points](docs/architecture.md)
- [Physics and fault semantics](docs/physics.md)
- [Shared catalog and profile contracts](docs/catalogs.md)
- [Parquet data dictionary](docs/data_dictionary.md)
- [Silver/Gold rules, detectors, and manifests](docs/detectors.md)
