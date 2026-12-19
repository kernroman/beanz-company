# Shared catalog and profile contracts

## Shared coffee CSV

`data/coffee/coffees.csv` is the sole authoritative coffee catalog. It is UTF-8, RFC 4180-compatible, and contains one header plus one row per coffee. Columns are fixed in this order:

```text
coffee_id, roaster_name, coffee_name, roast_degree, roast_scale, origin,
photo_filename, coffee_bulk_density_g_ml, soluble_mass_fraction,
created_at_utc, updated_at_utc
```

IDs are stable lowercase UUIDs or safe canonical identifiers and are unique within the shared file; they are not filenames. Required text fields must be nonempty. `named_v1` supports `light`, `light-medium`, `medium`, `medium-dark`, and `dark`; numeric scales use bounded decimal values. Origin is free text. Density must be positive and soluble fraction must be in `[0,1]`. Missing optional physical values use editable physics defaults, never a fallback coffee catalog.

Photos remain separate sibling files named `<coffee_id>.<jpg|jpeg|png|webp>`. Uploads are size-checked, decoded with Pillow, and checked for extension/content agreement. `photo_filename` contains only the basename. Metadata updates preserve the stable coffee ID. Shared-file writes use validated temporary siblings and atomic replacement. Invalid rows are reported while unaffected valid rows remain readable; updates preserve unrelated raw rows rather than silently dropping them.

## Shared profile JSON

`data/profiles/profiles.json` is the sole authoritative profile catalog. Its root contains `schema_version`, a `profiles` array of current records, and a `version_history` array of immutable prior records. Each profile contains its stable ID, version, name, description, origin, derivation source, UTC timestamps, `machine_model_id: beanz_baristamasta_bro`, 1–6 ordered phases, and shot-level ending conditions.

Every phase has a unique safe ID, contiguous sequence, `pressure` or `flow` control mode, 80–100 °C setpoint, applicable start/end targets, and at least one ending condition. Pressure targets and realized physical pressure are limited to **0–10 bar**; values above the hard maximum are rejected. Flow targets are limited to 0–10 mL/s. Conditions support elapsed time, pressure, and beverage weight with `>=`, `<=`, `>`, and `<` operators. Phase durations are positive and at most 120 seconds; shot duration is bounded by the editable safety limit.

Automatic creation uses editable `profile_defaults`. Derivation deep-copies a valid source, assigns a new ID, and records the exact source ID/version without modifying the source.

Editing validates the complete new document, appends the prior current record to `version_history`, increments the current version, and atomically replaces `profiles.json`. Historical records are immutable and remain resolvable by ID/version. Generation snapshots every selectable coffee and exact profile version into `run.json`, and Silver curation rejects unresolved references.

The generator reads the shared files on each load. Empty or invalid catalogs produce actionable empty/error states and block generation; application code contains no coffee or profile catalog fallback.
