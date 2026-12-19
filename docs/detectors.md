# Detector and dial-in rules

## Common finding contract

`beanz.detectors.Detector` is the versioned extension interface. It accepts curated shot/tabular batches and returns `Finding` objects containing shot/entity identity, issue type, category, severity, explanatory score, evidence, and recommended action. `analysis_method` is `rule_based` for version 1.0 and can distinguish future foundation-model output.

Default business detectors read silver shot summaries only. They do not read `ground_truth`, injected fault labels, latent extracted solids, or diagnostic traces. Every finding is an inference, not a certain diagnosis.

## Editable version 1.0 rules

Thresholds are in `config/default.json` under `analytics` and are persisted with each run.

| Issue | Observable rule | Typical category | Action |
|---|---|---|---|
| Suspected channelling | Flow-surge ratio exceeds `channel_flow_surge_ratio` and maximum flow is elevated | Multiple possible causes | Inspect puck preparation and Beans Model T flow path; compare a matched normal shot |
| Pressure instability | Pressure standard deviation exceeds `pressure_std_threshold_bar` | Suspected machine fault | Check pump and pressure-sensor stability |
| Suspected scale disconnection | Missing-weight fraction exceeds `missing_weight_threshold` | Suspected machine fault | Check scale connectivity; preserve missing values |
| Abnormal shot duration | Duration is outside configured short/long limits or ends at safety/water depletion | Multiple possible causes | Review dose, grind, water, and profile ending conditions |
| Beverage-ratio deviation | Final observed beverage/dose ratio is outside the configured sweet-spot ratio range | Suspected user/preparation error | Review the next dial-in adjustment |
| Temperature anomaly | Mean observed temperature is outside configured bounds | Suspected machine fault | Inspect warm-up and temperature sensing |

Scores are bounded to `[0,1]` and evidence contains the actual rule inputs and thresholds. Ambiguous evidence is labelled as multiple possible causes rather than forced into a machine or user diagnosis.

## Dial-in sequences

Shots are ordered by timestamp and shot ID within each synthetic user. A new sequence starts when the gap from the previous shot exceeds `max_dial_in_gap_hours`. Sequences shorter than `min_sequence_shots` are omitted.

The configurable observable sweet spot requires:

- Beverage ratio within `sweet_spot_ratio_min` and `sweet_spot_ratio_max`.
- Duration within `sweet_spot_duration_min_s` and `sweet_spot_duration_max_s`.
- `successful` outcome.

`attempts_to_sweet_spot` is the one-based position of the first qualifying shot. Sequences that never qualify have `sweet_spot_reached = false`, `censored = true`, and a null attempt result; they are never counted as zero attempts. Aggregate UI statistics compute mean/median only for reached sequences and report censored sequences separately.

## Reproducibility

Gold construction resets derived gold datasets, streams silver shots, and uses deterministic finding/sequence identities. Daily aggregates, profile popularity, findings, and dial-in sequences use silver only. Identical silver input and analytics configuration therefore reproduce identical gold content, excluding explicit processing/report timestamps.
