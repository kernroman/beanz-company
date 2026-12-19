# Parquet data dictionary

All datasets carry `schema_version` (current version `1`). Parquet files use Zstandard compression. Null numeric measurements remain null and export as empty CSV fields. Timestamps are ISO 8601 UTC strings. Stable synthetic IDs are used instead of real personal data.

## Silver entities

| Dataset | Grain | Essential fields |
|---|---|---|
| `households` | One row per household | `household_id`, `household_size`, `city`, `region`, synthetic `latitude`/`longitude` |
| `users` | One row per synthetic user | `user_id`, `household_id`, `synthetic_name`, `experience`, activity preferences, preferred coffee, custom-profile affinity |
| `machines` | One row per household machine | `machine_id`, `household_id`, fixed `machine_model_id`/`machine_model_name`, installation date, health state and pump/sensor health |
| `user_profile_assignments` | One row per user/profile assignment | `user_id`, exact `profile_id`/`profile_version`, name, origin, selection weight |
| `shots` | Unique `(run_id, shot_event_id)` | Timestamp/date, household/user/machine, fixed model, exact profile version, coffee snapshot, outcome, duration, dose/grind/target, final observed beverage and ratio, observable aggregate telemetry metrics, quality flags |
| `telemetry` | One row per shot sample | Run/shot keys, `shot_date`, `sample_index`, timestamp, elapsed time, phase/sequence/control mode, applicable targets, pressure bar, flow mL/s, temperature °C, beverage weight g, quality flags |

Telemetry is partitioned by `shot_date`. Shot identity is unique on `(run_id, shot_event_id)`; `shot_id` is the export-friendly alias of `shot_event_id`.

## Bronze and quarantine

| Dataset | Grain | Essential fields |
|---|---|---|
| `receipts` | One row per delivery attempt | `receipt_id`, run/shot keys, `batch_id`, `arrival_sequence`, deterministic receipt timestamp, retry number, unchanged JSON payload |
| `quarantine` | One row per invalid receipt | Receipt/run/shot keys, field-specific reason, original payload, processing timestamp |

Raw receipts are append-only within a run. Duplicate and retry deliveries remain visible. Quarantine is derived during curation and can be rebuilt without altering raw receipts.

## Separate diagnostics

| Dataset | Grain | Essential fields |
|---|---|---|
| `ground_truth` | One row per curated shot | Injected faults, original/effective preparation inputs, fill/headspace, soluble and extracted mass, EY, physical beverage/water balance, final latent state/resistance terms, channel events, solver and sampling rates |
| `latent_telemetry` | One row per diagnostic sample | True pressure/flow/temperature/weight, extracted solids, saturation, resistance terms, channel state, water balance |

Diagnostics are not joined into default business analytics. They are returned only by an explicit shot-diagnostic option.

## Gold

| Dataset | Grain | Essential fields |
|---|---|---|
| `findings` | One row per shot/rule result | Deterministic finding ID, run/shot/entity, detector ID/version/method, issue, category, severity, score, evidence JSON, recommendation |
| `daily_aggregates` | Date/region/city/profile/coffee | Shot count, active users/machines, beverage mass, mean duration, outcome counts, detector version |
| `profile_popularity` | Exact profile version | Shot count, active users, origin/classification, detector version |
| `dial_in_sequences` | One temporally adjacent user sequence | Sequence ID, user, start/end, ordered shot IDs, shot count, sweet-spot result, attempts, censoring, detector version |

Every gold row is derived from silver data and records the analytics/detector version. Rebuilding uses the same editable analytics configuration and deterministic identities.

## CSV contracts

Aggregate CSV has one row per selected run or `(run_id, shot_id)`. Headers combine statistic and unit-bearing measure, such as `mean_pressure_bar`, `min_flow_ml_s`, `max_temperature_c`, and `sum_beverage_weight_g`. Pressure/flow/temperature statistics use telemetry samples; beverage weight and duration use shot-level values. `sum` is accepted only for beverage weight and shot duration.

Time-series CSV columns are:

```text
run_id, shot_id, sample_index, elapsed_time_s, phase_id, control_mode,
pressure_bar, flow_ml_s, temperature_c, beverage_weight_g, timestamp_utc,
pressure_target_bar, flow_target_ml_s
```

Both modes use UTF-8, RFC 4180 quoting, comma delimiters, period decimals, no thousands separators, and six fractional digits for numeric values. Missing measurements are empty and never imputed.
