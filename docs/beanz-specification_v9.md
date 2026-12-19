# Beanz Espresso Simulation and Analytics Platform  
## Software Requirements Specification — Version 9.0

### Version 9.0 change summary

- Adds explicit Lab potential-error controls with configured-probability, no-error, and exactly-selected-error modes.
- Requires Lab fault-control provenance in the in-memory result, both Lab CSV modes, and optional Bronze-save metadata.
- Retains all version 8 Bronze-only generation, explicit Silver/Gold processing, ephemeral Lab, Export, and read-only Data Flow requirements.

### 1. Purpose and scope

Beanz is a local Streamlit application that simulates:

1. Synthetic Austrian households and users of the **Beanz BaristaMasta Bro** espresso machine (the sole supported model).
2. Extraction profiles and physically plausible espresso shots.
3. Machine and user faults, sensor measurements, and beverage output.
4. Transmission of shot records to a simulated company data lake.
5. Data validation, curation, and aggregation using Apache Parquet and DuckDB.
6. Offline business analytics, shot-level investigation, geographic analysis, and HTML reports.

The Streamlit application MUST have exactly seven top-level UI views, in this order, exposed through a single navigation control (for example, the sidebar):

1. **Coffee & Profile Database:** create, browse, visualize, and edit the persistent coffee and extraction-profile catalogs.
2. **Data Generator:** configure, validate, execute, monitor, and manage simulation runs.
3. **Silver:** inspect bronze data, visualize and edit the persisted curation/analysis rules, and build the silver layer from bronze.
4. **Gold:** explore reproducible business-intelligence aggregates built from silver and, optionally, bronze data; inspect findings and reports.
5. **Lab:** select one coffee and one profile from the Coffee & Profile Database, control potential shot/measurement errors, simulate and inspect one shot, and export its telemetry and one-shot Silver/Gold results.
6. **Export:** select runs, shots, and bronze/silver/gold datasets for export, including aggregate-statistic and individual-sensor-measurement CSV modes.
7. **Data Flow:** visualize lineage from machine instances and shots through Bronze, explicit Silver processing runs, and explicit Gold processing runs, including run and provenance IDs.

Shot details, diagnostics, and run management remain in-view workflows rather than additional top-level views. There is no real-time visualization or analysis during generation. A Data Generator run writes only to Bronze; Silver and Gold persisted layers are built later only in response to their respective explicit user actions, never automatically during/after generation or on page load. Silver and Gold operate on persisted data except for the explicitly isolated, in-memory, one-shot rule evaluation in Lab; that evaluation neither rebuilds persisted layers nor writes the shot to Bronze by default. The Lab view's one-shot CSV download is ephemeral and does not mutate source data; the Export view reads selected persisted layers without mutating them.

### 2. Normative language and priorities

- **MUST**: required for version 9.0.
- **SHOULD**: expected unless technically justified.
- **MAY**: optional extension.
- All requirements are mandatory unless explicitly marked otherwise.
- Configuration, examples, constraints, and validation rules MUST be represented in editable files or UI controls, not hidden in implementation constants. Coffee and profile catalogs MUST be loaded from their persistent database directories; application code MUST NOT provide hardcoded coffee/profile catalogs.

---

## 3. Domain model and physical conventions

### 3.1 Core entities

| Entity | Description |
|---|---|
| Simulation run | A named, seeded generation execution with immutable configuration and dataset metadata. |
| Household | A synthetic Austrian household containing a configurable number of people and one machine. |
| User | A synthetic person with behavior, preferences, experience, location, and profile usage. |
| Machine | An instance of the sole supported espresso-machine model, **Beanz BaristaMasta Bro** (`machine_model_id: beanz_baristamasta_bro`), with health state, sensor characteristics, and usage history. |
| Coffee | A persistent database record with roaster, name, roast degree, origin, optional photo, and any model-relevant attributes. |
| Profile | A persistent, editable, versioned ordered set of extraction phases and shot-level ending conditions. |
| Phase | A pressure-controlled or flow-controlled extraction interval with a temperature setpoint. |
| Shot | One attempted extraction, including inputs, targets, telemetry, outcome, and ground truth. |
| Transmission | A simulated attempt to deliver a shot payload to the Beanz data lake. |
| Finding | A heuristic analytics result describing a suspected fault, user error, or anomaly. |

### 3.2 Single supported machine model and instance identity

The application supports exactly one espresso-machine model: **Beanz BaristaMasta Bro**, with the canonical model identifier `beanz_baristamasta_bro`. Each household has one machine instance, identified by a stable unique `machine_id` (for example, `machine_{household_id}`); the model identifier is fixed on every instance and cannot be selected or varied. The pump's hard physical maximum achievable pressure is **10 bar (1.0 MPa)**; neither machine health/fault state, controller commands, nor pressure ripple can cause the underlying physical pressure to exceed this limit. Generation, fixtures/demo data, persisted schemas, maps, filters, and UI labels MUST use “Beanz BaristaMasta Bro” consistently. Machine-level analytics may compare machine instances, locations, usage, or health, but MUST NOT imply that other models or hardware variants exist.

### 3.3 Units and control semantics

- Time: seconds, internally represented consistently; timestamps use ISO 8601.
- Pressure: bar in configuration and telemetry; **1 bar = 0.1 MPa**, and calculations use a consistent pressure unit (preferably Pa). Beanz BaristaMasta Bro's hard physical pump maximum is **10 bar**; pressure targets and realized physical pressure MUST remain in `[0,10]` bar.
- Flow: mL/s in configuration and telemetry; the solver may use m³/s internally with explicit conversions.
- Temperature: °C in configuration and telemetry; thermodynamic equations use kelvin.
- Dose and beverage weight: grams. Extracted-solids mass is grams.
- Default telemetry sampling rate: **10 Hz**, configurable and independent of the physics integration rate.
- Pressure-controlled phase:
  - The machine follows a puck-inlet pressure target subject to pump dynamics and machine limits; targets above 10 bar are invalid, and realized physical pressure MUST NOT exceed the 10-bar pump maximum.
  - Flow is determined by pressure drop across the puck and effective hydraulic resistance.
- Flow-controlled phase:
  - A feedback controller adjusts pump pressure to approach the flow target, subject to bounded pressure and actuator slew; its command and realized pressure are capped at the 10-bar physical maximum.
  - Pressure is limited by configured machine capabilities, with a hard 10-bar maximum; the flow target is not an instruction to bypass puck hydraulics or exceed that maximum.
- Brew-water setpoint is controlled in every phase; puck temperature is a distinct dynamic state and is not instantaneously equal to the setpoint or sensor reading.
- Pressure and flow targets may be constant or linearly ramped.
- A profile contains **1–6 ordered phases**.
- A phase may end on elapsed time, pressure, or beverage weight.
- A shot may have an overall ending condition based on time, beverage weight, or another supported condition.
- The first satisfied applicable phase condition ends that phase and advances execution to the next phase. Shot-level ending conditions apply throughout the shot and terminate it as soon as one is satisfied. When the final phase condition is met before a shot-level ending condition, the controller holds that phase's terminal targets until a shot-level condition or the configured maximum-shot-duration safety limit ends the shot.
- Unless explicitly configured otherwise, targets transition continuously between phases; actuator and state dynamics remain bounded across transitions.

### 3.4 Physical model overview

Each simulated shot MUST evolve a coupled physical state rather than generate independent traces. The minimum state comprises puck-inlet pressure, delivered flow, effective puck resistance, extracted-solids mass `E`, puck temperature, and puck saturation/wetted fraction; a channelling state/fraction is added when that event occurs. Machine controller/actuator states and cumulative delivered beverage mass are also maintained. At each internal step the solver evaluates pressure-driven flow through the current resistance, flow-controlled feedback if selected, temperature-dependent viscosity and extraction kinetics, extraction-dependent resistance evolution, wetting, and beverage accumulation. The resulting state is sampled separately at the configured telemetry rate. Sensor noise and sensor faults affect observations, not the underlying physical state. Sensor noise follows the seeded, per-channel autoregressive model and physical bounds in FR-SIM-022.

### 3.5 Physical model semantics

The model MUST implement the Darcy/Ernst-style relation `Q(t) = ΔP(t) / R_eff(t)` (equivalently `Q = k·A·ΔP/(μ·L)` for the porous-bed component), where `ΔP` is puck pressure drop, `Q` is volumetric flow, and all terms use consistent units. Define the dry-bed baseline as `R_bed = μ(T)·L/(k_bed·A)` (or an equivalent resistance parameterization); `k_bed`/porosity is explicitly parameterized by grind size, dose/bed depth, tamp pressure or quality, and puck-bed porosity. The effective normal-path resistance MUST include this bed term, an extraction-progress term, and a saturation modifier, e.g. `R_normal = R_bed + R_extract(E) + R_dry·(1−S)^n`, where `S` is wet fraction in `[0,1]`, `R_dry ≥ 0`, and `n > 0`. Thus increasing wetting lowers dry-puck resistance. Resistance MUST evolve as an explicit function or differential equation of extracted-solids mass `E(t)`: fines migration and dissolution reduce resistance during early/pre-extraction, while late cell-structure collapse/erosion may increase it. A generic monotonic-decrease rule alone is insufficient. Channelling combines local conductances as specified in FR-SIM-019.

Extraction MUST follow first-order soluble-mass kinetics, `dE/dt = k(T_puck)·(M_soluble − E)`, with `k(T) = k0·exp(−Ea/(R_g·T_K))`; `M_soluble` is the coffee-specific soluble mass and `T_K` is puck temperature in kelvin. Extraction yield is `EY(%) = 100·E_final/dose_g` (with extracted solids represented in beverage output and any explicitly modelled retained-solids convention applied consistently). Healthy standard shots MUST ordinarily yield 18–24%; grind, dose, temperature, and contact time MUST affect the yield.

Puck temperature MUST have finite thermal mass and a first-order lag toward brew-water temperature, with heat loss to the group head and ambient. A minimum acceptable thermal balance is `C_p·dT_p/dt = h_w·A_w·(T_w−T_p) − h_g·A_g·(T_p−T_g) − h_a·A_a·(T_p−T_a)`, where `C_p` is effective puck thermal capacity, `T_w` brew-water temperature, `T_g` group-head temperature, and `T_a` ambient temperature; equivalent parameterized first-order models are permitted if they retain both heat-loss paths. Puck temperature MUST explicitly affect water viscosity `μ(T)` in the hydraulic law and rate constant `k(T)` in the extraction law; viscosity MUST decrease as temperature rises over the configured brew range. Pump pressure MUST have first-order response, e.g. `τ_p·dP/dt = P_cmd−P` (typical rise time constant `τ_p` 0.5–2.0 s), with bounded actuator response and a hard physical cap of 10 bar; pump-frequency ripple may be superimposed only if the resulting pressure remains in `[0,10]` bar. Flow control MUST be an explicit bounded feedback controller, not direct assignment of target flow.

The coupled pressure, flow, resistance, extraction, saturation, and temperature dynamics MUST be numerically integrated at a fixed internal timestep no larger than **10 ms**. This physics rate MUST be finer than and decoupled from telemetry sampling; telemetry is emitted by sampling/interpolation from the integrated state, not by changing the solver step to match the logging rate. The model is intended for software demonstration and analytics. It is **not** a validated engineering model and MUST NOT be used to control real equipment.

---

# 4. Functional requirements

## 4.1 Coffee & Profile Database view

The database view is the sole UI for managing coffee and profile catalogs. Its persistent catalogs are the authoritative source used by the Data Generator and the Silver, Gold, and Export views. Coffee records are loaded from the single shared coffee CSV, and profile records from the single shared profile JSON file; an empty catalog is shown with a useful empty state rather than substituted in-code data.

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-DB-001 | The application MUST provide the first of exactly seven top-level Streamlit views, **Coffee & Profile Database**, for managing coffee and profile records. | The seven and only seven top-level views are Coffee & Profile Database, Data Generator, Silver, Gold, Lab, Export, and Data Flow, in that navigation order. Shot details, diagnostics, and run management are contained within these views and do not create additional top-level pages. |
| FR-DB-002 | The database view MUST list all stored coffees and all stored profiles. | Coffee and profile lists/tables show every valid record currently present in their respective shared persistent catalog files, including identifying names/IDs and relevant metadata; empty and invalid-record states are explained. |
| FR-DB-003 | A coffee record MUST support an optional photo, roaster name, coffee name, roast degree, and origin. Roast degree MUST be more granular than only light/medium/dark, using named sub-grades (at least light-medium and medium-dark) or a numeric scale. | The form validates required fields, offers granular roast choices or an explicitly bounded numeric scale, and accepts an optional image upload. Origins may include values such as Colombia and Ethiopia but are not restricted to a hardcoded origin catalog. |
| FR-DB-004 | The database view MUST display and visualize each profile's phase curves, including pressure, flow, and temperature over ordered profile phases. | A profile preview labels axes with units, indicates phase boundaries and control modes, and displays only applicable target curves for each phase; profile lists link to their preview. |
| FR-DB-005 | A user MUST be able to create a profile automatically with sensible valid defaults or by deriving it from an existing profile. | The result receives a unique ID, is structurally validated under FR-SIM-002 and Section 3.3 limits, is persisted as a profile record, and appears in the list before it can be selected for generation. Derivation does not modify the source profile. |
| FR-DB-006 | A user MUST be able to edit stored profiles and coffee metadata through the database view. | Updates are validated and persisted; profile edits create a new version while preserving the prior definition for references by existing shots/runs. Coffee edits preserve its stable coffee ID. |
| FR-DB-007 | Coffee and profile catalogs MUST be stored in the specified persistent file layout. | All coffee records and their metadata MUST be stored as rows in one UTF-8 CSV file under `data/coffee/`; optional uploaded coffee photos are individual ordinary image files in that same directory, referenced from the CSV. All profiles MUST be stored together in one UTF-8 JSON file under `data/profiles/`. File naming, coffee CSV columns, and profile JSON structure are defined immediately below. |
| FR-DB-008 | The database view MUST persist changes safely and reject invalid, duplicate, or path-unsafe records/uploads without corrupting other catalog entries. | Stable IDs are unique; writes use validated temporary files followed by atomic replacement; unsupported/oversized images and malformed profile/coffee files produce field-specific errors, and unaffected records remain readable. |

#### Catalog directory layout and filenames

The catalog is separate from run/Parquet storage. The default local layout is:

```text
<data_root>/
  coffee/
    coffees.csv                     # all coffee records, one record per row
    <coffee_id>.<image_extension>   # optional individual photo; .jpg, .jpeg, .png, or .webp
  profiles/
    profiles.json                   # all profile records in one JSON file
```

`coffee_id` and `profile_id` are stable, application-generated lowercase UUIDs (or an equivalently collision-resistant canonical ID); they are record identifiers, not filenames, and never use user-entered names. IDs in each record MUST be unique and stable. Coffee photos are ordinary individual image files, not embedded in the CSV or JSON; the optional `photo_filename` column is empty when no photo exists and otherwise contains only the basename of the corresponding image file in the same `coffee/` directory. Uploads are validated by content type/decoding and safe extension before storage. Replacing a photo does not change the coffee ID.

#### Coffee CSV record schema

The single `data/coffee/coffees.csv` UTF-8 CSV file contains one header row and one data row per coffee, with comma delimiter, RFC 4180-compatible quoting, and a period decimal separator. It stores all coffee metadata, including roaster name, coffee name, degree of roast, origin, and the optional photo reference. Columns are fixed, in this order:

| Column | Type / format | Required | Meaning |
|---|---|---:|---|
| `coffee_id` | string UUID | yes | Stable identity; unique within the shared coffee CSV. |
| `roaster_name` | UTF-8 string | yes | Roaster or producer label. |
| `coffee_name` | UTF-8 string | yes | Product/lot name. |
| `roast_degree` | string or decimal | yes | Granular roast label (e.g. `light`, `light-medium`, `medium`, `medium-dark`, `dark`) or documented numeric value. |
| `roast_scale` | string | yes | Scale identifier, e.g. `named_v1` or a named numeric scale; unambiguously interprets `roast_degree`. |
| `origin` | UTF-8 string | yes | Country/region text such as Colombia or Ethiopia; not a closed code list. |
| `photo_filename` | basename string | no | Empty or the sibling image filename; no path components. |
| `coffee_bulk_density_g_ml` | decimal | no | Optional validated physical-model parameter. |
| `soluble_mass_fraction` | decimal in `[0,1]` | no | Optional coffee-specific soluble fraction for extraction context. |
| `created_at_utc` | ISO 8601 UTC timestamp | yes | Record creation time. |
| `updated_at_utc` | ISO 8601 UTC timestamp | yes | Last metadata update time. |

Missing optional physical parameters are interpreted using documented configurable model defaults, not a fallback coffee catalog. The generator MUST retain the source coffee ID and snapshot the selected attributes needed to reproduce each shot.

#### Profile JSON structure sketch

The single `data/profiles/profiles.json` UTF-8 JSON file stores all profile records. Its root is a JSON object containing a `profiles` array; each element is one profile record with the following minimum structure (numbers are illustrative only):

```json
{
  "schema_version": 1,
  "profiles": [
    {
      "profile_id": "<stable-id>",
      "version": 1,
      "name": "Flow pre-infusion and declining pressure",
      "description": "Optional description",
      "origin": "user | starter | derived",
      "derived_from": {"profile_id": "<source-id>", "version": 1},
      "created_at_utc": "2026-12-19T00:00:00Z",
      "updated_at_utc": "2026-12-19T00:00:00Z",
      "machine_model_id": "beanz_baristamasta_bro",
      "phases": [
        {
          "phase_id": "preinfusion",
          "sequence": 1,
          "control_mode": "flow",
          "temperature_c": 92,
          "flow_start_ml_s": 2,
          "flow_end_ml_s": 2,
          "end_conditions": [{"type": "elapsed_time", "operator": ">=", "value": 5}]
        }
      ],
      "shot_end_conditions": [
        {"type": "beverage_weight", "operator": ">=", "value": 36},
        {"type": "elapsed_time", "operator": ">=", "value": 45}
      ]
    }
  ]
}
```

`derived_from` is null for profiles not derived from another. Phase objects MUST carry the applicable pressure or flow start/end targets and temperature setpoint, plus validated ending conditions. Profile schemas, ordered phases, numeric ranges, and supported controls MUST use the same validation rules as FR-SIM-002 and Section 3.3. On edit, the profile record advances to the next version while its previous definition is retained in version history (within the shared JSON file or an equivalent immutable version-history mechanism) so shots retain their resolved profile version. The shared profile file remains `profiles.json`.

## 4.2 Simulation configuration and generation

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-GEN-001 | The application MUST provide the Data Generator top-level view. | User can configure, validate, start, monitor completion of, and inspect a generation run without editing source code; it is the second of exactly seven top-level views. |
| FR-GEN-002 | The user MUST be able to configure the number of machine instances, either directly or through the number of households; every instance MUST be the sole supported **Beanz BaristaMasta Bro** (`machine_model_id: beanz_baristamasta_bro`). | Exactly one active Beanz BaristaMasta Bro is assigned to each household. The effective instance count and fixed model are displayed before generation; no other model or variant can be selected. |
| FR-GEN-003 | Household size MUST be configurable through minimum and maximum numbers of people. | Preconditions: `min_people >= 1`, `max_people >= min_people`. Every generated household size lies within the range. |
| FR-GEN-004 | The simulation MUST support at least 100–1,000 Beanz BaristaMasta Bro machine instances and simulated periods from one month to six months. | Large runs process data incrementally and do not require the entire dataset to fit in memory; this is a fleet of instances of one model, not multiple models. |
| FR-GEN-005 | The user MUST be able to configure the simulated start date, duration, shot activity, household-size range, sampling rate, profile distribution, fault probabilities, transmission behavior, and random seed. | Invalid combinations are rejected with field-specific messages. The final effective configuration is persisted. |
| FR-GEN-006 | Shot generation MUST run as fast as reasonably possible and MUST NOT simulate real-time waiting. | No sleep-based real-time playback exists. Generation writes results directly to persistent storage. |
| FR-GEN-007 | Shot frequency MUST vary plausibly by household size, user preferences, time of day, and weekday. | Generated activity is not uniformly distributed unless explicitly configured. Zero-shot users and days are possible. |
| FR-GEN-008 | Users MUST have synthetic names and behavior attributes. | A locally available synthetic-data generator may be used. No internet lookups or real personal data are required. |
| FR-GEN-009 | All households MUST be located in synthetic Austrian locations, with a configurable concentration in Vienna and other Austrian cities. | Each location has city/region and synthetic coordinates suitable for mapping. Coordinates do not identify real addresses. |
| FR-GEN-010 | Each synthetic user MUST be assigned one or more profiles selected exclusively from valid profile records in the Coffee & Profile Database. | Profile usage, popularity, source profile ID/version, and default/user-created classification are persisted; profile assignments resolve to the exact stored version. |
| FR-GEN-011 | The Data Generator MUST allow configuration of relative selection weights for eligible profiles currently stored in the Coffee & Profile Database. | The available choices are read from that database on each load; nonnegative weights are normalized internally. A zero-weight profile is not selected unless directly assigned. No in-code profile catalog supplies choices. |
| FR-GEN-012 | Profile variation assigned during generation MUST use only database-stored profiles; new or customized profiles MUST first be created and validated in the Coffee & Profile Database. | Generator assignments reference stored profile IDs and versions only. Profiles are distinguishable by their persisted origin/classification and may be shared by a synthetic group. |
| FR-GEN-013 | A run MUST be saved under a unique run ID and user-editable name. | Configuration, software/schema version, seed, status, row counts, and timestamps are persisted. |
| FR-GEN-014 | Existing runs MUST remain available after application restart until explicitly deleted. | User can select and inspect runs; removal follows FR-DATA-014 and is confirmed before execution. |
| FR-GEN-015 | Identical configuration and seed MUST reproduce identical business-level generated data. | User behavior, shots, targets, telemetry, faults, and transmitted payloads match. Run IDs and generation wall-clock timestamps may differ. |
| FR-GEN-016 | Generation MUST support deterministic fault injection for demonstrations. | A selected shot or deterministic selection rule can be assigned a specific fault without changing unrelated random outcomes where practical. |
| FR-GEN-017 | The effective physical-model configuration MUST be persisted with each run. | Run metadata records solver timestep, telemetry rate, hydraulic/thermal/extraction parameters, machine bounds, the fixed `beanz_baristamasta_bro` model identity, basket geometry, and controller settings needed to reproduce shots. |
| FR-GEN-018 | The Data Generator MUST populate both coffee and profile choices exclusively from valid records in the Coffee & Profile Database and MUST NOT fall back to hardcoded or embedded catalogs. | The view refreshes catalog choices from persistent records; generation is blocked with an actionable message if no valid selectable coffee or profile exists. Every generated shot resolves to a selected coffee ID and profile ID/version from that catalog at run start. |
| FR-GEN-019 | Executing a simulation MUST write generated/transmitted records and generation metadata to Bronze only; it MUST NOT automatically populate or rebuild Silver or Gold. | On successful generation, generated and received records are available in Bronze and the run is recorded as completed at the generation stage. Silver and Gold remain absent or retain their prior builds until explicitly rebuilt using the Silver and Gold page buttons, respectively. No downstream processing occurs during generation or automatically after it finishes. |


## 4.3 Profiles, extraction, and faults

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-SIM-001 | The profile database MUST support starter profiles including a fixed 9-bar profile and a declining-pressure profile, with examples in Section 8. | Starter profiles are shipped as records in the single `data/profiles/profiles.json` file (or are imported into that file through the database view); they are never an in-code catalog. The generator selects only profile records read from that file. |
| FR-SIM-002 | Each phase MUST define control mode, temperature setpoint, target start/end values where applicable, and ending conditions. | Profiles failing structural or range validation cannot be executed; pressure targets must be in `[0,10]` bar, and values above the Beanz BaristaMasta Bro pump's 10-bar physical maximum are rejected. |
| FR-SIM-003 | Pressure-controlled extraction MUST calculate flow using `Q = ΔP/R_eff` (or its equivalent porous-bed Darcy form), with puck pressure drop and resistance in consistent units. | For every internal solver step, `Q` agrees with `ΔP/R_eff` within numerical tolerance; physical pressure remains in `[0,10]` bar and never exceeds the pump's hard maximum; at fixed state, greater positive pressure drop increases flow and greater resistance decreases flow. After the pump's initial rise, a fault-free 9-bar shot begins at approximately 1–2 mL/s and typically rises as resistance evolves; pressure and flow are never selected independently. |
| FR-SIM-004 | Flow-controlled extraction MUST use a feedback controller to adjust pump pressure toward the flow target. | Controller pressure command and realized physical pressure are bounded to `[0,10]` bar by the pump's hard maximum and a finite actuator slew; requested flow is not met when hydraulics or this limit prevent it, and realized flow still satisfies FR-SIM-003. |
| FR-SIM-005 | Effective puck resistance MUST evolve from its bed and extraction-dependent terms as a function of extracted-solids mass `E(t)`, including early resistance reduction and possible late resistance increase. | A deterministic fault-free test records the contributing resistance terms and `E(t)`; the specified resistance law is reproduced and remains positive. A generic monotonic rule without an explicit `E`-dependent law fails acceptance. |
| FR-SIM-006 | Shot inputs MUST include grind size, dose, selected database coffee ID and its roast/origin attributes, coffee age, tamp pressure/quality, puck-bed porosity, basket volume/fill, headspace, initial wetting state, target beverage mass, soluble mass, and water availability. | Coffee records are selected only from the Coffee & Profile Database; the selected coffee attributes and source ID, physical-model parameters, extracted-solids trajectory, and final EY are available in ground-truth data even where a real machine would not measure them. No hardcoded coffee catalog is used. |
| FR-SIM-007 | Telemetry MUST include elapsed time, phase ID, control mode, targets, realized pressure, realized flow, temperature, and cumulative beverage weight where available. | Telemetry is sampled at the configured rate and linked to its shot and profile; pressure targets are at most 10 bar, physical pressure is in `[0,10]` bar, and reported pressure observations are clamped to the pressure sensor's documented `[0,10]` bar range. |
| FR-SIM-008 | The simulation MUST support empty tank, mid-shot water depletion, poor tamping, incorrect grind, incorrect dose, channelling, leakage, pump degradation, temperature-sensor drift, pressure-sensor drift, scale disconnection, and transmission failure. | Each fault has a configurable probability, a defined effect on state or telemetry, and a ground-truth label. |
| FR-SIM-009 | Fault probabilities MUST be independently configurable and validated. | Probabilities are in `[0,1]`; setting all probabilities to zero produces no randomly injected faults. |
| FR-SIM-010 | Ground truth MUST be stored separately from telemetry-based analytical inference. | Analytics findings do not simply copy ground-truth labels. Ground truth is hidden from normal business analysis by default and available through an explicit diagnostic option. |
| FR-SIM-011 | Shots MUST terminate on their programmed conditions or a configured safety/max-duration condition. | No shot can generate unbounded telemetry. Failure termination and partial shots are represented explicitly. |
| FR-SIM-012 | Shot outcomes MUST distinguish successful, completed-but-deviating, aborted, and failed shots. | Outcome rules are documented and deterministic for a given shot state. |
| FR-SIM-013 | Intergranular resistance MUST be calculated from grind size, dose, tamp pressure/quality, and puck-bed porosity, and combined with an extraction-dependent resistance term. | The documented equation/parameterization identifies the influence and units of each input; changes to any input alter the bed term in the expected direction, and `R_eff` remains positive. At minimum, `R_normal = R_bed(grind, dose, tamp, porosity) + R_extract(E) + R_dry·(1−S)^n`; localized channel conductance is then combined as specified in FR-SIM-019. |
| FR-SIM-014 | The extraction-dependent resistance MUST represent early fines migration/dissolution and possible late cell-structure collapse/erosion through a stated `E(t)`-dependent differential or piecewise function. | A supported continuous example is `R_extract(E)=R_x0 − a_f·E_f·(1−exp(−E/E_f)) + (a_c/2)·max(0,E−E_c)^2`, with calibrated positive coefficients and bounded positive total resistance. The late term may be disabled only by configuration; behavior and parameters are persisted. |
| FR-SIM-015 | Soluble extraction MUST use first-order kinetics with Arrhenius temperature dependence and report extraction yield. | Solver implements `dE/dt = k(T_puck)·(M_soluble−E)` and `k(T)=k0·exp(−Ea/(R_g·T_K))`; `0 ≤ E ≤ M_soluble`, and `EY=100·E_final/dose_g`. In healthy standard profiles, generated shots target 18–24% EY; grind, dose, temperature, or duration changes produce directionally explainable yield changes. |
| FR-SIM-016 | Puck thermal state MUST model finite thermal mass, first-order lag toward brew-water setpoint, and heat loss to group head and ambient. | The thermal equation and parameters are documented; puck temperature is continuous and lags setpoint, cools when setpoint/heat input is removed, and affects both water viscosity in `Q` and Arrhenius extraction rate. Sensor drift and autoregressive sensor noise do not alter true puck temperature. |
| FR-SIM-017 | Pump pressure MUST have finite first-order response and pressure ripple, and flow mode MUST use a bounded-slew feedback controller. | Pump rise time constant defaults within 0.5–2.0 s and is configurable; ripple frequency/amplitude are configurable and clipped/limited so total physical pressure remains in `[0,10]` bar and never exceeds the pump's hard 10-bar maximum. A flow step cannot cause instantaneous pressure or flow-target tracking. |
| FR-SIM-018 | Coupled shot physics MUST be integrated numerically at a fixed internal step no greater than 10 ms, independently of telemetry sampling. | Internal state logs or test hooks demonstrate fixed `dt ≤ 0.010 s` for pressure, resistance, flow, extraction, wetting, and temperature; changing telemetry rate leaves the physical solution unchanged within solver tolerance and only changes emitted samples. |
| FR-SIM-019 | Channelling MUST be a localized low-resistance path over a fraction of puck area, triggered by a configured pressure/extraction threshold. | The channel fraction and trigger are stored as ground truth; effective conductance combines normal and channel paths (e.g. `1/R_eff=(1−f_ch)/R_normal+f_ch/R_channel`, `R_channel<R_normal`). The event produces a correlated abrupt flow increase and lower extraction yield than the matched no-channel shot, not merely an uncaused flow fault. |
| FR-SIM-020 | Basket fill, headspace, and puck saturation MUST affect pre-infusion and early-shot hydraulics. | Basket volume and dose determine fill fraction and headspace; the wetting state follows an explicit bounded law such as `dS/dt = k_w·(Q/A)·(1−S)/(1+H/H_ref)` for `0≤S≤1`, where `H` is headspace and `H_ref>0`. Under-dosing (greater headspace) slows pre-infusion saturation; increasing `S` reduces the dry-resistance term in §3.4. Dose/basket/wetness context is persisted. |
| FR-SIM-021 | Delivered beverage mass and extraction yield MUST be derived consistently from simulated flow and extracted-solids mass. | The mass balance is `m_beverage = ρ_water·∫Q dt − m_retained_water + E` (with explicit density and retained-water/drip convention); its error against the integrated output is within configured numerical tolerance. Shot telemetry, shot summary, and EY use the same physical trajectory and units. |
| FR-SIM-022 | Simulated sensor noise MUST be an autoregressive AR(1) process per sensor channel and MUST be reproducible from the run seed. | For each channel `c`, generate `e_{c,t}=φ_c·e_{c,t−1}+ε_{c,t}`, with independent `ε_{c,t}~N(0,σ_c²)`; typical `φ_c` is 0.7–0.95, and channel-specific `σ_c` is configured in that sensor’s units and persisted. Initialize the stationary AR(1) state deterministically from a channel-scoped stream derived from the run seed; identical seed/configuration MUST reproduce every channel realization. Bound the applied measurement error to a persisted channel-specific limit `B_c` (`e_applied=clip(e,−B_c,B_c)`) and clamp the resulting observation to the documented physical sensor range; the pressure sensor's documented range is `[0,10]` bar, regardless of sensor drift/noise. Before clipping, the zero-mean process has finite stationary variance `σ_c²/(1−φ_c²)` for `abs(φ_c)<1`; tests verify lag-1 correlation, channel-specific scale, error/observation bounds, and reproducibility. Noise changes observations only, not latent physical states. |

## 4.4 Transmission, data lake, and persistence

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-DATA-001 | Machines MUST transmit completed shot records in configurable batches. | No network service is used; transmission writes simulated payloads into the local raw layer. |
| FR-DATA-002 | Transmission simulation MUST support retries, duplicate deliveries, out-of-order arrivals, and missing transmissions. | Each behavior can be enabled and configured independently. Latency simulation is not required. |
| FR-DATA-003 | Raw/bronze storage MUST preserve received payloads and ingestion metadata without silently correcting or deduplicating them. | Duplicate deliveries remain visible in bronze. |
| FR-DATA-004 | Curated/silver storage MUST contain validated, deduplicated entities and shot data, derived only from bronze through the active persisted rules. | A unique delivered shot event appears once in silver, regardless of retry count; rule identity/version is traceable. Silver is created or rebuilt only by explicit user activation of the Silver page button (FR-ANA-025). |
| FR-DATA-005 | Silver processing MUST order valid telemetry by shot and elapsed time, regardless of arrival order. | Out-of-order packet arrival does not change curated shot chronology. |
| FR-DATA-006 | Invalid or schema-incompatible payloads MUST be quarantined when malformed-data simulation is enabled. | Invalid records are not silently discarded; reason codes and counts are available. |
| FR-DATA-007 | Malformed-data generation MUST be optional and disabled by default. | Default runs contain no deliberately malformed records. |
| FR-DATA-008 | Silver shots MUST retain quality flags and detected outliers. | Valid but unusual shots are not removed merely because they are anomalous. |
| FR-DATA-009 | Gold storage MUST contain reproducible business-intelligence aggregates and findings derived from silver and, where selected, bronze data. | Gold tables can be rebuilt from their recorded source layers and a versioned analytics configuration, but only by explicit user activation of the Gold page button (FR-ANA-026). |
| FR-DATA-010 | All persistent business data MUST be stored in Apache Parquet datasets, with DuckDB used for registration, querying, and transformation. | No traditional database server is required. |
| FR-DATA-011 | Data MUST be written in bounded batches and partitioned into manageable Parquet files. | A large run does not create one monolithic telemetry file or require all telemetry in memory. |
| FR-DATA-012 | Every dataset MUST have a versioned schema and data dictionary. | Schema version is present in run metadata; incompatible versions fail clearly rather than producing ambiguous results. |
| FR-DATA-013 | The system MUST record ingestion and curation completeness metrics. | At minimum: generated shots, expected transmissions, received unique shots, duplicates, missing transmissions, quarantined records, and curated shots. |
| FR-DATA-014 | The system MUST support permanent removal of a selected simulated run and all its persisted data. | In the Data Generator view, the user can select a run and invoke Delete/Remove; a confirmation names the run and warns that deletion is permanent unless a timed undo is explicitly implemented. Confirmed deletion cascades to run metadata and all associated bronze, silver, gold, telemetry, shots, findings, and other child records/files/partitions, leaving no orphaned run data. Cancel leaves the run unchanged; completion is reported and the run disappears from the list. |

#### Layer and rule persistence layout

The default local layout separates append-only bronze receipts from reproducible curated and aggregate outputs. Run-scoped folders/files are children of the run and are removed by the cascade in FR-DATA-014. Rules are persisted with the application data root, versioned, and referenced by each silver/gold build; they are configuration, not hidden implementation constants. Generation creates or appends only Bronze data. Silver and Gold destination datasets and build manifests are created/replaced only by explicit user-triggered processing on their respective pages; per-layer status and last-run metadata distinguish unbuilt, successful, and failed builds.

```text
<data_root>/
  coffee/coffees.csv                     # all coffee records; optional individual photos are in this directory
  profiles/profiles.json                 # all profile records in one JSON file
  rules/
    silver_rules.json                     # editable curation/analysis rule configuration + version
    gold_rules.json                       # editable aggregation configuration + version
  runs/<run_id>/
    run.json
    bronze/                               # append-only Parquet receipts/payloads
    silver/                               # curated Parquet datasets
    gold/                                 # BI aggregate/finding Parquet datasets
    quarantine/                           # invalid receipts and reason metadata
    manifests/                            # layer source, schema, rule versions, counts, build status
      silver_builds/<processing_run_id>.json # immutable Silver attempt manifest; UUID and optional user comment
      gold_builds/<processing_run_id>.json   # immutable Gold attempt manifest; UUID and optional user comment
```

Silver and Gold datasets are Parquet and queried/transformed with DuckDB (FR-DATA-010). Each explicit processing activation creates exactly one immutable JSON provenance manifest under `manifests/silver_builds/<processing_run_id>.json` or `manifests/gold_builds/<processing_run_id>.json` (or an equivalent central provenance directory when one activation spans multiple run folders); `processing_run_id` is a collision-resistant UUID globally unique across both layers and all runs, and each record has a nullable UTF-8 `user_comment`. A multi-run operation uses one processing-run ID per explicit activation, and its manifest records all included source run IDs. The ID and comment are stored with the build history, never only in transient session state. The latest attempted execution, including a failure, supplies the view’s last-run provenance display; current successful-layer status remains separately identified. A Data Flow view reads these persisted records and never initiates processing. The persisted JSON rule configurations use versioned schemas and validated atomic updates; a build manifest snapshots the exact rule content or immutable version/hash so later edits do not rewrite prior lineage. Silver tables include curated user/household entities where present in received bronze records, canonical shot/event records, ordered telemetry, quality flags, and findings as configured. Silver processing may assemble curated shot entities from received payloads but MUST NOT simulate new physical shots or invent missing transmissions. It runs only when a user activates the Silver page's explicit processing button, not on page load or after generation. Gold Parquet tables contain aggregates at configured grains, such as coffee, profile, synthetic user, region, and time period. A selected optional-bronze source must be explicitly declared in Gold build metadata. Gold processing runs only when a user activates the Gold page's explicit processing button, not on page load or after generation. Rebuilds are idempotent and do not mutate bronze.

## 4.5 Silver curation, Gold analytics, and Export

The former Analysis workflow's responsibilities are split across Silver, Gold, Lab, and Export. Silver owns persisted bronze-to-silver rule management and curation; Gold owns persisted business-intelligence aggregates and findings; Lab runs an isolated one-shot simulation and evaluates the active Silver and Gold rules in memory; Export owns extraction of persisted datasets. Each view keeps its selected run/layer or shot context visible. The seven-view list in §1 is authoritative for count, names, and order.

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-ANA-001 | The **Silver** top-level view MUST inspect bronze data, manage the rules governing curation, and create the silver layer from bronze. | Silver is the third of exactly seven top-level views; it requires persisted run data, presents source/build status and quality/completeness summaries, and does not depend on a live generation process. It provides a clearly labelled **Process Bronze → Silver** button and an optional free-text comment field captured at activation; the page displays the selected run's Silver status and, when available, last-run time, outcome, source/rule version, processing-run ID, and comment. Merely loading the page or completing generation does not process Silver. |
| FR-ANA-002 | Silver curation and the Gold business dashboard MUST expose applicable filters for run, layer, receipt, date range, region/city, household size, machine instance, user, profile, coffee, inferred issue type, and shot/event ID. The fixed machine model may be displayed but is not a selectable model dimension. | Filters compose consistently; active filters and selected source scope are visible, and each view applies them to its selected build, inspection, or aggregation. |
| FR-ANA-003 | Ground-truth fault fields MUST NOT be available as inputs to ordinary silver analysis rules or default Gold business analysis. | Ground truth is shown only through an explicitly labelled simulation-diagnostics control and remains separated from telemetry-based inference. |
| FR-ANA-004 | Silver MUST report curation, data-quality, and completeness metrics for the selected run. | At minimum: generated shots, expected transmissions, received unique shots, duplicates, missing transmissions, quarantined records, curated users, and curated shots; definitions and source scope are visible. |
| FR-ANA-005 | The Gold dashboard MUST support synthetic user-behavior analysis. | Includes household-size comparisons, usage by time/day, coffee preferences, profile popularity, custom-profile adoption, and user segments based on observable behavior in its declared input layers. |
| FR-ANA-006 | Gold MUST provide trends and comparisons over time and across machine instances, regions, profiles, and user groups; it MUST NOT present a comparison across nonexistent machine models. | Comparison definitions and denominators are visible and reflect the declared source layer(s). |
| FR-ANA-007 | Gold MUST provide an interactive, offline-capable map of Austria. | Users can inspect active synthetic users, Beanz BaristaMasta Bro instances, and shot volumes; aggregation changes appropriately with zoom or selected geography, with a local scatter/choropleth fallback when tiles are unavailable. |
| FR-ANA-008 | The Gold map MUST support drill-down from geographic aggregates to synthetic users and their shots. | No real addresses or external map service are required; drill-down preserves run and filter context. |
| FR-ANA-009 | Version 9.0 silver issue analysis MUST use transparent heuristic or rule-based detectors and persisted rule configurations. | Detector/rule IDs, versions, parameters, enabled state, and effective configuration are inspectable and versioned; no trained ML model is required. |
| FR-ANA-010 | Each silver finding MUST include issue type, severity, confidence or explanatory score, evidence, affected entity, and recommended action. | Findings are labelled as inferences, not certain diagnoses, and retain detector/rule and source lineage. |
| FR-ANA-011 | Silver analysis MUST distinguish suspected machine faults from suspected user/preparation errors where evidence permits. | Ambiguous cases may be labelled “unknown” or “multiple possible causes”; ground truth is not copied into findings. |
| FR-ANA-012 | Users MUST be able to drill from Silver summaries/findings and Gold aggregates to individual curated shots. | Shot detail is an in-view state in Silver or Gold, preserves selected run/layer/filter context, and provides navigation back to the originating result. |
| FR-ANA-013 | Silver rules MUST identify temporally adjacent shots by the same user as potential grind-size dial-in sequences. | Maximum time gap and sequence rules are persisted, visible, editable, and versioned; sequence members show changing grind, dose, and outcomes. |
| FR-ANA-014 | Gold MUST estimate attempts needed to reach a configured extraction “sweet spot” and provide a business aggregate. | Sweet-spot criteria are explicit, configurable, and versioned; results include sequence count and treat users who never reach it as censored/unsuccessful, not as zero attempts. |
| FR-ANA-015 | Silver and Gold outputs MUST be reproducible from their selected source layers and the exact persisted rule/analytics configurations. | Rebuilding with identical source data, rule versions, and settings yields identical records, findings, and aggregates (excluding build timestamps); build manifests capture input layer versions/hashes and output schema versions. |
| FR-ANA-016 | The **Export** view MUST allow downloading selected runs, shots, or layer data as CSV, including aggregate-statistic or individual-sensor-measurement exports. | Export is the sixth top-level view; users select runs and/or shots, bronze/silver/gold layer (or explicitly selected subset of layers), filters, and CSV mode. Aggregate mode emits one row per selected run or shot at the chosen grain; time-series mode emits one row per telemetry sample for every selected shot, including when runs are selected. The CSV schema below applies regardless of which view initiated the export. |
| FR-ANA-017 | Export MUST honor selected scope, layer, and filters without silently mixing runs, layers, shots, or statistics. | Users can choose one or more runs, a selected shot, layer(s), aggregation scope (`per run` or `per shot`) where applicable, measures, and statistics. Every row is keyed unambiguously and identifies its layer; missing measurements are empty fields, and exports reflect the current explicit selection/filter context. |
| FR-ANA-018 | The Silver view MUST let users visualize, edit, validate, and persist the rules used for user/household aggregation or resolution, curated shot/event creation, and shot analysis. | Silver curation rules are stored as versioned UTF-8 JSON files (for example, one rules configuration in `rules/silver_rules.json`), with schema, rule IDs, versions, parameters, enablement, and effective dates or precedence where applicable. Users can inspect rule logic/parameters and preview its effect on a bounded sample before saving or rebuilding. Invalid edits are rejected; writes are atomic; rule versions used by each build remain reproducible. Any rebuild is initiated only by the explicit button in FR-ANA-025. |
| FR-ANA-019 | Silver processing MUST support explicit, editable rules for validation, normalization, deduplication, ordering, quality flags, user/household aggregation or resolution, canonical shot/event creation, and shot-level analysis. | Each enabled rule identifies inputs, output/flag behavior, precedence, and treatment of null/invalid values; duplicates are retained in bronze and curated identity/deduplication follows FR-DATA-004 and FR-DATA-005. User aggregates and canonical shots are built only from received evidence, and rules may not fabricate untransmitted records or physical shots. Rules are applied to stored data only when the user explicitly activates Process Bronze → Silver (FR-ANA-025). |
| FR-ANA-020 | The Gold view MUST create and present configurable business-intelligence aggregations from silver data and optionally selected bronze data, and provide fleet/activity/extraction KPIs. | Gold supports, at minimum, per-coffee, per-profile, per-synthetic-user, and per-time-period grains, with additional compatible dimensions/measures. KPIs include active users/machines, shot counts, shots per active user, beverage mass, shot duration, success/deviation/abort rates, and transmission completeness. Source layers, filters, grain, denominators, and definitions are displayed and recorded. Aggregates are computed or rebuilt only by the explicit button in FR-ANA-026; page load and generation never trigger processing. |
| FR-ANA-021 | Gold aggregation rules and outputs MUST be persisted and versioned. | Editable Gold settings are stored as UTF-8 JSON (for example, `rules/gold_rules.json`); Gold results are Parquet, built idempotently, and include source layer(s), rule/configuration version, schema version, build time, and run scope in a manifest. Builds occur only after explicit user activation of the Gold processing button (FR-ANA-026). |
| FR-ANA-022 | The Export view MUST support selecting and exporting a subset of dataset entities and/or layer tables, not just a whole run. | Users may scope to selected runs, selected shots, and applicable entities/partitions/tables within bronze, silver, and/or gold; preview shows estimated row count, selected layer, keys, and filters before download. Exporting never mutates source data or triggers a build; an unbuilt layer is reported as unavailable/unbuilt. |
| FR-ANA-023 | CSV exports MUST retain enough provenance to distinguish the selected source layer and source run/shot. | Stable key columns include `layer` and applicable `run_id`, `shot_id`, `receipt_id`, or aggregate grain keys; layer-specific field availability is stated, and fields unavailable in a layer remain absent or empty according to the declared export schema, never fabricated. |
| FR-ANA-024 | The Export view MAY provide a direct Parquet export for selected bronze, silver, or gold tables in addition to the required CSV modes. | When offered, each download preserves the source schema and partition/scope selection and includes or links to schema/version metadata; CSV remains required. Exporting an unbuilt Silver or Gold dataset does not initiate processing. |
| FR-ANA-025 | The Silver page MUST provide an explicit user-triggered **Process Bronze → Silver** action that applies the active persisted Silver curation rules to the selected persisted Bronze data and (re)builds Silver. | Processing starts only after the user activates the button; the user may enter a free-text comment for this individual attempt. There is no automatic build on page load, rule save, run selection, or generation completion. The action validates source/rules, reports progress and success/failure, and records per-run build status, last-run time, source scope/version, rule identity/version, counts, and errors in the Silver build manifest/status display. A failed build is not presented as current successful Silver output. |
| FR-ANA-026 | The Gold page MUST provide an explicit user-triggered **Process Silver → Gold** action that computes BI aggregations from the selected Silver data plus only explicitly selected optional Bronze data and (re)builds Gold. | Processing starts only after the user activates the button; the user may enter a free-text comment for this individual attempt. There is no automatic build on page load, run/layer selection, Silver build completion, or generation completion. The action validates available source layers and configuration, reports progress and success/failure, and records per-run build status, last-run time, source scope/layer versions, configuration identity/version, counts, and errors in the Gold build manifest/status display. Missing or stale Silver data is surfaced clearly; a failed build is not presented as current successful Gold output. |
| FR-ANA-027 | Every explicit button-triggered **Process Bronze → Silver** execution MUST create a unique Silver processing-run ID and accept an optional user-authored free-text comment. | Generate a collision-resistant UUID before processing begins, including for failed/aborted attempts; persist the ID, nullable comment, start/end UTC timestamps, status, selected run/source scope, source manifest/hash, Silver rule-set ID/version/hash, counts, and errors in an immutable per-run provenance record. Show the Silver processing-run ID and comment (or “No comment”) in Silver's last-run information. Editing rules or rerunning never changes the earlier record. |
| FR-ANA-028 | Every explicit button-triggered **Process Silver → Gold** execution MUST create a unique Gold processing-run ID and accept an optional user-authored free-text comment. | Generate a collision-resistant UUID before processing begins, including for failed/aborted attempts; persist the ID, nullable comment, start/end UTC timestamps, status, selected run/source scope and layer versions/hashes, Gold configuration ID/version/hash, counts, and errors in an immutable per-run provenance record. Show the Gold processing-run ID and comment (or “No comment”) in Gold's last-run information. Editing configuration or rerunning never changes the earlier record. |

### CSV export schema and formatting

The required CSV modes apply to selected records from the Export view, irrespective of source layer, and are reused for the isolated one-shot result downloaded from Lab (FR-LAB-006). Lab mode is scoped to its current shot and its in-memory Silver/Gold evaluation results; it does not expose unrelated persisted datasets. Both modes use UTF-8, RFC 4180-compatible quoting, comma delimiters, a period decimal separator, no thousands separators, and stable lowercase `snake_case` headers. Numeric values use six fractional decimal places (round-half-even; trailing zeroes may be retained). Measurement units are part of headers; timestamps, when present, are ISO 8601. No locale-dependent formatting is permitted. Each export declares its source layer(s) and selected scope in metadata and includes the applicable stable keys.

| Export mode | Required columns and row grain | Units and formatting |
|---|---|---|
| Aggregate statistics | Exactly one row per selected aggregate grain: typically `(layer, run_id)` or `(layer, run_id, shot_id)` for shot/run summaries, and the declared dimension keys (e.g. coffee, profile, synthetic user, or time period) for persisted Gold aggregates; when multiple runs or layers contribute, include the applicable `run_id` and `layer` keys. Include key column(s) and one column per chosen statistic/measure, with headers such as `mean_pressure_bar`, `min_flow_ml_s`, `max_temperature_c`, and `sum_beverage_weight_g`. The selected grain and key fields are declared before export. The available measures include pressure, flow, temperature, beverage weight, and shot duration; `sum` is offered only for additive measures (e.g. final beverage weight across shots), not for arbitrary samples. | Pressure: bar; flow: mL/s; temperature: °C; beverage weight: g; shot duration: s. Statistics are computed over the selected filtered records at the chosen grain, or preserve the Gold aggregate values and dimension keys at their declared grain. If selected layers cannot support a measure, that is made explicit rather than silently substituted. |
| Individual sensor measurements (time series) | One row per telemetry sample. Required columns: `layer`, `run_id`, `shot_id`, `sample_index`, `elapsed_time_s`, `phase_id`, `control_mode`, `pressure_bar`, `flow_ml_s`, `temperature_c`, and `beverage_weight_g`; include `timestamp_utc` when available and target columns `pressure_target_bar` / `flow_target_ml_s` when applicable. Include `receipt_id` when the selected bronze schema provides it. | Elapsed time: s; pressure and pressure target: bar; flow and flow target: mL/s; temperature: °C; beverage weight: g. Use the specified numeric precision; quote/escape text fields per RFC 4180; missing/unavailable measurements are empty fields, never silently interpolated. |

## 4.6 Lab view

Lab is the fifth top-level view for a focused, single-shot experiment, between Gold and Export. The user selects exactly one valid coffee and one valid profile from the persistent Coffee & Profile Database before simulating. Lab uses the same Beanz BaristaMasta Bro physical engine, fault/noise configuration and shot invariants as generation. Lab applies the currently active, persisted Silver curation/analysis rules to the simulated shot and then evaluates the currently active Gold aggregation rules against that one-shot Silver result, without invoking the persisted Bronze → Silver or Silver → Gold build workflows. It displays the actual rule versions and clearly marks multi-shot/group outputs that cannot be calculated from one shot as unavailable, never as zero or as a fabricated statistic.

Lab provides explicit **Potential error controls** with three modes: **Configured probabilities**, **No potential errors**, and **Selected potential errors**. Configured mode preserves the editable generation fault probabilities and forced-fault behavior for applicable shot/measurement faults. No-error mode overrides those settings and injects no faults. Selected mode injects exactly the user-selected faults and ignores configured probabilities and forced-fault settings for that shot. Fault choices come from the editable fault configuration; changing a control does not simulate until **Simulate Shot** is activated. `transmission_failure` remains a Data Generator transmission control because Lab has no transmission step, including when its optional direct Bronze-save action is used.

A Lab shot is ephemeral by default: it is held in memory for the active Lab result, visualization, table, and download only, and is not added to Bronze or included in run-level counts. A separate, explicit **Save to Bronze as one-shot run** action MAY persist it under a unique run ID/name as a completed one-shot run. Saving does not implicitly build Silver or Gold; those remain subject to the explicit page buttons. Closing/restarting the app may discard an unsaved Lab result.

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-LAB-001 | The application MUST provide a **Lab** top-level view as the fifth of exactly seven views, between Gold and Export. | Lab is reachable through the single navigation control; it is dedicated to one-shot simulation and does not add nested top-level views. |
| FR-LAB-002 | Lab MUST require the user to select exactly one valid coffee and one valid profile from the persistent Coffee & Profile Database before simulation. | Both choices refresh from the database, identify the selected record/version, and never fall back to embedded catalogs. Invalid or empty catalogs block simulation with an actionable message. |
| FR-LAB-003 | On explicit **Simulate Shot** activation, Lab MUST simulate exactly one shot using the same physical simulation engine and Beanz BaristaMasta Bro model, sensor configuration and invariants used by Data Generator. | The shot has a unique Lab run ID and shot ID (ephemeral unless saved), and an in-memory synthetic user, household, and Beanz BaristaMasta Bro machine context satisfying shot invariants; it has a complete telemetry series and obeys applicable FR-SIM requirements, including the ODE/physical constraints and seeded, per-channel AR(1) sensor noise. Lab exposes or clearly displays the effective seed and simulation settings so a shot can be reproduced. Simulation does not start on page load or merely on changing selections. |
| FR-LAB-004 | For each Lab shot, the application MUST evaluate the current persisted Silver curation/analysis rules and current Gold aggregation rules on the single shot in memory, in that order. | Rule definitions and versions match the active configurations in Silver and Gold; Gold evaluation consumes the one-shot Silver result. The operation MUST NOT rebuild, replace, or mark persisted Silver/Gold layers current, MUST NOT process other Bronze records, and MUST NOT require or silently trigger either page's processing button. Values requiring unavailable multi-shot/group context are explicitly unavailable, not misleading zeroes. |
| FR-LAB-005 | Lab MUST show a shot visualization and a table containing all available data for the selected shot, including telemetry measurements and derived Silver/Gold results. | The visualization uses the applicable conventions in FR-VIZ-002–FR-VIZ-006. The table exposes every sampled sensor measurement, timestamps/phase/targets where available, selected coffee/profile and shot inputs/outcome/summary, and every result emitted by the one-shot Silver/Gold evaluation; synthetic in-memory run/user/household/machine IDs and effective seed are included as context. Unavailable fields and diagnostic-only ground truth are clearly distinguished, and ground truth is not exposed as an ordinary Silver/Gold input. |
| FR-LAB-006 | Lab MUST provide a CSV download for the current one-shot result using the existing aggregate-statistic or individual-sensor-measurement semantics. | The user selects aggregate statistics (one row at shot grain, including available one-shot Silver/Gold scalar outputs) or individual sensor measurements (one row per telemetry sample, with applicable shot-level Silver/Gold outputs repeated or represented using declared columns). Both modes follow the CSV schema, units, keys, UTF-8, RFC 4180 quoting, and numeric formatting in FR-ANA-016, FR-ANA-017 and the CSV schema below; because the shot is ephemeral, the Lab CSV uses `layer=lab` and `run_id=lab_run_id` plus the unique `shot_id`/sample keys, rather than asserting it belongs to Bronze, Silver, or Gold. Each row also carries `fault_mode` and `selected_faults_json` so the selected error-control scope is reproducible without exposing random ground-truth outcomes as ordinary analytics inputs. Export reflects only this Lab shot and does not mutate any layer. |
| FR-LAB-007 | Lab MUST keep each simulated shot ephemeral and MUST NOT persist it to Bronze unless a user explicitly chooses **Save to Bronze as one-shot run**. | The default simulation and download create no persistent run/layer records. If the optional explicit save action is implemented and activated, it creates a uniquely identified, named, completed one-shot Bronze run with its configuration and shot data; it never initiates Silver or Gold processing, and normal explicit deletion applies. |
| FR-LAB-008 | Lab MUST provide explicit user controls for potential shot and measurement errors before **Simulate Shot** activation. | The user can choose **Configured probabilities**, **No potential errors**, or **Selected potential errors**. Configured mode applies the editable probabilities and applicable forced fault; no-error mode injects none; selected mode injects exactly the selected fault IDs and ignores probabilities/forced settings. Options come from editable configuration, invalid/unknown selections are rejected actionably, and `transmission_failure` is excluded because it belongs to Data Generator transmission. Changing controls alone MUST NOT start simulation. |
| FR-LAB-009 | Lab MUST retain the selected error-control mode and fault IDs as reproducibility provenance without weakening ground-truth separation. | The in-memory result displays `fault_control.mode` and `fault_control.selected_faults`; both CSV modes include `fault_mode` and `selected_faults_json`; optional Bronze-save metadata retains the same control. Actual randomly applied faults remain in diagnostic ground truth and are not supplied as ordinary Silver/Gold inputs. No-error and selected modes are deterministic with respect to fault injection, and all physical/sensor bounds remain enforced. |

## 4.7 Silver/Gold/Lab shot visualization and reports

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-VIZ-001 | Silver and Gold MUST provide an in-view detailed shot state showing metadata, inputs, outcome, the resolved database profile version, measured telemetry, and inferred findings; Lab MUST visualize its current simulated shot under FR-LAB-005. | Shot detail remains within Silver or Gold as applicable; missing or disconnected sensor data is shown explicitly rather than interpolated silently. |
| FR-VIZ-002 | The profile and realized shot MUST be overlaid in comparable time-series plots. | Target and actual traces are distinguishable by line style and legend. |
| FR-VIZ-003 | Pressure MUST be red and flow MUST be blue on the primary y-axis, fixed nominally from 0 to 10. | Target pressure is shown only for pressure-controlled phases; target flow only for flow-controlled phases. |
| FR-VIZ-004 | Temperature MUST be green and beverage weight MUST be brown on a secondary y-axis from 0 to 100. | Axis labels include units, and trace-axis associations are unambiguous. |
| FR-VIZ-005 | Phase backgrounds MUST be light blue for flow-controlled and light red for pressure-controlled phases. | Phase boundaries and IDs are visible without obscuring traces. |
| FR-VIZ-006 | The shot view MUST show phase transitions, actual shot duration, final beverage mass, and significant deviations. | Aborted and partial shots render correctly. |
| FR-VIZ-007 | A user MUST be able to generate a downloadable HTML report from current Gold dashboard filters. | The report is a static, print-friendly HTML document and does not require a paid or external service. |
| FR-VIZ-008 | Reports MUST include run identity, generation timestamp, filter definitions, KPI summaries, charts, findings, methodology notes, and representative shot references. | Reports state that data and diagnoses are synthetic/heuristic. |

---


## 4.8 Data Flow view

Data Flow is the seventh top-level view, after Export. It is a read-only visualization of persisted lineage, not an orchestration surface. It traces machine instances and individual shots into received Bronze receipts, Bronze sources into explicit Silver processing executions, and Silver outputs into explicit Gold processing executions. The view references the relevant generation `run_id`, machine/shot/receipt IDs, and Silver/Gold `processing_run_id` values (and comments where present). It presents only stored links: an untransmitted shot, absent layer, or missing manifest is shown as missing/unbuilt rather than represented as a completed edge. Filters or drill-down may scope to one or more generation runs and to a machine/shot, and clicking a node/edge reveals its stable identifiers, status, timestamps, and provenance. Loading, filtering, or refreshing Data Flow MUST NOT trigger processing or mutate any layer.

| ID | Requirement | Acceptance criteria / preconditions and postconditions |
|---|---|---|
| FR-FLOW-001 | The application MUST provide a **Data Flow** top-level view as the seventh view, after Export, using the single navigation control. | Navigation has exactly seven views in the order specified in §1; Data Flow is not a nested state or separate application. |
| FR-FLOW-002 | Data Flow MUST visualize the persisted lineage from individual machine instances and shots to Bronze records, Bronze inputs to Silver processing runs, and Silver inputs to Gold processing runs. | Machine/shot/receipt/layer nodes and connecting edges are derived from persisted records; applicable edges/nodes show generation `run_id` and unique Silver or Gold `processing_run_id`, plus available shot, machine, receipt, and build identifiers. Gold edges identify Silver source processing IDs and any explicitly included Bronze source. |
| FR-FLOW-003 | Data Flow MUST permit inspection of relevant run and processing provenance. | Users can scope/filter by generation run and drill into nodes/edges to view stable IDs, layer/build status, timestamps, source references, and the Silver/Gold user comment when available; missing transmission, unbuilt layer, failed build, or absent provenance is explicitly distinguished and is never fabricated. |
| FR-FLOW-004 | Data Flow MUST remain visualization-only and MUST NOT automatically process or rebuild any data layer. | Page load, refresh, filter changes, and node/edge selection issue read-only queries only; only the explicit Silver and Gold buttons can start their respective processing actions. |

# 5. Nonfunctional requirements

| ID | Requirement | Measurable expectation |
|---|---|---|
| NFR-001 | The application MUST run locally using Python 3.11+, Streamlit, DuckDB, PyArrow/Parquet, Plotly, and pytest or justified equivalents. | Installation and startup work from a virtual environment via documented CLI commands. |
| NFR-002 | Normal operation MUST NOT require internet access, external databases, paid services, real machines, or Bluetooth. | Automated tests and demo generation run offline after dependencies are installed. |
| NFR-003 | The implementation MUST be modular. | Generation, physics, profiles, faults, transmission, storage, analytics, visualization, and UI are separate modules with explicit interfaces. |
| NFR-004 | The system MUST support a typical analytical workload of approximately 100,000 shots at 10 Hz without loading all telemetry into memory. | Queries use predicate pushdown, selected columns, aggregation, and bounded result sets. |
| NFR-005 | UI interactions SHOULD remain responsive on large datasets. | Heavy jobs show progress/status; dashboard queries are cached by run, filters, and data version where safe. |
| NFR-006 | Failed generation or transformation MUST NOT be presented as a complete valid run. | Run status is `configured`, `running`, `completed`, `failed`, or `partial`; errors and completed stages are recorded. |
| NFR-007 | Rebuilding silver/gold data MUST be idempotent. | Reprocessing the same source data does not duplicate curated records or findings; each rebuild is initiated only by the respective explicit page button. |
| NFR-008 | All random behavior MUST derive from explicit, scoped seeded generators. | Adding an analytics chart does not change generated data. |
| NFR-009 | Configuration and validation errors MUST be understandable to non-developers. | Messages identify the field, violated constraint, and corrective action. |
| NFR-010 | The UI MUST provide consistent units, legends, empty states, and accessible labels. | No blank screen or raw traceback is the primary response to empty data or invalid filters. |
| NFR-011 | Synthetic personal data MUST remain pseudonymous. | Stable synthetic user IDs are used for joins; reports do not claim to describe real people. |
| NFR-012 | The code MUST include unit, integration, and UI smoke tests. | At minimum, tests cover profile validation, pressure/flow behavior, phase endings, faults, deduplication, missing data, reproducibility, analytics, and generation-to-dashboard flow. |
| NFR-013 | Setup, operation, architecture, schemas, detector rules, and extension points MUST be documented. | A new developer can generate the demo dataset and reproduce a report using documentation alone. |
| NFR-014 | Future time-series and tabular foundation-model analyzers MUST be supportable without changing the core storage model. | Analytics detectors implement a versioned interface accepting curated shot/tabular inputs and returning standardized findings. |
| NFR-015 | Coffee and profile catalog access MUST be filesystem-backed, offline, and safe for concurrent UI reruns. | Catalog reads validate schemas/IDs; updates are atomic and preserve referenced profile versions; no external service or source-code catalog is required. |

---

# 6. Contextual requirements

| ID | Requirement |
|---|---|
| CR-001 | Beanz is a fictional manufacturer; all people, machines, shots, and locations are synthetic. |
| CR-002 | The application simulates collection of data that may not be observable on real machines, including grind size, dose, tamping quality, and injected ground truth. |
| CR-003 | Analytics normally operate only on data plausibly available to Beanz; diagnostic ground truth is explicitly separated. |
| CR-004 | Version 9.0 is a local, single-user demonstration application. Authentication, authorization, multi-tenancy, and cloud deployment are out of scope. |
| CR-005 | Real-time shot playback, real-time dashboards, physical machine control, and actual Bluetooth scale connectivity are out of scope. |
| CR-006 | Transmission latency need not be modelled. Retries, duplicates, ordering, and missing delivery are in scope. |
| CR-007 | Rule-based findings are decision-support hints, not authoritative service diagnoses. |
| CR-008 | HTML is the only required report format in version 9.0. PDF is out of scope. |
| CR-009 | Foundation-model and machine-learning analysis are future extensions, not version 9.0 acceptance criteria. |
| CR-010 | Parquet is the durable data format; DuckDB is the local query/transformation engine, not a required traditional database service. |

---

# 7. Global constraints, invariants, and processing contracts

| ID | Constraint, invariant, or contract |
|---|---|
| INV-001 | Every household has exactly one machine and at least one user. |
| INV-002 | Every shot references exactly one machine, user, household, and resolved profile version. |
| INV-003 | Profile phases are ordered, non-overlapping, and executed sequentially. |
| INV-004 | Shot telemetry timestamps and elapsed times are monotonically nondecreasing after curation. |
| INV-005 | Cumulative beverage weight cannot decrease in the physical state; sensor noise may create small measured decreases, which must be flagged or handled explicitly. |
| INV-006 | Pressure, flow, temperature, and actuator outputs remain within configured machine/model bounds; Beanz BaristaMasta Bro physical pressure is always in `[0,10]` bar. |
| INV-007 | A shot cannot continue after water depletion unless an explicit partial-flow failure model applies. |
| INV-008 | Bronze records are append-only within a completed run. |
| INV-009 | Silver shot identity is unique on `(run_id, shot_event_id)`. |
| INV-010 | Duplicate deliveries do not increase curated shot counts. |
| INV-011 | Missing transmissions remain missing; they are not silently reconstructed for business analytics. |
| INV-012 | Gold aggregates use silver data and only explicitly selected optional bronze data, and record source layer(s) and detector/analytics configuration version. |
| INV-013 | An inferred finding must not use the ground-truth fault field as an input feature. |
| INV-014 | A generation run cannot start until all configuration and profile constraints pass validation. |
| INV-015 | A completed generation run postcondition is that metadata, generated data, Bronze data, generation counts, and generation status are mutually consistent; Silver and Gold have independent per-layer build states and need not exist until explicitly processed. |
| INV-016 | No Silver or Gold query/build or Export operation may mutate its bronze/silver source data; derived layer writes are confined to their destination layer. |
| INV-017 | At every internal physics step, delivered flow satisfies `Q=ΔP/R_eff` (or the documented equivalent porous-bed form), within numerical tolerance and configured machine bounds, with physical pressure never above the pump's 10-bar maximum. |
| INV-018 | The time integral of delivered volumetric flow reconciles with cumulative beverage mass after the explicitly documented density, retained-water, and drip conventions; physical cumulative mass never decreases. |
| INV-019 | Extracted-solids mass is bounded by `0 ≤ E ≤ M_soluble`; extraction yield is derived from `E/dose` and is monotonically nondecreasing within a shot. |
| INV-020 | `R_eff` and its time derivative are continuous during ordinary extraction and wetting/resistance evolution; discontinuity is permitted only at an explicitly logged channelling event, whose transition rule is documented. |
| INV-021 | For a healthy standard 9-bar puck, pressure/flow behavior is hydraulically consistent: flow after initial pump rise is approximately 1–2 mL/s and ordinarily increases during extraction; a typical 36 g beverage is achievable at roughly 1–10 mL/s over 25–40 s, subject to the selected profile. |
| INV-022 | A channel event is represented as localized bypass flow and must correlate with an abrupt flow increase and reduced EY relative to a matched non-channel counterfactual. |
| INV-023 | For each sensor channel, noise follows the configured seeded AR(1) process with finite pre-clipping stationary variance `σ_c²/(1−φ_c²)`; the applied noise is bounded by its configured channel-specific limit and observations by sensor range (pressure sensor: `[0,10]` bar); identical run seed/configuration reproduces each realization. |
| INV-024 | Every machine instance in a run has `machine_model_id = beanz_baristamasta_bro` (display name **Beanz BaristaMasta Bro**); no alternate machine model or variant is valid. |
| INV-025 | Run deletion is atomic from the user’s perspective: after confirmed completion no child shot, telemetry, or run-layer records/files remain orphaned; cancelled deletion leaves the run unchanged. |
| INV-026 | An export preserves selected run/shot/layer scope and row grain, uses the documented stable keys, units, and formatting, and leaves missing sensor measurements empty rather than silently imputing them. |
| INV-027 | The only top-level UI views are Coffee & Profile Database, Data Generator, Silver, Gold, Lab, Export, and Data Flow, in that order; detail states do not introduce additional views. |
| INV-028 | Every generated shot references a coffee record and profile ID/version that existed in the persistent database when the run began; no in-code coffee/profile catalog can be used for selection. |
| INV-029 | All coffee records and metadata are stored in one shared CSV, with unique stable coffee IDs; optional photos are individual image files in the same directory and are referenced by basename. All profiles are stored together in one shared JSON file, with profile IDs and versions matching their persistent identity; prior profile versions used by shots remain resolvable. |
| INV-030 | Silver is derived only from received Bronze records through the persisted, versioned Silver rules; it cannot generate physical shots or fill in missing transmissions, and is (re)built only by explicit activation of the Silver page's Process Bronze → Silver button. |
| INV-031 | Gold is derived from Silver plus only explicitly configured optional Bronze inputs; its source layers, scope, and versioned aggregation configuration are recorded, and it is (re)built only by explicit activation of the Gold page's Process Silver → Gold button. |
| INV-032 | Exported values and records match the selected persisted source layer(s), runs, shots, filters, and aggregation grain; Export does not rewrite any layer. |
| INV-033 | Each Silver or Gold build retains immutable/reproducible rule/configuration identity and source lineage; changing rules/configuration creates a new build/version rather than silently altering prior lineage, and a build is created only by its respective explicit page button. |
| INV-034 | A Lab simulation is one shot using the same Beanz BaristaMasta Bro physical model, sensor behavior, and shot invariants as the Data Generator; Lab-only behavior does not bypass any physical or measurement bounds. |
| INV-035 | Lab Silver/Gold evaluation uses the active persisted rule versions on only the current Lab shot, in memory; it does not read unrelated Bronze records or create/rebuild persisted Silver or Gold datasets. |
| INV-036 | Lab results are ephemeral and do not enter Bronze, run counts, or persisted layer scopes unless the user explicitly invokes the optional Save to Bronze as one-shot run action; that action never triggers Silver or Gold processing. |
| INV-037 | Every explicit Silver processing activation has exactly one globally unique processing-run ID and one immutable provenance record containing its nullable user comment and execution/source/rule metadata; IDs are never reused across runs, including failed attempts. |
| INV-038 | Every explicit Gold processing activation has exactly one globally unique processing-run ID and one immutable provenance record containing its nullable user comment and execution/source/configuration metadata; IDs are never reused across runs, including failed attempts. |
| INV-039 | Every Data Flow node and edge is backed by persisted machine/shot/receipt/layer-build records and carries the applicable generation run ID and Silver/Gold processing-run provenance ID; the view does not create, infer, or process missing lineage. |
| INV-040 | Lab potential-error injection is explicit and reproducible: no-error mode injects no faults, selected mode injects exactly the selected faults, and the selected control is retained in result/CSV/save provenance without exposing diagnostic ground truth as ordinary analytics input or bypassing physical bounds. |

### Recommended validation limits

Limits MUST be centralized in editable configuration. Initial defaults:

| Parameter | Default constraint |
|---|---|
| Household size | 1–5 people, user-configurable within a broader validated range |
| Phases per profile | 1–6 |
| Brew-water setpoint | 80–100 °C |
| Puck temperature | Physical state bounded to 0–105 °C; normally below brew-water setpoint during extraction |
| Pressure target / realized physical pressure / pressure sensor range | 0–10 bar (0–1.0 MPa); 10 bar is the hard physical maximum achievable by the pump and the pressure-sensor observation range; 9 bar is approximately 0.9 MPa and remains a typical brew target |
| Flow target / realized flow | 0–10 mL/s; healthy 9-bar shots ordinarily begin near 1–2 mL/s and rise as puck resistance changes |
| Healthy extraction yield | 18–24% of dry dose; out-of-range shots remain representable and receive quality flags |
| Dose and basket fill | Positive dose no greater than configured basket capacity; basket volume and headspace are explicit inputs |
| Phase duration | Greater than 0 and no more than 120 seconds |
| Maximum shot duration | 120 seconds |
| Physics integration timestep | Fixed and no greater than 0.010 s; independent of telemetry sampling |
| Sampling rate | Greater than 0; default 10 Hz; not used as the physics solver timestep |
| Sensor noise | Per-channel AR(1), typical `φ=0.7–0.95`; channel-specific `σ` in measurement units; deterministic channel streams from run seed and physically bounded observations |
| Pump rise time constant | 0.5–2.0 s default range, configurable within validated positive bounds |
| Probabilities | `[0,1]` |
| Simulation machine instances | 1–1,000 supported UI range; all use `beanz_baristamasta_bro` (Beanz BaristaMasta Bro) |
| Beverage target | Greater than 0 and within a configurable safe maximum; standard example 36 g |
| Standard-shot consistency | Typical 36 g beverage in 25–40 s with realized flow remaining consistent with pressure and resistance |

---

# 8. Required example data

These examples define starter profile records that MUST be stored together in the single shared JSON file in the profile database and validated by the same code used for every stored or automatically created profile. The YAML snippets below are for readability only; persisted profile records use the JSON structure specified in Section 4.1, and generation reads those persisted records rather than embedded example constants.

### 8.1 Fixed 9-bar profile

```yaml
profile_id: default_fixed_9_bar
name: Fixed 9 Bar
phases:
  - phase_id: extraction
    control_mode: pressure
    temperature_c: 92
    pressure_start_bar: 9
    pressure_end_bar: 9
    end_conditions:
      - type: elapsed_time
        operator: ">="
        value: 28
shot_end_conditions:
  - type: beverage_weight
    operator: ">="
    value: 36
  - type: elapsed_time
    operator: ">="
    value: 40
```

### 8.2 Flow pre-infusion and declining-pressure profile

```yaml
profile_id: default_flow_decline
name: Flow Pre-infusion with Declining Pressure
phases:
  - phase_id: preinfusion
    control_mode: flow
    temperature_c: 92
    flow_start_ml_s: 2
    flow_end_ml_s: 2
    end_conditions:
      - type: elapsed_time
        operator: ">="
        value: 5
  - phase_id: declining_pressure
    control_mode: pressure
    temperature_c: 92
    pressure_start_bar: 9
    pressure_end_bar: 4
    end_conditions:
      - type: elapsed_time
        operator: ">="
        value: 20
shot_end_conditions:
  - type: beverage_weight
    operator: ">="
    value: 36
  - type: elapsed_time
    operator: ">="
    value: 45
```

### 8.3 Standard shot context

```yaml
dose_g: 17
target_beverage_g: 36
target_ratio: 2.0
typical_duration_s: [25, 40]
default_temperature_c: 92
default_pressure_bar: 9
basket_volume_ml: 25
basket_fill_fraction: derived_from_dose_and_packed_bed_geometry
initial_headspace_ml: basket_volume_ml_minus_packed_bed_volume
initial_puck_saturation_fraction: 0.0
normal_puck_initial_flow_ml_s_at_9_bar: [1, 2]
normal_puck_flow_trend: rises_as_resistance_evolves
puck_bed_porosity: configured_synthetic_value
coffee_bulk_density_g_ml: configured_synthetic_value
headspace_reference_ml: configured_synthetic_value
healthy_extraction_yield_percent: [18, 24]
physics_timestep_s: 0.005
telemetry_sampling_rate_hz: 10
grind_size: configured_synthetic_value
coffee_type: configured_synthetic_value
```

---

# 9. Minimum logical data model

Physical file layouts may vary, but the following information MUST be represented.

| Dataset | Essential fields |
|---|---|
| Runs | Run ID, name, seed, configuration, status, schema/app versions, timestamps, counts |
| Households | Household ID, size, city, region, synthetic coordinates |
| Users | User ID, household ID, synthetic name, experience, behavior/preferences |
| Machines | Machine ID, household ID, fixed model ID `beanz_baristamasta_bro` (display name **Beanz BaristaMasta Bro**), installation date, health parameters |
| Coffees | Database coffee ID, roaster, name, roast degree/scale, origin, optional photo reference, and model-relevant attributes |
| Profiles | Database profile ID/version, origin/classification, phase definitions, ending conditions, and edit/version history |
| Shots | Shot/event ID, user/machine/profile/coffee references, timestamps, inputs, outcome, summary metrics |
| Shot telemetry | Shot ID, sequence, elapsed time, phase, targets, pressure, flow, temperature, weight, quality flags |
| Ground truth | Shot ID, injected faults, latent physical state, preparation parameters, diagnostic-only metadata |
| Bronze transmissions | Receipt ID, shot/event ID, batch ID, payload, arrival sequence, ingestion metadata |
| Quarantine | Receipt ID, validation errors, payload reference, processing timestamp |
| Findings | Finding ID, shot/entity ID, detector/version, type, severity, score, evidence, recommendation |
| Dial-in sequences | Sequence ID, user ID, ordered shot IDs, start/end, sweet-spot result, attempt count |
| Silver rule configuration | Rule-set ID/version, schema version, rule IDs/types, parameters, enablement, precedence, effective dates, validation metadata |
| Gold aggregation configuration | Configuration ID/version, source layer(s), grain, dimensions, measures, filters, denominators, schema version |
| Silver build provenance | Globally unique processing-run ID, selected run scope, nullable user comment, source Bronze IDs/hashes, Silver rule-set ID/version/hash, timestamps, status, counts/errors; immutable record per explicit button activation |
| Gold build provenance | Globally unique processing-run ID, selected run scope, nullable user comment, Silver/optional Bronze source versions/hashes, Gold configuration ID/version/hash, timestamps, status, counts/errors; immutable record per explicit button activation |
| Silver/Gold build outputs | Build ID, source layer versions/hashes, rule/configuration version, output schema/version, timestamps, status, counts |
| Ephemeral Lab shot result | Lab run/shot IDs, effective seed and simulation configuration, selected coffee/profile IDs and versions, synthetic context IDs, complete shot inputs/outcome/summary and telemetry, potential-error mode/selected fault IDs, active Silver/Gold rule versions, one-shot evaluation outputs, and export metadata; held in memory unless explicitly saved to Bronze as a one-shot run |

---

# 10. Software qualities

| Quality | Brief description |
|---|---|
| Plausibility | Simulated physics and behavior are coherent enough to produce meaningful extraction patterns. |
| Reproducibility | Seeds and versioned configuration allow generated runs and analyses to be recreated. |
| Modularity | Physics, behavior, transmission, storage, analytics, and UI can evolve independently. |
| Scalability | Batch writes and DuckDB queries support large telemetry datasets without full in-memory loading. |
| Traceability | Every KPI and finding can be traced to curated shots and, where appropriate, raw receipts. |
| Explainability | Heuristic findings provide evidence and rules rather than opaque labels. |
| Data integrity | Validation, deduplication, stable identities, and idempotent processing prevent silent corruption. |
| Usability | Database, generation, curation, analytics, Lab, and export workflows are accessible through the exactly seven named Streamlit views. |
| Observability | Run status, validation counts, processing errors, and data completeness are visible. |
| Extensibility | Profiles are created/edited as database records; new faults, detectors, and future foundation-model analyzers can be added through stable interfaces. |
| Offline capability | After installation, generation, storage, visualization, and reporting work without external services. |
| Testability | Deterministic components and explicit contracts permit focused unit and end-to-end tests. |

---

# 11. User stories

## US-01 — Generate a representative customer fleet

**As a** simulation operator,  
**I want** to configure households, Beanz BaristaMasta Bro machine instances, dates, behavior, profiles, and faults,  
**so that** I can generate a realistic synthetic month of Beanz data.

**Acceptance criteria:**
1. Household-size range and Beanz BaristaMasta Bro machine-instance count are validated before execution.
2. Generation runs without real-time delays.
3. A named run is persisted with its seed and effective configuration.
4. Generation and Bronze counts reconcile when generation completes. Silver and Gold counts reconcile to their declared inputs only after their respective explicit processing actions; unbuilt layers are reported as unbuilt, not as failed generation or zero-count completed builds.
5. Repeating the run with the same seed reproduces business-level generated and Bronze data. This action does not build Silver or Gold; identical Silver/Gold results are verified separately after explicitly processing with identical sources and configurations.

## US-02 — Compare normal and faulty extraction

**As a** simulation operator,  
**I want** to inject channelling, leakage, water depletion, or sensor degradation,  
**so that** I can verify that faults produce recognizable but realistic telemetry.

**Acceptance criteria:**
1. Fault probabilities can be set independently.
2. A selected fault affects telemetry according to a documented mechanism.
3. Ground truth is available only through diagnostics.
4. Analytics infer issues from telemetry and observable metadata, not ground truth.

## US-03 — Simulate imperfect data collection

**As a** data engineer,  
**I want** retries, duplicates, out-of-order delivery, and missing transmissions,  
**so that** I can test the robustness of the data pipeline.

**Acceptance criteria:**
1. Bronze preserves duplicates and arrival order.
2. Silver deduplicates shot events and sorts telemetry.
3. Missing shots remain absent from curated business data.
4. Completeness metrics explain discrepancies.
5. After the user explicitly activates Process Bronze → Silver, repeating that action with the same sources/rules does not create duplicates; generation itself does not initiate Silver or Gold processing.

## US-04 — Explore company performance

**As a** Beanz business analyst,  
**I want** filterable KPIs and trends,  
**so that** I can understand fleet usage, extraction outcomes, and data quality.

**Acceptance criteria:**
1. Filters consistently affect KPIs, charts, tables, and reports.
2. KPIs expose definitions and denominators.
3. Empty selections produce a helpful empty state.
4. The analyst can drill from an aggregate to contributing shots.

## US-05 — Understand profile popularity and customization

**As a** product manager,  
**I want** to compare default and custom profile usage,  
**so that** I can identify popular profiles and unusual user preferences.

**Acceptance criteria:**
1. Popularity can be analyzed by user group, household size, geography, and time.
2. Custom profiles are identifiable without assuming they are faulty.
3. Profile definitions and versions are accessible from shot drill-down.
4. Users with distinctive profile behavior can be identified.

## US-06 — Investigate a suspicious shot

**As a** service analyst,  
**I want** to overlay target and actual extraction telemetry,  
**so that** I can understand why a shot deviated.

**Acceptance criteria:**
1. Colors, axes, units, phase backgrounds, and line styles follow FR-VIZ-002 through FR-VIZ-006.
2. Target pressure and flow appear only in their applicable control modes.
3. Metadata and findings explain relevant context.
4. Missing scale or sensor data is visibly identified.
5. Findings include evidence and recommended action.

## US-07 — Analyze geographic usage

**As a** regional business analyst,  
**I want** an offline-capable map of Austrian users and shot activity,  
**so that** I can compare Vienna with other cities and drill into local users.

**Acceptance criteria:**
1. Map aggregation supports active users and shot count.
2. Zooming or selecting geography enables finer inspection.
3. User selection leads to shots and profiles.
4. No real addresses or external tile service are required.

## US-08 — Study grind-size dial-in behavior

**As a** product researcher,  
**I want** to group temporally adjacent shots from the same user,  
**so that** I can observe adjustments and estimate attempts to reach a sweet spot.

**Acceptance criteria:**
1. Sequence time-gap and sweet-spot rules are configurable and visible.
2. Shots are ordered and display grind, dose, profile, and outcome progression.
3. Attempt-count aggregates include median/mean and sequence counts.
4. Users who never reach the sweet spot are handled explicitly.
5. Individual sequences can be inspected from the aggregate.

## US-09 — Generate a management report

**As a** manager,  
**I want** a static HTML report based on the current analysis,  
**so that** I can share a reproducible snapshot.

**Acceptance criteria:**
1. Report filters and run identity are included.
2. KPIs, charts, findings, methodology, and representative shot references are present.
3. The report is downloadable and print-friendly.
4. It works without paid services and labels all content as synthetic.

## US-10 — Extend analytics with future models

**As a** data scientist,  
**I want** standardized access to curated time series and tabular aggregates,  
**so that** I can later add time-series or tabular foundation models.

**Acceptance criteria:**
1. Detectors use a common versioned interface.
2. Model outputs can use the standard finding schema.
3. Existing bronze/silver schemas need not be redesigned to add a detector.
4. Rule-based and future model-based findings remain distinguishable.

---

## US-11 — Experiment with one espresso shot in Lab

**As a** coffee developer or service analyst,  
**I want** to choose a database coffee and profile, control potential shot/measurement errors, simulate one shot, and inspect the telemetry and current Silver/Gold rule results,  
**so that** I can quickly evaluate normal and faulty extractions without generating a fleet or rebuilding persisted analytics layers.

**Acceptance criteria:**
1. Exactly one valid database coffee and one valid profile version are required; the shot uses the shared Beanz BaristaMasta Bro simulator and AR(1) sensor-noise behavior.
2. The chart follows the shared shot visualization conventions, and the table shows all available shot telemetry, inputs, summaries, and in-memory Silver/Gold results.
3. The active persisted Silver and Gold rule versions are applied to this shot only, in order; unavailable multi-shot aggregates are labelled unavailable. No persisted layer build is invoked.
4. The shot is ephemeral by default; only an explicit Save to Bronze action can persist it as a one-shot run.
5. Aggregate-statistic and individual-sensor-measurement CSV downloads follow the existing CSV contract and contain only the Lab shot and its results.
6. The user can select configured probabilities, no potential errors, or exactly selected potential errors; changing these controls does not simulate until **Simulate Shot** is activated.
7. No-error mode injects no faults and selected mode injects exactly the chosen faults despite conflicting configured probabilities/forced settings. The mode and selected IDs appear in the result, both CSVs, and optional Bronze-save metadata, while random outcomes remain diagnostic-only.


## US-12 — Trace data through the layers

**As a** data engineer or analyst,  
**I want** to visualize the path from machines and shots through Bronze, Silver runs, and Gold runs,  
**so that** I can understand exactly which explicit processing executions and user comments produced a persisted result.

**Acceptance criteria:**
1. Data Flow is the seventh navigation view and shows generation run, machine/shot/receipt, Silver processing-run, and Gold processing-run identities wherever records exist.
2. Each explicit Silver and Gold run can carry its own optional free-text comment, retained alongside its unique processing-run ID and visible in its layer’s last-run status and Data Flow details.
3. Missing transmissions and unbuilt/failed layers are shown distinctly; the visualization never invents links.
4. Loading, filtering, or inspecting the graph does not execute Bronze-to-Silver or Silver-to-Gold processing.

## 12. End-to-end acceptance scenario

Version 9.0 is acceptable when a fresh offline installation can complete the following:

1. Start Streamlit from a virtual environment using documented commands and confirm the single navigation control exposes exactly seven views in order: Coffee & Profile Database, Data Generator, Silver, Gold, Lab, Export, Data Flow.
2. Open Coffee & Profile Database and confirm stored coffee/profile records are listed; create or edit records and verify all coffees persist as rows in one shared CSV and all profiles persist in one shared JSON file after restart, with optional coffee photos stored as individual image files in the same directory.
3. Load the supplied demo configuration with:
   - At least 100 machine instances, all of the sole supported model, Beanz BaristaMasta Bro (`beanz_baristamasta_bro`).
   - One simulated month.
   - 10 Hz telemetry.
   - Vienna-weighted Austrian geography.
   - Database-stored starter and user-created profiles.
   - Enabled faults.
   - Duplicates, retries, out-of-order arrivals, and missing transmissions.
4. Generate and persist the run without manual intervention; all coffee/profile assignments resolve to catalog IDs and versions.
5. Restart the application and reopen the run.
6. After generation, verify that only Bronze was written and that Silver/Gold were not automatically built. In Silver, inspect bronze receipts and completeness/quarantine metrics, view the active rules, edit/validate and persist rule configuration, preview a bounded sample, explicitly activate **Process Bronze → Silver**, and verify deduplication, chronological telemetry, source lineage, status/last-run details including its unique processing-run ID and the optional comment supplied for that execution, and that missing transmissions are not recreated. Confirm page load and generation completion do not trigger processing.
7. In Silver, verify rule-governed user/household and shot curation, finding evidence/rule provenance, and that ground truth is not used by default analysis.
8. In Gold, select silver alone and then silver with optional bronze inputs; explicitly activate **Process Silver → Gold** for each selected source scope to build the documented per-coffee, per-profile, per-user, and time-period aggregates, then verify their source/configuration manifests, status/last-run details including its unique processing-run ID and the optional comment supplied for each execution, and reproducibility. Confirm page load and Silver build completion do not automatically trigger Gold processing.
9. Filter Gold by city, household size, database profile, and inferred issue; drill from an aggregate/finding to an individual shot and inspect the target/actual visualization and a multi-shot grind-size dial-in sequence.
10. Generate an HTML report matching active Gold filters.
11. Repeat generation with the same configuration and seed and verify the documented deterministic fields, including identical per-channel sensor-noise realizations.
12. Verify generated machines all identify as Beanz BaristaMasta Bro; confirm deletion of a test run from the Data Generator view and verify associated child data are removed, then cancel deletion of another run and verify it remains unchanged.
13. In Export, select runs and/or shots, choose bronze, silver, and gold scopes (including subsets), export aggregate-statistic and individual-sensor-measurement CSVs, and verify layer provenance, row scope, headers, units, decimal formatting, and missing-value handling. Where offered, verify Parquet export preserves schema and scope.
14. In Lab, select a database coffee and profile, simulate one Beanz BaristaMasta Bro shot, and verify that the same physical simulator, invariants, and seeded AR(1) sensor-noise behavior are used. Exercise all three potential-error modes: confirm configured mode follows the editable probabilities/applicable forced fault, no-error mode injects no faults despite conflicting settings, and selected mode injects exactly the chosen faults. Verify that changing controls alone does not simulate and that `transmission_failure` is not offered as a Lab fault. Inspect the chart and complete shot-data table, including telemetry and outputs of the current Silver and Gold rules evaluated only for that shot in memory; confirm no whole-layer rebuild occurs and the shot is not written to Bronze by default. Download both aggregate-statistic and individual-sensor-measurement CSV modes and verify their formatting, content, `fault_mode`, and `selected_faults_json`. If the explicit Save to Bronze control is used, verify it creates a distinct named one-shot Bronze run with the same fault-control metadata and still does not auto-process Silver or Gold.
15. Open Data Flow and trace selected machines/shots through Bronze, Silver, and Gold. Verify that each layer node/edge references the persisted generation run and correct Silver/Gold processing-run IDs, comments are visible, and missing/unbuilt/failed data is not fabricated. Refresh, filter, and inspect the view and confirm no layer processing occurs.
16. Run the automated test suite successfully.
