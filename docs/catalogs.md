# Catalog and profile contracts

## Coffee records

Each `data/coffee/<coffee_id>.csv` file is UTF-8, RFC 4180-compatible, and contains exactly one header and one data row. Columns are fixed in this order:

```text
coffee_id, roaster_name, coffee_name, roast_degree, roast_scale, origin,
photo_filename, coffee_bulk_density_g_ml, soluble_mass_fraction,
created_at_utc, updated_at_utc
```

IDs match the filename and use lowercase UUIDs or safe canonical identifiers. Required text fields must be nonempty. `named_v1` supports `light`, `light-medium`, `medium`, `medium-dark`, and `dark`; numeric scales use bounded decimal values. Origin is free text. Density must be positive and soluble fraction must be in `[0,1]`. Missing optional physical values use the editable physics defaults, never a fallback coffee catalog.

Photos are separate sibling files named `<coffee_id>.<jpg|jpeg|png|webp>`. Uploads are size-checked, decoded with Pillow, and checked for extension/content agreement. `photo_filename` contains only the basename. Metadata updates preserve the stable coffee ID. Writes use temporary siblings and atomic replacement; malformed records are reported without substituting in-code data.

## Profile records

Each `data/profiles/<profile_id>.json` document contains schema version, stable ID, version, name, description, origin, derivation source, UTC timestamps, `machine_model_id: beans_model_t`, 1–6 ordered phases, and shot-level ending conditions.

Every phase has a unique safe ID, contiguous sequence, `pressure` or `flow` control mode, 80–100 °C setpoint, applicable start/end targets, and at least one ending condition. Pressure targets are limited to 0–12 bar and flow targets to 0–10 mL/s. Conditions support elapsed time, pressure, and beverage weight with `>=`, `<=`, `>`, and `<` operators. Phase durations are positive and at most 120 seconds; shot duration is bounded by the editable safety limit.

Automatic creation uses the editable `profile_defaults` configuration. Derivation deep-copies a valid source, assigns a new ID, and records the exact source ID/version without modifying the source.

Editing validates the complete new document, writes the current version to `profiles/versions/<profile_id>_v<version>.json`, and increments the current version. Historical files are immutable. Generation snapshots every selectable coffee and exact profile version into `run.json`, and curation rejects unresolved references.

The generator reads current catalog files on each load. Empty or invalid catalogs produce actionable empty/error states and block generation; application code contains no coffee or profile catalog fallback.
