from __future__ import annotations

import pyarrow as pa

from beanz import SCHEMA_VERSION


def _schema(fields: list[tuple[str, pa.DataType]]) -> pa.Schema:
    return pa.schema([pa.field(name, kind, nullable=True) for name, kind in fields] + [pa.field("schema_version", pa.int64(), nullable=False)])


SCHEMAS = {
    "households": _schema([
        ("household_id", pa.string()), ("household_size", pa.int64()), ("city", pa.string()),
        ("region", pa.string()), ("latitude", pa.float64()), ("longitude", pa.float64()),
    ]),
    "users": _schema([
        ("user_id", pa.string()), ("household_id", pa.string()), ("synthetic_name", pa.string()),
        ("experience", pa.string()), ("shots_per_day_preference", pa.float64()),
        ("preferred_coffee_id", pa.string()), ("custom_profile_affinity", pa.float64()),
        ("morning_preference", pa.float64()), ("weekend_preference", pa.float64()),
    ]),
    "machines": _schema([
        ("machine_id", pa.string()), ("household_id", pa.string()), ("machine_model_id", pa.string()),
        ("machine_model_name", pa.string()), ("installation_date", pa.string()), ("health_state", pa.string()),
        ("pump_health", pa.float64()), ("sensor_health", pa.float64()),
    ]),
    "user_profile_assignments": _schema([
        ("user_id", pa.string()), ("profile_id", pa.string()), ("profile_version", pa.int64()),
        ("profile_name", pa.string()), ("profile_origin", pa.string()), ("selection_weight", pa.float64()),
    ]),
    "shots": _schema([
        ("run_id", pa.string()), ("shot_event_id", pa.string()), ("shot_id", pa.string()),
        ("shot_timestamp_utc", pa.string()), ("shot_date", pa.string()), ("household_id", pa.string()),
        ("user_id", pa.string()), ("machine_id", pa.string()), ("machine_model_id", pa.string()),
        ("profile_id", pa.string()), ("profile_version", pa.int64()), ("profile_name", pa.string()),
        ("profile_origin", pa.string()), ("coffee_id", pa.string()), ("coffee_name", pa.string()),
        ("roast_degree", pa.string()), ("roast_scale", pa.string()), ("origin", pa.string()),
        ("outcome", pa.string()), ("end_reason", pa.string()), ("duration_s", pa.float64()),
        ("dose_g", pa.float64()), ("grind_size_um", pa.float64()), ("target_beverage_g", pa.float64()),
        ("final_beverage_g", pa.float64()), ("beverage_ratio", pa.float64()), ("max_pressure_bar", pa.float64()),
        ("mean_pressure_bar", pa.float64()), ("pressure_std_bar", pa.float64()), ("max_flow_ml_s", pa.float64()),
        ("mean_flow_ml_s", pa.float64()), ("mean_temperature_c", pa.float64()), ("flow_surge_ratio", pa.float64()),
        ("missing_weight_fraction", pa.float64()), ("phase_count", pa.int64()), ("final_phase_holding", pa.bool_()),
        ("quality_flags", pa.string()), ("source_receipt_ids_json", pa.string()),
        ("silver_rule_set_id", pa.string()), ("silver_rule_set_version", pa.int64()),
    ]),
    "telemetry": _schema([
        ("run_id", pa.string()), ("shot_event_id", pa.string()), ("shot_id", pa.string()),
        ("shot_date", pa.string()), ("sample_index", pa.int64()), ("timestamp_utc", pa.string()),
        ("elapsed_time_s", pa.float64()), ("phase_id", pa.string()), ("phase_sequence", pa.int64()),
        ("control_mode", pa.string()), ("pressure_target_bar", pa.float64()), ("flow_target_ml_s", pa.float64()),
        ("temperature_target_c", pa.float64()), ("pressure_bar", pa.float64()), ("flow_ml_s", pa.float64()),
        ("temperature_c", pa.float64()), ("beverage_weight_g", pa.float64()), ("quality_flags", pa.string()),
    ]),
    "generated_shots": _schema([
        ("run_id", pa.string()), ("shot_event_id", pa.string()), ("shot_id", pa.string()),
        ("shot_timestamp_utc", pa.string()), ("shot_date", pa.string()), ("household_id", pa.string()),
        ("user_id", pa.string()), ("machine_id", pa.string()), ("machine_model_id", pa.string()),
        ("profile_id", pa.string()), ("profile_version", pa.int64()), ("coffee_id", pa.string()),
        ("transmission_status", pa.string()), ("payload_sha256", pa.string()),
    ]),
    "receipts": _schema([
        ("receipt_id", pa.string()), ("run_id", pa.string()), ("shot_event_id", pa.string()),
        ("batch_id", pa.string()), ("arrival_sequence", pa.int64()), ("received_at_utc", pa.string()),
        ("retry_number", pa.int64()), ("payload_json", pa.string()),
    ]),
    "quarantine": _schema([
        ("receipt_id", pa.string()), ("run_id", pa.string()), ("shot_event_id", pa.string()),
        ("reason", pa.string()), ("payload_json", pa.string()), ("processing_timestamp_utc", pa.string()),
    ]),
    "ground_truth": _schema([
        ("run_id", pa.string()), ("shot_event_id", pa.string()), ("faults_json", pa.string()),
        ("original_inputs_json", pa.string()), ("effective_inputs_json", pa.string()),
        ("basket_fill_fraction", pa.float64()), ("headspace_ml", pa.float64()), ("soluble_mass_g", pa.float64()),
        ("extracted_solids_g", pa.float64()), ("extraction_yield_percent", pa.float64()),
        ("physical_final_beverage_g", pa.float64()), ("cumulative_water_g", pa.float64()),
        ("retained_water_g", pa.float64()), ("leaked_water_g", pa.float64()),
        ("final_saturation_fraction", pa.float64()), ("final_puck_temperature_c", pa.float64()),
        ("final_resistance_pa_s_m3", pa.float64()), ("final_r_bed_pa_s_m3", pa.float64()),
        ("final_r_extract_pa_s_m3", pa.float64()), ("final_r_dry_pa_s_m3", pa.float64()),
        ("channel_events_json", pa.string()), ("physics_timestep_s", pa.float64()),
        ("telemetry_sampling_rate_hz", pa.float64()), ("internal_step_count", pa.int64()),
    ]),
    "latent_telemetry": _schema([
        ("run_id", pa.string()), ("shot_event_id", pa.string()), ("sample_index", pa.int64()),
        ("elapsed_time_s", pa.float64()), ("phase_id", pa.string()), ("pressure_bar", pa.float64()),
        ("flow_ml_s", pa.float64()), ("temperature_c", pa.float64()), ("beverage_weight_g", pa.float64()),
        ("extracted_solids_g", pa.float64()), ("saturation_fraction", pa.float64()),
        ("resistance_pa_s_m3", pa.float64()), ("r_bed_pa_s_m3", pa.float64()),
        ("r_extract_pa_s_m3", pa.float64()), ("r_dry_pa_s_m3", pa.float64()),
        ("channel_active", pa.bool_()), ("channel_fraction", pa.float64()),
        ("cumulative_water_g", pa.float64()), ("retained_water_g", pa.float64()), ("leaked_water_g", pa.float64()),
    ]),
    "findings": _schema([
        ("finding_id", pa.string()), ("run_id", pa.string()), ("shot_event_id", pa.string()),
        ("entity_id", pa.string()), ("detector_id", pa.string()), ("detector_version", pa.string()),
        ("analysis_method", pa.string()), ("issue_type", pa.string()), ("category", pa.string()), ("severity", pa.string()),
        ("score", pa.float64()), ("evidence_json", pa.string()), ("recommendation", pa.string()),
        ("source_layer", pa.string()), ("rule_set_id", pa.string()), ("rule_set_version", pa.int64()),
        ("rule_id", pa.string()), ("source_receipt_ids_json", pa.string()),
    ]),
    "daily_aggregates": _schema([
        ("run_id", pa.string()), ("shot_date", pa.string()), ("region", pa.string()), ("city", pa.string()),
        ("profile_id", pa.string()), ("coffee_id", pa.string()), ("shot_count", pa.int64()),
        ("active_users", pa.int64()), ("active_machines", pa.int64()), ("beverage_g", pa.float64()),
        ("mean_duration_s", pa.float64()), ("successful_shots", pa.int64()), ("deviating_shots", pa.int64()),
        ("aborted_shots", pa.int64()), ("failed_shots", pa.int64()), ("detector_version", pa.string()),
    ]),
    "profile_popularity": _schema([
        ("run_id", pa.string()), ("profile_id", pa.string()), ("profile_version", pa.int64()),
        ("profile_name", pa.string()), ("profile_origin", pa.string()), ("shot_count", pa.int64()),
        ("active_users", pa.int64()), ("detector_version", pa.string()),
    ]),
    "dial_in_sequences": _schema([
        ("sequence_id", pa.string()), ("run_id", pa.string()), ("user_id", pa.string()),
        ("started_at_utc", pa.string()), ("ended_at_utc", pa.string()), ("shot_ids_json", pa.string()),
        ("shot_count", pa.int64()), ("sweet_spot_reached", pa.bool_()),
        ("attempts_to_sweet_spot", pa.int64()), ("censored", pa.bool_()), ("detector_version", pa.string()),
        ("rule_set_id", pa.string()), ("rule_set_version", pa.int64()),
    ]),
    "gold_aggregates": _schema([
        ("run_id", pa.string()), ("grain", pa.string()), ("coffee_id", pa.string()), ("coffee_name", pa.string()),
        ("profile_id", pa.string()), ("profile_version", pa.int64()), ("profile_name", pa.string()),
        ("profile_origin", pa.string()), ("user_id", pa.string()), ("shot_date", pa.string()),
        ("region", pa.string()), ("city", pa.string()), ("household_id", pa.string()),
        ("household_size", pa.int64()), ("machine_id", pa.string()), ("latitude", pa.float64()),
        ("longitude", pa.float64()), ("shot_count", pa.int64()), ("active_users", pa.int64()),
        ("active_machines", pa.int64()), ("beverage_mass_g", pa.float64()), ("mean_duration_s", pa.float64()),
        ("successful_shots", pa.int64()), ("deviating_shots", pa.int64()), ("aborted_shots", pa.int64()),
        ("failed_shots", pa.int64()), ("receipt_count", pa.int64()), ("duplicate_receipt_count", pa.int64()),
        ("source_layers_json", pa.string()), ("configuration_id", pa.string()), ("configuration_version", pa.int64()),
    ]),
    "dial_in_summary": _schema([
        ("sequence_id", pa.string()), ("run_id", pa.string()), ("user_id", pa.string()),
        ("started_at_utc", pa.string()), ("ended_at_utc", pa.string()), ("shot_ids_json", pa.string()),
        ("shot_count", pa.int64()), ("sweet_spot_reached", pa.bool_()),
        ("attempts_to_sweet_spot", pa.int64()), ("censored", pa.bool_()), ("detector_version", pa.string()),
        ("source_layers_json", pa.string()), ("configuration_id", pa.string()), ("configuration_version", pa.int64()),
    ]),
}

DATASET_LAYERS = {
    "households": "silver",
    "users": "silver",
    "machines": "silver",
    "user_profile_assignments": "silver",
    "shots": "silver",
    "telemetry": "silver",
    "generated_shots": "bronze",
    "receipts": "bronze",
    "quarantine": "quarantine",
    "ground_truth": "diagnostics",
    "latent_telemetry": "diagnostics",
    "findings": "silver",
    "daily_aggregates": "gold",
    "profile_popularity": "gold",
    "dial_in_sequences": "silver",
    "gold_aggregates": "gold",
    "dial_in_summary": "gold",
}

SCHEMA_VERSION_VALUE = SCHEMA_VERSION
