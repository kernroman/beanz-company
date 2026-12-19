from __future__ import annotations

import copy
import math
import random
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable

from beanz import MACHINE_MODEL_ID, MACHINE_MODEL_NAME, SCHEMA_VERSION, __version__
from beanz.catalog import Catalog
from beanz.config import ConfigError, effective_physics, validate_simulation
from beanz.manifests import document_hash
from beanz.physics import ShotInputs, simulate_shot
from beanz.storage import RunStorage
from beanz.transmission import TransmissionSimulator
from beanz.util import chunks, deterministic_id, new_id, parse_utc, stable_seed, utc_now

ProgressCallback = Callable[[str, int, int | None, str], None]


def _weighted_choice(rng: random.Random, values: list[Any], weights: list[float]) -> Any:
    total = sum(max(0.0, weight) for weight in weights)
    if total <= 0:
        raise ValueError("At least one selection weight must be positive")
    threshold = rng.random() * total
    cumulative = 0.0
    for value, weight in zip(values, weights):
        cumulative += max(0.0, weight)
        if cumulative >= threshold:
            return value
    return values[-1]


def _poisson(rng: random.Random, mean: float) -> int:
    if mean <= 0:
        return 0
    if mean >= 30:
        return max(0, round(rng.gauss(mean, math.sqrt(mean))))
    threshold = math.exp(-mean)
    product = 1.0
    count = 0
    while product > threshold:
        count += 1
        product *= rng.random()
    return count - 1


def _iso(datetime_value: datetime) -> str:
    return datetime_value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def build_shot_inputs(rng: random.Random, config: dict[str, Any], coffee: dict[str, Any], profile: dict[str, Any]) -> ShotInputs:
    simulation = config["simulation"]
    variation = config["input_variation"]
    physics = config["physics"]
    dose = simulation["dose_g"] * (1 + rng.uniform(-variation["dose_fraction"], variation["dose_fraction"]))
    density = float(coffee.get("coffee_bulk_density_g_ml") or physics["default_coffee_bulk_density_g_ml"])
    maximum_dose = simulation["basket_volume_ml"] * density * 0.98
    dose = min(dose, maximum_dose)
    target = simulation["target_beverage_g"]
    for condition in profile["shot_end_conditions"]:
        if condition["type"] == "beverage_weight" and condition["operator"] == ">=":
            target = float(condition["value"])
            break
    target *= 1 + rng.uniform(-variation["target_beverage_fraction"], variation["target_beverage_fraction"])
    return ShotInputs(
        coffee_id=coffee["coffee_id"],
        coffee_name=coffee["coffee_name"],
        roast_degree=coffee["roast_degree"],
        roast_scale=coffee["roast_scale"],
        origin=coffee["origin"],
        coffee_age_days=simulation["coffee_age_days"],
        dose_g=dose,
        grind_size_um=simulation["grind_size_um"] * (1 + rng.uniform(-variation["grind_fraction"], variation["grind_fraction"])),
        tamp_pressure_n=simulation["tamp_pressure_n"] * (1 + rng.uniform(-variation["tamp_pressure_fraction"], variation["tamp_pressure_fraction"])),
        tamp_quality=max(0.05, min(1.0, simulation["tamp_quality"] + rng.uniform(-variation["tamp_quality_absolute"], variation["tamp_quality_absolute"]))),
        puck_bed_porosity=max(0.05, min(0.7, simulation["puck_bed_porosity"] + rng.uniform(-variation["porosity_absolute"], variation["porosity_absolute"]))),
        basket_volume_ml=simulation["basket_volume_ml"],
        coffee_bulk_density_g_ml=density,
        soluble_mass_fraction=float(coffee.get("soluble_mass_fraction") or physics["default_soluble_mass_fraction"]),
        target_beverage_g=target,
        water_availability_ml=simulation["water_availability_ml"],
    )


class GenerationService:
    def __init__(self, data_root: str, config: dict[str, Any]):
        self.data_root = data_root
        self.config = config
        self.storage = RunStorage(data_root)
        self.catalog = Catalog(data_root, config)

    def generate(
        self,
        run_name: str,
        config: dict[str, Any] | None = None,
        progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        run_config = copy.deepcopy(config or self.config)
        if not run_name.strip():
            raise ConfigError("run_name: enter a name for the simulation run")
        coffees = self.catalog.list_coffees()
        profiles = self.catalog.list_profiles()
        errors = validate_simulation(run_config, [row["coffee_id"] for row in coffees.records], [row["profile_id"] for row in profiles.records])
        errors.extend(f"coffee catalog: {error}" for error in coffees.errors)
        errors.extend(f"profile catalog: {error}" for error in profiles.errors)
        forced_index = run_config["simulation"].get("forced_fault_shot_index", -1)
        forced_fault = run_config["simulation"].get("forced_fault")
        if forced_index >= 0 and forced_fault not in run_config["simulation"]["fault_probabilities"]:
            errors.append("forced_fault: choose a supported fault for the forced shot index")
        if errors:
            raise ConfigError("\n".join(errors))
        run_id = new_id()
        now = utc_now()
        coffee_snapshots = {row["coffee_id"]: copy.deepcopy(row) for row in coffees.records}
        profile_snapshots = {
            f"{row['profile_id']}:v{row['version']}": copy.deepcopy(row) for row in profiles.records
        }
        metadata = {
            "run_id": run_id,
            "name": run_name.strip(),
            "seed": run_config["simulation"]["seed"],
            "status": "configured",
            "schema_version": SCHEMA_VERSION,
            "app_version": __version__,
            "created_at_utc": now,
            "started_at_utc": None,
            "completed_at_utc": None,
            "configuration": run_config,
            "effective_physics": effective_physics(run_config),
            "catalog_snapshots": {"coffees": coffee_snapshots, "profiles": profile_snapshots},
            "counts": {
                "generated_shots": 0,
                "expected_transmissions": 0,
                "received_unique_shots": 0,
                "duplicates": 0,
                "receipt_count": 0,
                "missing_transmissions": 0,
                "quarantined_records": None,
                "curated_shots": None,
                "transmission_completeness": None,
            },
            "layers": {
                "silver": {"current_status": "unbuilt", "last_attempt_status": "unbuilt", "current_processing_run_id": None, "last_processing_run_id": None},
                "gold": {"current_status": "unbuilt", "last_attempt_status": "unbuilt", "current_processing_run_id": None, "last_processing_run_id": None},
            },
            "builds": {},
            "completed_stages": ["configured"],
            "errors": [],
        }
        self.storage.create_run(metadata)
        try:
            self.storage.update_run(run_id, status="running", started_at_utc=utc_now(), completed_stages=["configured", "running"])
            if progress:
                progress("fleet", 0, None, "Generating synthetic Austrian households and Beanz BaristaMasta Bro instances")
            fleet = self._generate_fleet(run_config, profile_snapshots, coffee_snapshots)
            counts = self._generate_shots(run_id, run_config, fleet, progress)
            self.storage.update_run(
                run_id,
                status="completed",
                counts=counts,
                completed_at_utc=utc_now(),
                completed_stages=["configured", "generation", "bronze"],
            )
            if progress:
                progress("completed", counts["generated_shots"], counts["generated_shots"], f"Bronze generation completed: {counts['generated_shots']} shots; Silver and Gold remain unbuilt")
            return self.storage.load_run(run_id)
        except Exception as exc:
            self.storage.update_run(run_id, status="failed", completed_at_utc=utc_now(), errors=[str(exc)])
            raise

    def _generate_fleet(
        self,
        config: dict[str, Any],
        profiles: dict[str, dict[str, Any]],
        coffees: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        simulation = config["simulation"]
        seed = simulation["seed"]
        rng = random.Random(stable_seed(seed, "fleet-v1"))
        profile_list = list(profiles.values())
        coffee_list = list(coffees.values())
        profile_weights = [simulation.get("profile_weights", {}).get(row["profile_id"], 1.0) for row in profile_list]
        coffee_weights = [simulation.get("coffee_weights", {}).get(row["coffee_id"], 1.0) for row in coffee_list]
        households: list[dict[str, Any]] = []
        users: list[dict[str, Any]] = []
        machines: list[dict[str, Any]] = []
        assignments: list[dict[str, Any]] = []
        contexts: list[dict[str, Any]] = []
        cities = config["geography"]["cities"]
        vienna = next(city for city in cities if city["city"] == "Vienna")
        other_cities = [city for city in cities if city["city"] != "Vienna"]
        start = date.fromisoformat(simulation["start_date"])
        for household_index in range(simulation["households"]):
            household_id = deterministic_id(seed, "household-v1", household_index)
            size = rng.randint(simulation["min_people"], simulation["max_people"])
            if rng.random() < simulation["vienna_weight"]:
                location = vienna
            else:
                location = _weighted_choice(rng, other_cities, [city["weight"] for city in other_cities])
            jitter = config["geography"]["synthetic_jitter_degrees"]
            household = {
                "household_id": household_id,
                "household_size": size,
                "city": location["city"],
                "region": location["region"],
                "latitude": location["latitude"] + rng.uniform(-jitter, jitter),
                "longitude": location["longitude"] + rng.uniform(-jitter, jitter),
            }
            households.append(household)
            installation = start - timedelta(days=rng.randint(30, 900))
            pump_health = rng.uniform(0.75, 1.0)
            sensor_health = rng.uniform(0.8, 1.0)
            machine = {
                "machine_id": f"machine_{household_id}",
                "household_id": household_id,
                "machine_model_id": MACHINE_MODEL_ID,
                "machine_model_name": MACHINE_MODEL_NAME,
                "installation_date": installation.isoformat(),
                "health_state": "healthy" if pump_health > 0.85 and sensor_health > 0.9 else "monitor",
                "pump_health": pump_health,
                "sensor_health": sensor_health,
            }
            machines.append(machine)
            household_users: list[dict[str, Any]] = []
            for user_index in range(size):
                user_id = deterministic_id(seed, "user-v1", household_id, user_index)
                given = rng.choice(config["behavior"]["given_names"])
                family = rng.choice(config["behavior"]["family_names"])
                preferred_coffee = _weighted_choice(rng, coffee_list, coffee_weights)
                custom_affinity = rng.random()
                user = {
                    "user_id": user_id,
                    "household_id": household_id,
                    "synthetic_name": f"{given} {family} {user_index + 1}",
                    "experience": rng.choice(config["behavior"]["experience_levels"]),
                    "shots_per_day_preference": rng.uniform(0.45, 1.55),
                    "preferred_coffee_id": preferred_coffee["coffee_id"],
                    "custom_profile_affinity": custom_affinity,
                    "morning_preference": rng.uniform(0.5, 1.5),
                    "weekend_preference": rng.uniform(0.75, 1.3),
                }
                users.append(user)
                primary = _weighted_choice(rng, profile_list, profile_weights)
                assigned = [primary]
                if len(profile_list) > 1 and rng.random() < custom_affinity * 0.45:
                    secondary = _weighted_choice(rng, profile_list, profile_weights)
                    if secondary["profile_id"] != primary["profile_id"]:
                        assigned.append(secondary)
                user_assignments: list[dict[str, Any]] = []
                for profile in assigned:
                    weight = simulation.get("profile_weights", {}).get(profile["profile_id"], 1.0)
                    assignment = {
                        "user_id": user_id,
                        "profile_id": profile["profile_id"],
                        "profile_version": profile["version"],
                        "profile_name": profile["name"],
                        "profile_origin": profile["origin"],
                        "selection_weight": weight,
                    }
                    assignments.append(assignment)
                    user_assignments.append(assignment)
                context = {"user": user, "household": household, "machine": machine, "assignments": user_assignments}
                household_users.append(context)
                contexts.append(context)
        return {
            "households": households,
            "users": users,
            "machines": machines,
            "user_profile_assignments": assignments,
            "contexts": contexts,
        }

    def _generate_shots(
        self,
        run_id: str,
        config: dict[str, Any],
        fleet: dict[str, Any],
        progress: ProgressCallback | None,
    ) -> dict[str, Any]:
        simulation = config["simulation"]
        seed = simulation["seed"]
        snapshots = self.storage.load_run(run_id)["catalog_snapshots"]
        transmission = TransmissionSimulator(config)
        start = date.fromisoformat(simulation["start_date"])
        contexts = fleet["contexts"]
        total_estimate = round(len(contexts) * simulation["duration_days"] * simulation["shots_per_user_day_mean"])
        payloads: list[dict[str, Any]] = []
        batch_index = 0
        arrival_sequence = 0
        generated = 0
        expected = 0
        missing = 0
        receipt_total = 0
        received_ids: set[str] = set()
        registry_by_id: dict[str, dict[str, Any]] = {}

        def flush() -> None:
            nonlocal payloads, batch_index, arrival_sequence, expected, missing, receipt_total
            if not payloads:
                return
            result = transmission.process_batch(run_id, payloads, batch_index, arrival_sequence)
            self.storage.append_batch(run_id, "receipts", result.receipts)
            arrival_sequence += len(result.receipts)
            receipt_total += len(result.receipts)
            received_ids.update(receipt["shot_event_id"] for receipt in result.receipts)
            expected += result.expected_transmissions
            missing += result.missing_transmissions
            missing_ids = set(result.missing_shot_ids)
            for payload in payloads:
                shot_id = payload["shot"]["shot_event_id"]
                registry_by_id[shot_id]["transmission_status"] = "missing" if shot_id in missing_ids else "received"
            current_counts = self.storage.load_run(run_id)["counts"]
            current_counts.update({
                "generated_shots": generated,
                "expected_transmissions": expected,
                "missing_transmissions": missing,
                "receipt_count": receipt_total,
                "received_unique_shots": len(received_ids),
                "duplicates": receipt_total - len(received_ids),
            })
            self.storage.update_run(
                run_id,
                counts=current_counts,
                completed_stages=["configured", "generation", "bronze"],
            )
            if progress:
                progress("generation", generated, total_estimate, f"Generated {generated} shots; writing bounded transmission batches")
            payloads = []
            batch_index += 1

        for day_offset in range(simulation["duration_days"]):
            current_date = start + timedelta(days=day_offset)
            for context in contexts:
                user = context["user"]
                household = context["household"]
                activity_rng = random.Random(stable_seed(seed, "activity-v1", user["user_id"], current_date.isoformat()))
                household_factor = 1 + 0.12 * (household["household_size"] - 1)
                weekend_factor = simulation["weekend_multiplier"] * user["weekend_preference"] if current_date.weekday() >= 5 else 1.0
                mean = simulation["shots_per_user_day_mean"] * user["shots_per_day_preference"] * household_factor * weekend_factor
                shot_count = _poisson(activity_rng, mean)
                for day_shot_index in range(shot_count):
                    shot_rng = random.Random(stable_seed(seed, "shot-v1", user["user_id"], current_date.isoformat(), day_shot_index))
                    shot_id = deterministic_id(seed, "shot-event-v1", user["user_id"], current_date.isoformat(), day_shot_index)
                    assignment = self._choose_assignment(shot_rng, context["assignments"], user)
                    profile = snapshots["profiles"][f"{assignment['profile_id']}:v{assignment['profile_version']}"]
                    coffee = self._choose_coffee(shot_rng, snapshots["coffees"], user, simulation)
                    daypart = self._choose_daypart(shot_rng, config, user)
                    hour_range = config["behavior"]["daypart_hours"][daypart]
                    timestamp = datetime.combine(
                        current_date,
                        time(hour=shot_rng.randint(hour_range[0], max(hour_range[0], hour_range[1] - 1)), minute=shot_rng.randint(0, 59), second=shot_rng.randint(0, 59)),
                        tzinfo=timezone.utc,
                    )
                    inputs = self._shot_inputs(shot_rng, config, coffee, profile)
                    fault_rng = random.Random(stable_seed(seed, "faults-v1", shot_id))
                    faults = {
                        fault
                        for fault, probability in simulation["fault_probabilities"].items()
                        if fault_rng.random() < probability
                    }
                    if generated == simulation.get("forced_fault_shot_index", -1):
                        faults.add(simulation["forced_fault"])
                    result = simulate_shot(
                        profile,
                        inputs,
                        config,
                        faults=faults,
                        noise_seed=stable_seed(seed, "sensor-v1", shot_id),
                    )
                    shot = {
                        "shot_event_id": shot_id,
                        "shot_id": shot_id,
                        "shot_timestamp_utc": _iso(timestamp),
                        "shot_date": current_date.isoformat(),
                        "household_id": household["household_id"],
                        "user_id": user["user_id"],
                        "machine_id": context["machine"]["machine_id"],
                        "machine_model_id": MACHINE_MODEL_ID,
                        "profile_id": profile["profile_id"],
                        "profile_version": profile["version"],
                        "profile_name": profile["name"],
                        "profile_origin": profile["origin"],
                        "coffee_id": coffee["coffee_id"],
                        "coffee_name": coffee["coffee_name"],
                        "roast_degree": coffee["roast_degree"],
                        "roast_scale": coffee["roast_scale"],
                        "origin": coffee["origin"],
                        **result.summary,
                    }
                    telemetry: list[dict[str, Any]] = []
                    for row in result.telemetry:
                        sample = dict(row)
                        sample["timestamp_utc"] = _iso(parse_utc(shot["shot_timestamp_utc"]) + timedelta(seconds=row["elapsed_time_s"]))
                        telemetry.append(sample)
                    payload = {
                        "schema_version": SCHEMA_VERSION,
                        "shot": shot,
                        "telemetry": telemetry,
                        "ground_truth": result.ground_truth,
                        "entities": {
                            "household": context["household"],
                            "user": context["user"],
                            "machine": context["machine"],
                            "user_profile_assignments": context["assignments"],
                        },
                    }
                    payloads.append(payload)
                    registry_by_id[shot_id] = {
                        "schema_version": SCHEMA_VERSION,
                        "run_id": run_id,
                        "shot_event_id": shot_id,
                        "shot_id": shot_id,
                        "shot_timestamp_utc": shot["shot_timestamp_utc"],
                        "shot_date": shot["shot_date"],
                        "household_id": context["household"]["household_id"],
                        "user_id": context["user"]["user_id"],
                        "machine_id": context["machine"]["machine_id"],
                        "machine_model_id": MACHINE_MODEL_ID,
                        "profile_id": assignment["profile_id"],
                        "profile_version": assignment["profile_version"],
                        "coffee_id": coffee["coffee_id"],
                        "transmission_status": "pending",
                        "payload_sha256": document_hash(payload),
                    }
                    generated += 1
                    if len(payloads) >= simulation["batch_size"]:
                        flush()
        flush()
        for batch in chunks(list(registry_by_id.values()), 5000):
            self.storage.append_batch(run_id, "generated_shots", batch)
        final_counts = self.storage.load_run(run_id)["counts"]
        return final_counts

    def _choose_assignment(self, rng: random.Random, assignments: list[dict[str, Any]], user: dict[str, Any]) -> dict[str, Any]:
        weights = []
        for assignment in assignments:
            weight = assignment["selection_weight"]
            if assignment["profile_origin"] != "starter":
                weight *= 0.5 + user["custom_profile_affinity"]
            weights.append(weight)
        return _weighted_choice(rng, assignments, weights)

    def _choose_coffee(self, rng: random.Random, coffees: dict[str, dict[str, Any]], user: dict[str, Any], simulation: dict[str, Any]) -> dict[str, Any]:
        records = list(coffees.values())
        if rng.random() < 0.7:
            return coffees[user["preferred_coffee_id"]]
        weights = [simulation.get("coffee_weights", {}).get(row["coffee_id"], 1.0) for row in records]
        return _weighted_choice(rng, records, weights)

    def _choose_daypart(self, rng: random.Random, config: dict[str, Any], user: dict[str, Any]) -> int:
        weights = list(config["simulation"]["daypart_weights"])
        if weights:
            weights[0] *= user["morning_preference"]
        return config["behavior"]["daypart_hours"].index(
            _weighted_choice(rng, config["behavior"]["daypart_hours"], weights)
        )

    def _shot_inputs(self, rng: random.Random, config: dict[str, Any], coffee: dict[str, Any], profile: dict[str, Any]) -> ShotInputs:
        return build_shot_inputs(rng, config, coffee, profile)
