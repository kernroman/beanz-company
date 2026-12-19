# Parquet data dictionary

All datasets carry `schema_version` (current version `1`). Parquet files use Zstandard compression. Null numeric measurements remain null and export as empty CSV fields. Timestamps are ISO 8601 UTC strings. Stable synthetic IDs are used instead of real personal data.

## Silver entities

| Dataset | Grain | Essential fields |
|---|---|---|
| `households` | One row per household | `household_id`, `household_size`, `city`, `region`, synthetic `latitude`/`longitude` |
| `users` | One row per synthetic user | `user_id`, `household_id`, `synthetic_name`, `experience`, activity preferences, preferred coffee, custom-profile affinity |
| `machines` | One row per household machine | `machine_id`, `household_id`, fixed `machine_model_id`/`machine_model_name`, installation date, health state and pump/sensor health |
| `user_profile_assignments` | One row per user/profile assignment | `user_id`, exact `profile_id`/`profile_version`, name, origin, selection weight |
| `shots` | Unique `(run_id, shot_event_id)` | Timestamp/date, household/user/machine, fixed model, exact profile version, coffee snapshot, outcome, duration, dose/grind/target, final observed beverage and ratio, observable aggregate telemetry metrics, quality flags, source receipt IDs, Silver rule-set ID/version |
| `telemetry` | One row per shot sample | Run/shot keys, `shot_date`, `sample_index`, timestamp, elapsed time, phase/sequence/control mode, applicable targets, pressure bar, flow mL/s, temperature °C, beverage weight g, quality flags |

Telemetry is partitioned by `shot_date`. Shot identity is unique on `(run_id, shot_event_id)`; `shot_id` is the export-friendly alias of `shot_event_id`. All Silver entities and shots are resolved from received Bronze payload evidence through the active Silver rules; untransmitted users, households, machines, and shots are not fabricated.

## Bronze and quarantine

| Dataset | Grain | Essential fields |
|---|---|---|
| `receipts` | One row per delivery attempt | `receipt_id`, run/shot keys, `batch_id`, `arrival_sequence`, deterministic receipt timestamp, retry number, unchanged JSON payload |
| `generated_shots` | One row per generated shot | Run/shot/machine/user/household/profile/coffee keys, fixed model, `received`/`missing` transmission status, payload SHA-256 |
| `quarantine` | One row per invalid receipt | Receipt/run/shot keys, field-specific reason, original payload, processing timestamp |

Raw receipts and the generated-shot registry are append-only within a run. Duplicate and retry deliveries remain visible. The registry is a persisted generation fact used by Data Flow; it is not a curation source and cannot fill missing receipts. Quarantine is derived only during explicit Silver processing and can be rebuilt without altering raw receipts. Before the first successful Silver build, curated/quarantine/completeness counts are null rather than zero.

## Separate diagnostics

| Dataset | Grain | Essential fields |
|---|---|---|
| `ground_truth` | One row per curated shot | Injected faults, original/effective preparation inputs, fill/headspace, soluble and extracted mass, EY, physical beverage/water balance, final latent state/resistance terms, channel events, solver and sampling rates |
| `latent_telemetry` | One row per diagnostic sample | True pressure/flow/temperature/weight, extracted solids, saturation, resistance terms, channel state, water balance |

Diagnostics are not joined into default business analytics. They are returned only by an explicit shot-diagnostic option.

## Silver analysis and Gold aggregates

| Dataset | Grain | Essential fields |
|---|---|---|
| `findings` (Silver) | One row per shot/rule result | Deterministic finding ID, run/shot/entity, detector ID/version/method, issue, category, severity, score, evidence JSON, recommendation, source layer, rule-set/rule version, source receipt IDs |
| `dial_in_sequences` (Silver) | One temporally adjacent user sequence | Sequence ID, user, start/end, ordered shot IDs, shot count, Silver rule-set ID/version; sweet-spot fields remain null until Gold processing |
| `gold_aggregates` (Gold) | One row per configured run/coffee/profile/user/time/region/household/household-size/machine grain | Dimension keys, shot/activity/beverage/duration/outcome measures, optional Bronze receipt/repeat counts, source layers JSON, configuration ID/version |
| `dial_in_summary` (Gold) | One Silver sequence evaluated under Gold rules | Sequence membership, sweet-spot result, attempts, censoring, source layers JSON, configuration ID/version |
| `daily_aggregates`, `profile_popularity` (Gold legacy) | Optional compatibility datasets | Reserved for older consumers; new builds use `gold_aggregates` |

Gold rows are derived during explicit **Process Silver → Gold** activation from the current successful Silver build and only explicitly selected optional Bronze inputs. Every activation records exact configuration and input/output lineage in an immutable `gold_builds/<processing_run_id>.json` attempt manifest; deterministic output manifests remain under `manifests/gold/`. Repeating the same versioned configuration and inputs preserves dataset content and deterministic identities but creates a new attempt UUID. Failed/aborted attempts are not current successful output.

## CSV contracts

Aggregate CSV includes `layer` and one row per selected run, `(run_id, shot_id)`, or Bronze `(run_id, shot_id, receipt_id)` grain. Headers combine statistic and unit-bearing measure, such as `mean_pressure_bar`, `min_flow_ml_s`, `max_temperature_c`, and `sum_beverage_weight_g`. Pressure/flow/temperature statistics use telemetry samples; beverage weight and duration use shot-level values. `sum` is accepted only for beverage weight and shot duration. Bronze aggregates also carry receipt IDs JSON and receipt count. Persisted Gold exports preserve aggregate values and dimension keys at their declared grain.

Time-series CSV columns are:

```text
layer, run_id, shot_id, receipt_id, sample_index, elapsed_time_s, phase_id,
control_mode, pressure_bar, flow_ml_s, temperature_c, beverage_weight_g,
timestamp_utc, pressure_target_bar, flow_target_ml_s
```

Silver emits curated samples with an empty receipt field. Bronze emits every matching receipt's samples, including duplicates, with the actual receipt ID. Gold does not persist sensor samples, so Gold time-series export is rejected explicitly rather than fabricated. Selected dataset-table exports include `layer` plus the source schema fields and support compatible shot/receipt/date/grain filters.

All modes use UTF-8, RFC 4180 quoting, comma delimiters, period decimals, no thousands separators, and six fractional digits for numeric values. Missing measurements are empty and never imputed. Multi-layer downloads union headers and leave unavailable layer-specific fields empty while retaining explicit layer provenance. Unbuilt layers raise an explicit unavailable/unbuilt error instead of masquerading as empty successful output.

Lab aggregate CSV contains one shot-grain row with `layer=lab`, Lab run/shot IDs, effective seed, available sensor/shot statistics, active Silver/Gold versions, scalar outputs, and explicit unavailable-output metadata. Lab time-series CSV contains one row per sample with the same Lab keys and declared shot-level Silver/Gold context. Both include `fault_mode` and `selected_faults_json`; optional Bronze-save metadata stores the corresponding `lab.fault_control`. Randomly applied faults remain in diagnostic ground truth rather than these ordinary export fields. Both CSVs are generated entirely in memory and do not persist the shot. Multi-shot/group-context values are unavailable, not fabricated zeroes.
