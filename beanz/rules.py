from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from beanz import SCHEMA_VERSION
from beanz.config import PROJECT_ROOT
from beanz.profiles import SAFE_ID
from beanz.util import atomic_write_json, parse_utc, read_json, utc_now

LAYERS = {"silver", "gold"}
RULE_TYPES = {"validation", "normalization", "aggregation", "canonicalization", "ordering", "quality", "analysis", "sequence"}
NULL_POLICIES = {"quarantine", "preserve", "flag_and_preserve", "skip"}
REQUIRED_SILVER_RULES = {"payload_validation", "normalization", "entity_resolution", "canonical_shot", "telemetry_order"}
GOLD_GRAINS = {"run", "coffee", "profile", "user", "time_period", "region", "household", "household_size", "machine"}
GOLD_MEASURES = {"shot_count", "active_users", "active_machines", "beverage_mass_g", "mean_duration_s", "successful_shots", "deviating_shots", "aborted_shots", "failed_shots", "receipt_count", "duplicate_receipt_count"}
CORE_GOLD_MEASURES = {"shot_count", "active_users", "active_machines", "beverage_mass_g", "mean_duration_s", "successful_shots", "deviating_shots", "aborted_shots", "failed_shots"}
FILTER_KEYS = {"start_date", "end_date", "region", "city", "household_size", "machine_id", "user_id", "profile_id", "coffee_id", "issue_type", "shot_id", "receipt_id"}


class RuleError(ValueError):
    pass


class RuleStore:
    def __init__(self, data_root: str | Path):
        self.data_root = Path(data_root)
        self.rule_dir = self.data_root / "rules"
        self.history_dir = self.rule_dir / "history"

    def path(self, layer: str) -> Path:
        self._layer(layer)
        return self.rule_dir / f"{layer}_rules.json"

    def load(self, layer: str, version: int | None = None) -> dict[str, Any]:
        self._layer(layer)
        self.ensure_defaults()
        if version is None:
            document = read_json(self.path(layer))
        else:
            document = read_json(self.history_dir / f"{layer}_rules_v{version}.json")
        errors = self.validate(layer, document)
        if errors:
            raise RuleError("; ".join(errors))
        return document

    def ensure_defaults(self) -> None:
        self.rule_dir.mkdir(parents=True, exist_ok=True)
        self.history_dir.mkdir(parents=True, exist_ok=True)
        for layer in LAYERS:
            destination = self.path(layer)
            if not destination.exists():
                source = PROJECT_ROOT / "data" / "rules" / f"{layer}_rules.json"
                atomic_write_json(destination, read_json(source))

    def save(self, layer: str, document: dict[str, Any]) -> dict[str, Any]:
        self._layer(layer)
        self.ensure_defaults()
        current = self.load(layer)
        saved = copy.deepcopy(document)
        saved["schema_version"] = SCHEMA_VERSION
        saved["version"] = current["version"] + 1
        saved["updated_at_utc"] = utc_now()
        errors = self.validate(layer, saved)
        if errors:
            raise RuleError("; ".join(errors))
        historical_path = self.history_dir / f"{layer}_rules_v{current['version']}.json"
        if historical_path.exists() and read_json(historical_path) != current:
            raise RuleError("Rule history is immutable and cannot be overwritten")
        if not historical_path.exists():
            atomic_write_json(historical_path, current)
        atomic_write_json(self.path(layer), saved)
        return saved

    def validate(self, layer: str, document: object) -> list[str]:
        if layer == "silver":
            return self.validate_silver(document)
        return self.validate_gold(document)

    def validate_silver(self, document: object) -> list[str]:
        if not isinstance(document, dict):
            return ["silver rules: expected a JSON object"]
        errors: list[str] = []
        if document.get("schema_version") != SCHEMA_VERSION:
            errors.append(f"schema_version: expected {SCHEMA_VERSION}")
        if not isinstance(document.get("rule_set_id"), str) or not SAFE_ID.fullmatch(document["rule_set_id"]):
            errors.append("rule_set_id: use a safe lowercase identifier")
        if not isinstance(document.get("version"), int) or document.get("version", 0) < 1:
            errors.append("version: must be a positive integer")
        rules = document.get("rules")
        if not isinstance(rules, list) or not rules:
            return errors + ["rules: provide at least one rule"]
        identifiers: set[str] = set()
        precedences: set[int] = set()
        for index, rule in enumerate(rules):
            prefix = f"rules[{index}]"
            if not isinstance(rule, dict):
                errors.append(f"{prefix}: expected an object")
                continue
            rule_id = rule.get("rule_id")
            if not isinstance(rule_id, str) or not SAFE_ID.fullmatch(rule_id):
                errors.append(f"{prefix}.rule_id: use a safe lowercase identifier")
            elif rule_id in identifiers:
                errors.append(f"{prefix}.rule_id: duplicate {rule_id}")
            if isinstance(rule_id, str):
                identifiers.add(rule_id)
            if rule.get("type") not in RULE_TYPES:
                errors.append(f"{prefix}.type: unsupported rule type")
            if not isinstance(rule.get("version"), int) or rule.get("version", 0) < 1:
                errors.append(f"{prefix}.version: must be a positive integer")
            if not isinstance(rule.get("enabled"), bool):
                errors.append(f"{prefix}.enabled: must be true or false")
            precedence = rule.get("precedence")
            if not isinstance(precedence, int) or precedence < 0:
                errors.append(f"{prefix}.precedence: must be a nonnegative integer")
            elif precedence in precedences:
                errors.append(f"{prefix}.precedence: duplicate precedence {precedence}")
            precedences.add(precedence)
            for field in ("inputs", "outputs"):
                if not isinstance(rule.get(field), list) or not all(isinstance(value, str) and value for value in rule[field]):
                    errors.append(f"{prefix}.{field}: provide a nonempty string array")
            if rule.get("null_policy") not in NULL_POLICIES:
                errors.append(f"{prefix}.null_policy: unsupported null treatment")
            if not isinstance(rule.get("parameters"), dict):
                errors.append(f"{prefix}.parameters: expected an object")
            for field in ("effective_from_utc", "effective_to_utc"):
                if rule.get(field) is not None:
                    try:
                        parse_utc(rule[field])
                    except (ValueError, TypeError, AttributeError):
                        errors.append(f"{prefix}.{field}: use an ISO 8601 UTC timestamp")
        enabled = {rule.get("rule_id") for rule in rules if isinstance(rule, dict) and rule.get("enabled") and isinstance(rule.get("rule_id"), str)}
        missing = REQUIRED_SILVER_RULES - enabled
        if missing:
            errors.append(f"rules: required rules must be enabled: {', '.join(sorted(missing))}")
        by_id = {rule.get("rule_id"): rule for rule in rules if isinstance(rule, dict) and isinstance(rule.get("rule_id"), str)}
        canonical = by_id.get("canonical_shot", {}).get("parameters", {})
        if canonical.get("strategy") != "first_valid_arrival" or "shot_event_id" not in canonical.get("identity", []):
            errors.append("canonical_shot.parameters: use first_valid_arrival with shot_event_id identity")
        ordering = by_id.get("telemetry_order", {}).get("parameters", {})
        keys = ordering.get("keys", [])
        if not keys or keys[0] != "elapsed_time_s" or not set(keys).issubset({"elapsed_time_s", "sample_index", "timestamp_utc"}):
            errors.append("telemetry_order.parameters.keys: elapsed_time_s must be first")
        analysis = by_id.get("shot_analysis", {}).get("parameters", {})
        if analysis and analysis.get("ground_truth") is not False:
            errors.append("shot_analysis.parameters.ground_truth: ordinary analysis must be false")
        sequence = by_id.get("dial_in_sequences", {}).get("parameters", {})
        if sequence and (sequence.get("max_gap_hours", 0) <= 0 or sequence.get("min_shots", 0) < 2):
            errors.append("dial_in_sequences.parameters: max_gap_hours must be positive and min_shots at least 2")
        validation = by_id.get("payload_validation", {}).get("parameters", {})
        required_fields = validation.get("required_fields", [])
        if not isinstance(required_fields, list) or not {"shot", "telemetry"}.issubset(required_fields):
            errors.append("payload_validation.parameters.required_fields: shot and telemetry are required")
        entity = by_id.get("entity_resolution", {}).get("parameters", {})
        identity = entity.get("identity", {})
        if entity.get("strategy") != "first_valid_arrival" or not isinstance(identity, dict) or not {"households", "users", "machines", "user_profile_assignments"}.issubset(identity):
            errors.append("entity_resolution.parameters: first_valid_arrival and all entity identities are required")
        quality = by_id.get("quality_flags", {}).get("parameters", {})
        if quality and (not 0 <= quality.get("missing_weight_threshold", -1) <= 1 or quality.get("flow_surge_threshold", 0) <= 0 or not quality.get("outlier_flag")):
            errors.append("quality_flags.parameters: invalid threshold or outlier flag")
        required_analysis = {"detector", "detector_version", "channel_flow_surge_ratio", "pressure_std_threshold_bar", "short_shot_threshold_s", "long_shot_threshold_s", "minimum_mean_temperature_c", "maximum_mean_temperature_c", "missing_weight_threshold", "sweet_spot_ratio_min", "sweet_spot_ratio_max"}
        if analysis and not required_analysis.issubset(analysis):
            errors.append(f"shot_analysis.parameters: missing {', '.join(sorted(required_analysis - set(analysis)))}")
        return errors

    def validate_gold(self, document: object) -> list[str]:
        if not isinstance(document, dict):
            return ["gold rules: expected a JSON object"]
        errors: list[str] = []
        if document.get("schema_version") != SCHEMA_VERSION:
            errors.append(f"schema_version: expected {SCHEMA_VERSION}")
        if not isinstance(document.get("configuration_id"), str) or not SAFE_ID.fullmatch(document["configuration_id"]):
            errors.append("configuration_id: use a safe lowercase identifier")
        if not isinstance(document.get("version"), int) or document.get("version", 0) < 1:
            errors.append("version: must be a positive integer")
        sources = document.get("source_layers")
        if not isinstance(sources, list) or "silver" not in sources or not set(sources).issubset({"silver", "bronze"}) or len(sources) != len(set(sources)):
            errors.append("source_layers: select silver and, optionally, bronze exactly once")
        grains = document.get("grains")
        if not isinstance(grains, list) or not grains or not set(grains).issubset(GOLD_GRAINS) or len(grains) != len(set(grains)):
            errors.append(f"grains: choose from {', '.join(sorted(GOLD_GRAINS))}")
        measures = document.get("measures")
        if not isinstance(measures, list) or not measures or not set(measures).issubset(GOLD_MEASURES):
            errors.append(f"measures: choose from {', '.join(sorted(GOLD_MEASURES))}")
        elif not set(measures).intersection(CORE_GOLD_MEASURES):
            errors.append("measures: select at least one shot/activity measure; receipt-only aggregates are not supported")
        filters = document.get("filters")
        if not isinstance(filters, dict) or not set(filters).issubset(FILTER_KEYS):
            errors.append(f"filters: supported keys are {', '.join(sorted(FILTER_KEYS))}")
        if not isinstance(document.get("denominators"), dict):
            errors.append("denominators: expected an object")
        sweet = document.get("sweet_spot")
        if not isinstance(sweet, dict):
            errors.append("sweet_spot: expected an object")
        else:
            if not 0 < sweet.get("ratio_min", 0) <= sweet.get("ratio_max", 0):
                errors.append("sweet_spot: ratio_min must be positive and no greater than ratio_max")
            if not 0 < sweet.get("duration_min_s", 0) <= sweet.get("duration_max_s", 0):
                errors.append("sweet_spot: duration_min_s must be positive and no greater than duration_max_s")
            if sweet.get("outcome") not in {"successful", "completed_deviating", "aborted", "failed"}:
                errors.append("sweet_spot.outcome: unsupported outcome")
        return errors

    def _layer(self, layer: str) -> None:
        if layer not in LAYERS:
            raise RuleError(f"Unknown rule layer {layer}")


def rule_by_id(document: dict[str, Any], rule_id: str) -> dict[str, Any]:
    for rule in document["rules"]:
        if rule["rule_id"] == rule_id:
            return rule
    raise RuleError(f"Required rule {rule_id} is missing")


def enabled_rule(document: dict[str, Any], rule_id: str) -> dict[str, Any] | None:
    rule = rule_by_id(document, rule_id)
    return rule if rule["enabled"] else None
