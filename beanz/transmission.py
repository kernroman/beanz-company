from __future__ import annotations

import copy
import json
import random
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from beanz import SCHEMA_VERSION
from beanz.util import deterministic_id, parse_utc, stable_seed


@dataclass
class TransmissionBatch:
    receipts: list[dict[str, Any]]
    expected_transmissions: int
    missing_transmissions: int
    missing_shot_ids: list[str]


class TransmissionSimulator:
    def __init__(self, config: dict[str, Any]):
        self.settings = config["simulation"]["transmission"]
        self.seed = config["simulation"]["seed"]

    def process_batch(self, run_id: str, payloads: list[dict[str, Any]], batch_index: int, arrival_start: int) -> TransmissionBatch:
        rng = random.Random(stable_seed(self.seed, "transmission-v1", batch_index))
        candidates: list[tuple[Any, int, int, str, str]] = []
        expected = 0
        missing = 0
        missing_shot_ids: list[str] = []
        for payload in payloads:
            shot = payload["shot"]
            shot_id = shot["shot_event_id"]
            shot_timestamp = shot["shot_timestamp_utc"]
            faults = set(payload.get("ground_truth", {}).get("faults", []))
            if "transmission_failure" in faults or rng.random() < self.settings["missing_probability"]:
                missing += 1
                missing_shot_ids.append(shot_id)
                continue
            expected += 1
            retry_numbers = [0]
            if rng.random() < self.settings["retry_probability"]:
                retry_numbers.append(1)
            if rng.random() < self.settings["duplicate_probability"]:
                retry_numbers.append(0)
            for copy_index, retry_number in enumerate(retry_numbers):
                receipt_payload = copy.deepcopy(payload)
                if rng.random() < self.settings["malformed_probability"]:
                    receipt_payload = self._malformed(receipt_payload, copy_index)
                candidates.append((receipt_payload, copy_index, retry_number, shot_id, shot_timestamp))
        if candidates and rng.random() < self.settings["out_of_order_probability"]:
            rng.shuffle(candidates)
        receipts: list[dict[str, Any]] = []
        for offset, (payload, copy_index, retry_number, original_shot_id, original_timestamp) in enumerate(candidates):
            arrival = arrival_start + offset
            timestamp = parse_utc(original_timestamp)
            received = (timestamp + timedelta(seconds=arrival)).isoformat().replace("+00:00", "Z")
            if isinstance(payload, str):
                payload_json = payload
            else:
                payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            receipts.append(
                {
                    "receipt_id": deterministic_id(self.seed, "receipt", original_shot_id, batch_index, copy_index),
                    "run_id": run_id,
                    "shot_event_id": original_shot_id,
                    "batch_id": f"batch-{batch_index:06d}",
                    "arrival_sequence": arrival,
                    "received_at_utc": received,
                    "retry_number": retry_number,
                    "payload_json": payload_json,
                    "schema_version": SCHEMA_VERSION,
                }
            )
        return TransmissionBatch(receipts, expected, missing, missing_shot_ids)

    def _malformed(self, payload: dict[str, Any], copy_index: int) -> Any:
        if copy_index % 3 == 0:
            return "{not-valid-json"
        malformed = copy.deepcopy(payload)
        if copy_index % 3 == 1:
            malformed.pop("shot", None)
        else:
            malformed["telemetry"] = {"not": "a list"}
        return malformed
