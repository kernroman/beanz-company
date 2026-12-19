from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Finding:
    shot_event_id: str
    entity_id: str
    issue_type: str
    category: str
    severity: str
    score: float
    evidence: dict[str, Any]
    recommendation: str


class Detector(ABC):
    @property
    @abstractmethod
    def detector_id(self) -> str:
        raise NotImplementedError

    @property
    @abstractmethod
    def version(self) -> str:
        raise NotImplementedError

    @property
    @abstractmethod
    def analysis_method(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def detect(self, shots: list[dict[str, Any]]) -> list[Finding]:
        raise NotImplementedError


class TransparentRuleDetector(Detector):
    def __init__(self, config: dict[str, Any]):
        self.config = config.get("analytics", config)

    @property
    def detector_id(self) -> str:
        return "beanz-transparent-rules"

    @property
    def version(self) -> str:
        return self.config["detector_version"]

    @property
    def analysis_method(self) -> str:
        return "rule_based"

    def detect(self, shots: list[dict[str, Any]]) -> list[Finding]:
        findings: list[Finding] = []
        for shot in shots:
            findings.extend(self._detect_shot(shot))
        return findings

    def _finding(self, shot: dict[str, Any], issue: str, category: str, severity: str, score: float, evidence: dict[str, Any], recommendation: str) -> Finding:
        return Finding(
            shot_event_id=shot["shot_event_id"],
            entity_id=shot.get("machine_id") or shot["shot_event_id"],
            issue_type=issue,
            category=category,
            severity=severity,
            score=max(0.0, min(1.0, score)),
            evidence={"inference": True, **evidence},
            recommendation=recommendation,
        )

    def _detect_shot(self, shot: dict[str, Any]) -> list[Finding]:
        findings: list[Finding] = []
        shot_id = shot["shot_event_id"]
        surge = shot.get("flow_surge_ratio")
        maximum_flow = shot.get("max_flow_ml_s")
        if surge is not None and maximum_flow is not None and surge >= self.config["channel_flow_surge_ratio"] and maximum_flow > 2:
            findings.append(self._finding(
                shot,
                "suspected_channelling",
                "multiple_possible_causes",
                "medium",
                0.5 + (surge - self.config["channel_flow_surge_ratio"]) / 20,
                {"flow_surge_ratio": surge, "max_flow_ml_s": maximum_flow, "rule": "flow surge with elevated realized flow"},
                "Inspect puck preparation and the Beanz BaristaMasta Bro flow path; compare with a matched normal shot.",
            ))
        pressure_std = shot.get("pressure_std_bar")
        if pressure_std is not None and pressure_std > self.config["pressure_std_threshold_bar"]:
            findings.append(self._finding(
                shot,
                "pressure_instability",
                "suspected_machine_fault",
                "medium",
                pressure_std / (2 * self.config["pressure_std_threshold_bar"]),
                {"pressure_std_bar": pressure_std, "threshold_bar": self.config["pressure_std_threshold_bar"]},
                "Check pump behavior and pressure-sensor stability on this Beanz BaristaMasta Bro instance.",
            ))
        missing = shot.get("missing_weight_fraction")
        if missing is not None and missing >= self.config["missing_weight_threshold"]:
            findings.append(self._finding(
                shot,
                "suspected_scale_disconnection",
                "suspected_machine_fault",
                "high",
                missing,
                {"missing_weight_fraction": missing, "threshold": self.config["missing_weight_threshold"]},
                "Check scale connectivity and retain the missing measurements as missing.",
            ))
        duration = shot.get("duration_s")
        if duration is not None and (duration < self.config["short_shot_threshold_s"] or duration > self.config["long_shot_threshold_s"] or shot.get("end_reason") in {"max_duration", "water_depletion"}):
            findings.append(self._finding(
                shot,
                "abnormal_shot_duration",
                "multiple_possible_causes",
                "medium" if shot.get("outcome") != "failed" else "high",
                0.75,
                {"duration_s": duration, "end_reason": shot.get("end_reason"), "outcome": shot.get("outcome")},
                "Review dose, grind, water availability, and the resolved profile ending conditions.",
            ))
        ratio = shot.get("beverage_ratio")
        if ratio is not None and not self.config["sweet_spot_ratio_min"] <= ratio <= self.config["sweet_spot_ratio_max"]:
            findings.append(self._finding(
                shot,
                "beverage_ratio_deviation",
                "suspected_user_preparation_error",
                "low",
                0.65,
                {"beverage_ratio": ratio, "expected_range": [self.config["sweet_spot_ratio_min"], self.config["sweet_spot_ratio_max"]]},
                "Review dose and beverage target during the user's next dial-in sequence.",
            ))
        temperature = shot.get("mean_temperature_c")
        if temperature is not None and not self.config["minimum_mean_temperature_c"] <= temperature <= self.config["maximum_mean_temperature_c"]:
            findings.append(self._finding(
                shot,
                "temperature_anomaly",
                "suspected_machine_fault",
                "medium",
                0.7,
                {"mean_temperature_c": temperature, "acceptable_mean_range_c": [self.config["minimum_mean_temperature_c"], self.config["maximum_mean_temperature_c"]]},
                "Inspect warm-up behavior and temperature-sensor readings; do not treat this inference as a confirmed diagnosis.",
            ))
        return findings
