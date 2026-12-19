# Silver/Gold rules, detectors, and manifests

## Versioned rule configuration

`data/rules/silver_rules.json` and `data/rules/gold_rules.json` are editable UTF-8 configuration documents with schema versions, stable IDs, versions, and UTC update timestamps. Updates are validated and atomic. Each edit increments the configuration version and preserves the previous document under `data/rules/history/`.

Silver rules declare rule ID, type, rule version, enablement, precedence, inputs, outputs, null/invalid treatment, parameters, and optional effective timestamps. Required enabled rules cover payload validation, normalization, entity resolution, canonical shot identity, and telemetry ordering. Optional quality, shot-analysis, and dial-in rules can be disabled explicitly. Canonical identity remains `(run_id, shot_event_id)` with first-valid-arrival deduplication, and `elapsed_time_s` remains the first telemetry ordering key. Ordinary analysis rules must set `ground_truth` to `false`.

The Silver view validates edits, previews their validation/deduplication/entity/finding effects on a bounded receipt sample without writing, and saves new versions without processing data. Only the separate **Process Bronze → Silver** button builds from the persisted active document, with an optional comment for that attempt.

Gold configuration declares `source_layers`, grains, measures, filters, denominator definitions, and sweet-spot criteria. Silver is required. Bronze is used only when explicitly present in `source_layers`; receipt filters likewise require Bronze. Supported default grains are run, coffee, profile, synthetic user, time period, region, household, household size, and machine. Receipt measures remain null when Bronze is not selected.

## Common finding contract

`beanz.detectors.Detector` is the versioned extension interface. It accepts curated shot/tabular batches and returns `Finding` objects containing shot/entity identity, issue type, category, severity, explanatory score, evidence, and recommended action. `analysis_method` is `rule_based` for version 1.0 and can distinguish future foundation-model output.

Silver detectors read curated silver shot summaries only. They do not read `ground_truth`, injected fault labels, latent extracted solids, or diagnostic traces. Findings include detector ID/version, Silver rule-set ID/version/rule ID, source layer, and source receipt IDs. Every finding is an inference, not a certain diagnosis.

## Editable Silver detector rules

Thresholds are parameters of the `shot_analysis` rule in `silver_rules.json` and are snapshotted into each build manifest.

| Issue | Observable rule | Typical category | Action |
|---|---|---|---|
| Suspected channelling | Flow-surge ratio exceeds `channel_flow_surge_ratio` and maximum flow is elevated | Multiple possible causes | Inspect puck preparation and Beanz BaristaMasta Bro flow path; compare a matched normal shot |
| Pressure instability | Pressure standard deviation exceeds `pressure_std_threshold_bar` | Suspected machine fault | Check pump and pressure-sensor stability |
| Suspected scale disconnection | Missing-weight fraction exceeds `missing_weight_threshold` | Suspected machine fault | Check scale connectivity; preserve missing values |
| Abnormal shot duration | Duration is outside configured short/long limits or ends at safety/water depletion | Multiple possible causes | Review dose, grind, water, and profile ending conditions |
| Beverage-ratio deviation | Final observed beverage/dose ratio is outside the configured ratio range | Suspected user/preparation error | Review the next dial-in adjustment |
| Temperature anomaly | Mean observed temperature is outside configured bounds | Suspected machine fault | Inspect warm-up and temperature sensing |

Scores are bounded to `[0,1]` and evidence contains actual rule inputs and thresholds. Ambiguous evidence is labelled as multiple possible causes rather than forced into a machine or user diagnosis.

## Silver sequences and Gold sweet spots

The Silver `dial_in_sequences` rule orders shots by timestamp and shot ID within each synthetic user. A new sequence starts when the gap exceeds `max_gap_hours`; sequences shorter than `min_shots` are omitted. Silver stores sequence membership and rule lineage, not a business sweet-spot verdict.

Gold applies its own versioned `sweet_spot` configuration to those members:

- Beverage ratio within `ratio_min` and `ratio_max`.
- Duration within `duration_min_s` and `duration_max_s`.
- The configured outcome, normally `successful`.

`attempts_to_sweet_spot` is the one-based position of the first qualifying shot. Sequences that never qualify have `sweet_spot_reached = false`, `censored = true`, and a null attempt result; they are never counted as zero attempts. Gold stores these business results in `dial_in_summary` and reports mean/median attempts only for reached sequences plus a separate censored count.

## Build manifests and reproducibility

Every explicit Silver/Gold activation writes an immutable `runs/<run_id>/manifests/<layer>_builds/<processing_run_id>.json` attempt record containing its globally unique UUID, nullable `user_comment`, start/end UTC, status, selected source scope, source identities/hashes, exact rule/configuration content and identity/version/hash, counts, and errors. Failed and aborted activations receive records too. Current successful build pointers are stored separately from latest-attempt pointers, and earlier records are never rewritten by edits or reruns.

Successful output also writes `runs/<run_id>/manifests/<layer>/<build_id>.json` containing:

- Build ID, run scope, layer, status, build timestamp, and schema version.
- Exact configuration content and its SHA-256 hash.
- Input dataset/layer versions, file paths, sizes, and SHA-256 hashes, plus a combined input hash.
- Output schema versions, output file lineage, and counts.

The build ID is deterministic from run/layer, exact configuration, and input lineage. Identical inputs and configuration reproduce the same build ID and records, excluding build timestamps, but each explicit activation still has a new processing-run UUID. Changed rules, filters, source layers, or inputs create a new build ID while prior manifests remain immutable. Silver inputs are Bronze receipts only. Gold inputs are the current successful Silver datasets plus Bronze receipts only when explicitly selected. Failed/aborted processing restores prior derived output and does not point current metadata at the failed attempt. Export, Lab, and Data Flow operations do not create builds or mutate any source layer.
