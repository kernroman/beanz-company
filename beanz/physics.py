from __future__ import annotations

import copy
import math
import random
import statistics
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from beanz.config import effective_physics
from beanz.profiles import condition_met, targets_at, validate_profile
from beanz.util import stable_seed


@dataclass(frozen=True)
class ShotInputs:
    coffee_id: str
    coffee_name: str
    roast_degree: str
    roast_scale: str
    origin: str
    coffee_age_days: int
    dose_g: float
    grind_size_um: float
    tamp_pressure_n: float
    tamp_quality: float
    puck_bed_porosity: float
    basket_volume_ml: float
    coffee_bulk_density_g_ml: float
    soluble_mass_fraction: float
    target_beverage_g: float
    water_availability_ml: float
    initial_saturation_fraction: float = 0.0

    @property
    def packed_bed_volume_ml(self) -> float:
        return self.dose_g / self.coffee_bulk_density_g_ml

    @property
    def basket_fill_fraction(self) -> float:
        return self.packed_bed_volume_ml / self.basket_volume_ml

    @property
    def headspace_ml(self) -> float:
        return self.basket_volume_ml - self.packed_bed_volume_ml

    @property
    def soluble_mass_g(self) -> float:
        return self.dose_g * self.soluble_mass_fraction

    def validate(self) -> list[str]:
        errors: list[str] = []
        positive = {
            "dose_g": self.dose_g,
            "grind_size_um": self.grind_size_um,
            "tamp_pressure_n": self.tamp_pressure_n,
            "basket_volume_ml": self.basket_volume_ml,
            "coffee_bulk_density_g_ml": self.coffee_bulk_density_g_ml,
            "target_beverage_g": self.target_beverage_g,
            "water_availability_ml": self.water_availability_ml,
        }
        for name, value in positive.items():
            if value <= 0:
                errors.append(f"{name}: must be positive")
        if not 0 <= self.tamp_quality <= 1:
            errors.append("tamp_quality: must be between 0 and 1")
        if not 0 < self.puck_bed_porosity < 0.8:
            errors.append("puck_bed_porosity: must be between 0 and 0.8")
        if not 0 <= self.soluble_mass_fraction <= 1:
            errors.append("soluble_mass_fraction: must be between 0 and 1")
        if not 0 <= self.initial_saturation_fraction <= 1:
            errors.append("initial_saturation_fraction: must be between 0 and 1")
        if self.headspace_ml < 0:
            errors.append("dose_g: packed bed exceeds basket volume; reduce dose or increase basket volume")
        return errors


@dataclass
class PhysicalState:
    elapsed: float
    phase_index: int
    phase_id: str
    phase_elapsed: float
    control_mode: str
    temperature_target_c: float
    pressure_target_bar: float | None
    flow_target_ml_s: float | None
    pump_command_bar: float
    pump_pressure_bar: float
    pressure_bar: float
    flow_ml_s: float
    resistance_pa_s_m3: float
    r_bed_pa_s_m3: float
    r_extract_pa_s_m3: float
    r_dry_pa_s_m3: float
    temperature_c: float
    extracted_solids_g: float
    saturation: float
    channel_active: bool
    channel_fraction: float
    cumulative_water_g: float
    retained_water_g: float
    leaked_water_g: float
    beverage_g: float
    water_limited: bool = False
    flow_limited: bool = False


@dataclass
class ShotResult:
    summary: dict[str, Any]
    telemetry: list[dict[str, Any]]
    ground_truth: dict[str, Any]
    internal_trace: list[dict[str, Any]] | None = None


@dataclass
class AR1Noise:
    phi: float
    sigma: float
    bound: float
    minimum: float
    maximum: float
    rng: random.Random
    value: float = field(init=False)

    def __post_init__(self) -> None:
        stationary_sigma = self.sigma / math.sqrt(1 - self.phi * self.phi)
        self.value = self.rng.gauss(0, stationary_sigma)

    def next(self, initial: bool = False) -> float:
        if not initial:
            self.value = self.phi * self.value + self.rng.gauss(0, self.sigma)
        return max(-self.bound, min(self.bound, self.value))

    def observe(self, value: float | None, initial: bool = False) -> float | None:
        if value is None:
            return None
        return max(self.minimum, min(self.maximum, value + self.next(initial)))


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _effective_inputs(inputs: ShotInputs, faults: set[str], config: dict[str, Any]) -> ShotInputs:
    effects = config["fault_effects"]
    values = asdict(inputs)
    if "poor_tamping" in faults:
        values["tamp_quality"] = min(inputs.tamp_quality, effects["poor_tamp_quality"])
        values["tamp_pressure_n"] = inputs.tamp_pressure_n * effects["poor_tamp_pressure_multiplier"]
    if "incorrect_grind" in faults:
        values["grind_size_um"] = inputs.grind_size_um * effects["incorrect_grind_multiplier"]
    if "incorrect_dose" in faults:
        values["dose_g"] = inputs.dose_g * effects["incorrect_dose_multiplier"]
    if "empty_tank" in faults:
        values["water_availability_ml"] = 0.0
    elif "water_depletion" in faults:
        depletion = inputs.target_beverage_g * effects["water_depletion_target_fraction"] / config["physics"]["water_density_g_ml"]
        values["water_availability_ml"] = min(inputs.water_availability_ml, depletion)
    effective = ShotInputs(**values)
    errors = effective.validate()
    if errors and not ("empty_tank" in faults and errors == ["water_availability_ml: must be positive"]):
        raise ValueError("Effective shot inputs are invalid: " + "; ".join(errors))
    return effective


def _viscosity(temperature_c: float, physics: dict[str, Any]) -> float:
    temperature_k = temperature_c + 273.15
    reference_k = physics["viscosity_reference_temperature_c"] + 273.15
    exponent = physics["viscosity_activation_energy_j_mol"] / physics["gas_constant_j_mol_k"] * (1 / temperature_k - 1 / reference_k)
    return physics["viscosity_reference_pa_s"] * math.exp(exponent)


def _resistance_terms(
    state_temperature_c: float,
    extracted_g: float,
    saturation: float,
    inputs: ShotInputs,
    physics: dict[str, Any],
) -> tuple[float, float, float, float]:
    grind_factor = (inputs.grind_size_um / physics["reference_grind_um"]) ** physics["grind_permeability_exponent"]
    tamp_factor = (physics["reference_tamp_n"] / inputs.tamp_pressure_n) ** physics["tamp_permeability_exponent"]
    quality_factor = max(0.05, inputs.tamp_quality / physics["reference_tamp_quality"])
    porosity = inputs.puck_bed_porosity
    reference_porosity = physics["reference_porosity"]
    porosity_factor = (porosity / reference_porosity) ** physics["porosity_exponent"] * ((1 - reference_porosity) / (1 - porosity)) ** 2
    permeability = physics["base_permeability_m2"] * grind_factor * tamp_factor * quality_factor * porosity_factor
    bed_depth = physics["reference_bed_depth_m"] * (inputs.dose_g / physics["reference_dose_g"]) ** physics["dose_depth_exponent"]
    viscosity = _viscosity(state_temperature_c, physics)
    r_bed = viscosity * bed_depth / (permeability * physics["puck_area_m2"])
    fines = physics["fines_amplitude_pa_s_m3"] * (1 - math.exp(-extracted_g / physics["fines_scale_g"]))
    late = 0.5 * physics["collapse_coefficient_pa_s_m3_g2"] * max(0.0, extracted_g - physics["collapse_threshold_g"]) ** 2
    r_extract = physics["extract_initial_pa_s_m3"] - fines + late
    r_dry = physics["dry_resistance_pa_s_m3"] * (1 - saturation) ** physics["saturation_exponent"]
    normal = r_bed + r_extract + r_dry
    normal = _clamp(normal, physics["min_resistance_pa_s_m3"], physics["max_resistance_pa_s_m3"])
    return normal, r_bed, r_extract, r_dry


def _hydraulic_state(
    pressure_bar: float,
    temperature_c: float,
    extracted_g: float,
    saturation: float,
    channel_active: bool,
    inputs: ShotInputs,
    physics: dict[str, Any],
    machine: dict[str, Any],
    remaining_water_ml: float,
    timestep: float,
) -> dict[str, Any]:
    normal, r_bed, r_extract, r_dry = _resistance_terms(temperature_c, extracted_g, saturation, inputs, physics)
    resistance = normal
    if channel_active:
        fraction = physics["channel_area_fraction"]
        channel_resistance = normal * physics["channel_resistance_ratio"]
        conductance = (1 - fraction) / normal + fraction / channel_resistance
        resistance = 1 / conductance
    pressure_pa = max(0.0, pressure_bar * 100000.0)
    maximum_flow_m3_s = machine["max_flow_ml_s"] * 1e-6
    flow_limited = False
    if pressure_pa > 0 and maximum_flow_m3_s > 0:
        machine_resistance = pressure_pa / maximum_flow_m3_s
        if resistance < machine_resistance:
            resistance = machine_resistance
            flow_limited = True
    flow_m3_s = pressure_pa / resistance if resistance > 0 else 0.0
    flow_ml_s = flow_m3_s * 1e6
    water_limited = False
    if remaining_water_ml <= 0:
        flow_ml_s = 0.0
        water_limited = True
    elif flow_ml_s * timestep > remaining_water_ml:
        flow_ml_s = max(0.0, remaining_water_ml / timestep)
        water_limited = True
        if flow_ml_s > 0:
            resistance = pressure_pa / (flow_ml_s * 1e-6)
        else:
            resistance = max(resistance, physics["max_resistance_pa_s_m3"])
    return {
        "flow_ml_s": flow_ml_s,
        "resistance_pa_s_m3": resistance,
        "r_bed_pa_s_m3": r_bed,
        "r_extract_pa_s_m3": r_extract,
        "r_dry_pa_s_m3": r_dry,
        "water_limited": water_limited,
        "flow_limited": flow_limited,
    }


def _initial_state(inputs: ShotInputs, profile: dict[str, Any], config: dict[str, Any], physics: dict[str, Any], pump_limit: float) -> PhysicalState:
    phase = profile["phases"][0]
    targets = targets_at(phase, 0, config)
    temperature = physics["initial_puck_temperature_c"]
    hydraulic = _hydraulic_state(0, temperature, 0, inputs.initial_saturation_fraction, False, inputs, physics, config["machine"], inputs.water_availability_ml, physics["timestep_s"])
    return PhysicalState(
        elapsed=0.0,
        phase_index=0,
        phase_id=phase["phase_id"],
        phase_elapsed=0.0,
        control_mode=phase["control_mode"],
        temperature_target_c=float(targets["temperature_c"]),
        pressure_target_bar=targets["pressure_target_bar"],
        flow_target_ml_s=targets["flow_target_ml_s"],
        pump_command_bar=0.0,
        pump_pressure_bar=0.0,
        pressure_bar=0.0,
        flow_ml_s=0.0,
        resistance_pa_s_m3=hydraulic["resistance_pa_s_m3"],
        r_bed_pa_s_m3=hydraulic["r_bed_pa_s_m3"],
        r_extract_pa_s_m3=hydraulic["r_extract_pa_s_m3"],
        r_dry_pa_s_m3=hydraulic["r_dry_pa_s_m3"],
        temperature_c=temperature,
        extracted_solids_g=0.0,
        saturation=inputs.initial_saturation_fraction,
        channel_active=False,
        channel_fraction=0.0,
        cumulative_water_g=0.0,
        retained_water_g=0.0,
        leaked_water_g=0.0,
        beverage_g=0.0,
        water_limited=inputs.water_availability_ml <= 0,
        flow_limited=False,
    )


def _state_dict(state: PhysicalState) -> dict[str, Any]:
    return asdict(state)


def _interpolate(previous: PhysicalState, current: PhysicalState, elapsed: float) -> PhysicalState:
    if current.elapsed == previous.elapsed:
        return copy.copy(current)
    fraction = (elapsed - previous.elapsed) / (current.elapsed - previous.elapsed)
    result = copy.copy(current)
    numeric_fields = (
        "phase_elapsed",
        "temperature_target_c",
        "pump_command_bar",
        "pump_pressure_bar",
        "pressure_bar",
        "flow_ml_s",
        "resistance_pa_s_m3",
        "r_bed_pa_s_m3",
        "r_extract_pa_s_m3",
        "r_dry_pa_s_m3",
        "temperature_c",
        "extracted_solids_g",
        "saturation",
        "channel_fraction",
        "cumulative_water_g",
        "retained_water_g",
        "leaked_water_g",
        "beverage_g",
    )
    for name in numeric_fields:
        setattr(result, name, getattr(previous, name) + fraction * (getattr(current, name) - getattr(previous, name)))
    for name in ("pressure_target_bar", "flow_target_ml_s"):
        before = getattr(previous, name)
        after = getattr(current, name)
        if before is not None and after is not None:
            setattr(result, name, before + fraction * (after - before))
    result.elapsed = elapsed
    return result


def _mean(values: Iterable[float]) -> float | None:
    values = list(values)
    return statistics.fmean(values) if values else None


def simulate_shot(
    profile: dict[str, Any],
    inputs: ShotInputs,
    config: dict[str, Any],
    faults: Iterable[str] = (),
    noise_seed: int = 0,
    include_internal_trace: bool = False,
) -> ShotResult:
    errors = validate_profile(profile, config)
    errors.extend(inputs.validate())
    if errors:
        raise ValueError("; ".join(errors))
    physics = effective_physics(config)
    machine = config["machine"]
    effects = config["fault_effects"]
    fault_set = set(faults)
    effective = _effective_inputs(inputs, fault_set, config)
    timestep = float(physics["timestep_s"])
    sampling_rate = float(physics["telemetry_sampling_rate_hz"])
    sample_interval = 1.0 / sampling_rate
    maximum_duration = float(physics["max_shot_duration_s"])
    pump_tau = physics["pump_time_constant_s"]
    physical_cap = min(machine["max_pressure_bar"], machine["hard_max_pressure_bar"])
    pump_limit = physical_cap
    if "pump_degradation" in fault_set:
        pump_tau *= effects["pump_degradation_time_multiplier"]
        pump_limit *= effects["pump_degradation_pressure_fraction"]
    state = _initial_state(effective, profile, config, physics, pump_limit)
    previous = state
    telemetry: list[dict[str, Any]] = []
    diagnostic_trace: list[dict[str, Any]] = []
    internal_trace: list[dict[str, Any]] | None = [] if include_internal_trace else None
    channel_events: list[dict[str, Any]] = []
    quality_flags: set[str] = set()
    noise_channels = {
        name: AR1Noise(
            phi=settings["phi"],
            sigma=settings["sigma"],
            bound=settings["bound"],
            minimum=settings["min"],
            maximum=settings["max"],
            rng=random.Random(stable_seed(noise_seed, name)),
        )
        for name, settings in physics["sensor_channels"].items()
    }
    next_diagnostic = 0.0
    diagnostic_interval = 1.0 / physics["diagnostic_sampling_rate_hz"]

    def emit(sample: PhysicalState, index: int, initial: bool = False) -> None:
        nonlocal next_diagnostic
        flags: list[str] = []
        if sample.water_limited:
            flags.append("water_limited")
        if sample.flow_limited:
            flags.append("machine_flow_limit")
        pressure_observation = noise_channels["pressure_bar"].observe(sample.pressure_bar, initial)
        flow_observation = noise_channels["flow_ml_s"].observe(sample.flow_ml_s, initial)
        temperature_observation = noise_channels["temperature_c"].observe(sample.temperature_c, initial)
        weight_observation = noise_channels["beverage_weight_g"].observe(sample.beverage_g, initial)
        if "pressure_sensor_drift" in fault_set and pressure_observation is not None:
            pressure_observation += effects["pressure_sensor_drift_bar_per_s"] * sample.elapsed
            pressure_observation = _clamp(pressure_observation, 0, physics["sensor_channels"]["pressure_bar"]["max"])
            flags.append("pressure_sensor_drift_suspected")
        if "temperature_sensor_drift" in fault_set and temperature_observation is not None:
            temperature_observation += effects["temperature_sensor_drift_c_per_s"] * sample.elapsed
            temperature_observation = _clamp(temperature_observation, 0, machine["max_temperature_c"])
            flags.append("temperature_sensor_drift_suspected")
        if "scale_disconnection" in fault_set:
            weight_observation = None
            flags.append("scale_disconnected")
        telemetry.append(
            {
                "sample_index": index,
                "elapsed_time_s": sample.elapsed,
                "phase_id": sample.phase_id,
                "phase_sequence": sample.phase_index + 1,
                "control_mode": sample.control_mode,
                "pressure_target_bar": sample.pressure_target_bar,
                "flow_target_ml_s": sample.flow_target_ml_s,
                "temperature_target_c": sample.temperature_target_c,
                "pressure_bar": pressure_observation,
                "flow_ml_s": flow_observation,
                "temperature_c": temperature_observation,
                "beverage_weight_g": weight_observation,
                "quality_flags": ",".join(flags),
            }
        )
        if sample.elapsed + 1e-12 >= next_diagnostic:
            diagnostic_trace.append(
                {
                    "sample_index": index,
                    "elapsed_time_s": sample.elapsed,
                    "phase_id": sample.phase_id,
                    "pressure_bar": sample.pressure_bar,
                    "flow_ml_s": sample.flow_ml_s,
                    "temperature_c": sample.temperature_c,
                    "beverage_weight_g": sample.beverage_g,
                    "extracted_solids_g": sample.extracted_solids_g,
                    "saturation_fraction": sample.saturation,
                    "resistance_pa_s_m3": sample.resistance_pa_s_m3,
                    "r_bed_pa_s_m3": sample.r_bed_pa_s_m3,
                    "r_extract_pa_s_m3": sample.r_extract_pa_s_m3,
                    "r_dry_pa_s_m3": sample.r_dry_pa_s_m3,
                    "channel_active": sample.channel_active,
                    "channel_fraction": sample.channel_fraction,
                    "cumulative_water_g": sample.cumulative_water_g,
                    "retained_water_g": sample.retained_water_g,
                    "leaked_water_g": sample.leaked_water_g,
                }
            )
            next_diagnostic = sample.elapsed + diagnostic_interval

    emit(state, 0, True)
    if internal_trace is not None:
        internal_trace.append(_state_dict(state))
    next_sample = sample_interval
    sample_index = 1
    end_reason = "empty_tank" if "empty_tank" in fault_set else None
    final_phase_holding = False
    max_steps = math.ceil(maximum_duration / timestep) + 1

    for _ in range(max_steps):
        if end_reason is not None or state.elapsed >= maximum_duration - 1e-12:
            break
        phase = profile["phases"][state.phase_index]
        targets = targets_at(phase, state.phase_elapsed, config)
        dt = min(timestep, maximum_duration - state.elapsed)
        if phase["control_mode"] == "pressure":
            desired_command = float(targets["pressure_target_bar"] or 0)
        else:
            error = float(targets["flow_target_ml_s"] or 0) - state.flow_ml_s
            desired_command = state.pump_command_bar + physics["flow_controller_gain"] * error * dt
        desired_command = _clamp(desired_command, 0, pump_limit)
        maximum_command_change = physics["pump_pressure_slew_bar_s"] * dt
        command = state.pump_command_bar + _clamp(desired_command - state.pump_command_bar, -maximum_command_change, maximum_command_change)
        pump_pressure = state.pump_pressure_bar + dt / pump_tau * (command - state.pump_pressure_bar)
        pump_pressure = _clamp(pump_pressure, 0, pump_limit)
        elapsed = state.elapsed + dt
        ripple = physics["pump_ripple_amplitude_bar"] * math.sin(2 * math.pi * physics["pump_ripple_frequency_hz"] * elapsed)
        pressure = _clamp(pump_pressure + ripple, 0, pump_limit)
        channel_active = state.channel_active
        if "channelling" in fault_set and not channel_active:
            if elapsed >= physics["channel_trigger_time_s"] and pressure >= physics["channel_trigger_pressure_bar"]:
                channel_active = True
                channel_events.append({"elapsed_time_s": elapsed, "pressure_bar": pressure, "area_fraction": physics["channel_area_fraction"]})
                quality_flags.add("channel_event_diagnostic")
        extraction_rate = physics["extraction_k0_per_s"] * math.exp(
            -physics["extraction_activation_energy_j_mol"] / (physics["gas_constant_j_mol_k"] * (state.temperature_c + 273.15))
        )
        grind_multiplier = (physics["reference_grind_um"] / effective.grind_size_um) ** effects["grind_extraction_exponent"]
        if channel_active:
            extraction_rate *= physics["channel_extraction_multiplier"]
        extracted = state.extracted_solids_g + dt * extraction_rate * grind_multiplier * max(0.0, effective.soluble_mass_g - state.extracted_solids_g)
        extracted = _clamp(extracted, 0, effective.soluble_mass_g)
        thermal_numerator = (
            physics["water_heat_transfer_w_k"] * (float(targets["temperature_c"]) - state.temperature_c)
            - physics["group_heat_transfer_w_k"] * (state.temperature_c - physics["group_temperature_c"])
            - physics["ambient_heat_transfer_w_k"] * (state.temperature_c - physics["ambient_temperature_c"])
        )
        temperature = state.temperature_c + dt * thermal_numerator / physics["puck_thermal_capacity_j_k"]
        temperature = _clamp(temperature, 0, machine["max_temperature_c"])
        headspace_factor = 1 + max(0.0, effective.headspace_ml) / physics["headspace_reference_ml"]
        wetting = physics["wetting_rate_per_s"] * (state.flow_ml_s / physics["wetting_reference_flow_ml_s"]) * (1 - state.saturation) / headspace_factor
        saturation = _clamp(state.saturation + dt * wetting, 0, 1)
        cumulative_water = state.cumulative_water_g + state.flow_ml_s * dt * physics["water_density_g_ml"]
        retained = min(physics["max_retained_water_g"], physics["retained_water_fraction"] * cumulative_water)
        leaked = state.leaked_water_g
        if "leakage" in fault_set:
            leaked += state.flow_ml_s * dt * physics["water_density_g_ml"] * physics["leakage_flow_fraction"]
        beverage = max(0.0, cumulative_water - retained + extracted - leaked)
        remaining_water = effective.water_availability_ml - cumulative_water / physics["water_density_g_ml"]
        hydraulic = _hydraulic_state(pressure, temperature, extracted, saturation, channel_active, effective, physics, machine, remaining_water, timestep)
        next_state = PhysicalState(
            elapsed=elapsed,
            phase_index=state.phase_index,
            phase_id=state.phase_id,
            phase_elapsed=state.phase_elapsed + dt,
            control_mode=phase["control_mode"],
            temperature_target_c=float(targets["temperature_c"]),
            pressure_target_bar=targets["pressure_target_bar"],
            flow_target_ml_s=targets["flow_target_ml_s"],
            pump_command_bar=command,
            pump_pressure_bar=pump_pressure,
            pressure_bar=pressure,
            flow_ml_s=hydraulic["flow_ml_s"],
            resistance_pa_s_m3=hydraulic["resistance_pa_s_m3"],
            r_bed_pa_s_m3=hydraulic["r_bed_pa_s_m3"],
            r_extract_pa_s_m3=hydraulic["r_extract_pa_s_m3"],
            r_dry_pa_s_m3=hydraulic["r_dry_pa_s_m3"],
            temperature_c=temperature,
            extracted_solids_g=extracted,
            saturation=saturation,
            channel_active=channel_active,
            channel_fraction=physics["channel_area_fraction"] if channel_active else 0.0,
            cumulative_water_g=cumulative_water,
            retained_water_g=retained,
            leaked_water_g=leaked,
            beverage_g=beverage,
            water_limited=hydraulic["water_limited"],
            flow_limited=hydraulic["flow_limited"],
        )
        previous = state
        state = next_state
        while next_sample <= state.elapsed + 1e-12:
            sampled = _interpolate(previous, state, next_sample)
            emit(sampled, sample_index)
            sample_index += 1
            next_sample += sample_interval
        if internal_trace is not None:
            internal_trace.append(_state_dict(state))
        shot_ended = False
        for condition in profile["shot_end_conditions"]:
            if condition_met(condition, state.elapsed, state.pressure_bar, state.beverage_g):
                end_reason = condition["type"]
                shot_ended = True
                break
        if shot_ended:
            break
        if remaining_water <= 1e-9:
            end_reason = "water_depletion"
            quality_flags.add("partial_shot")
            break
        phase_ended = any(
            condition_met(condition, state.phase_elapsed, state.pressure_bar, state.beverage_g)
            for condition in phase["end_conditions"]
        )
        if phase_ended:
            if state.phase_index < len(profile["phases"]) - 1:
                state.phase_index += 1
                next_phase = profile["phases"][state.phase_index]
                state.phase_id = next_phase["phase_id"]
                state.control_mode = next_phase["control_mode"]
                state.phase_elapsed = 0.0
            else:
                final_phase_holding = True
    if end_reason is None:
        end_reason = "max_duration"
        quality_flags.add("partial_shot")
    if telemetry[-1]["elapsed_time_s"] < state.elapsed - 1e-12:
        emit(state, sample_index)
    target_reached = state.beverage_g >= effective.target_beverage_g
    extraction_yield = 100 * state.extracted_solids_g / effective.dose_g
    physical_faults = fault_set - {"transmission_failure"}
    if state.beverage_g <= 0 or end_reason == "empty_tank":
        outcome = "failed"
    elif end_reason in {"water_depletion", "max_duration"}:
        outcome = "aborted"
        quality_flags.add("partial_shot")
    elif not target_reached or not 18 <= extraction_yield <= 24 or physical_faults:
        outcome = "completed_deviating"
    else:
        outcome = "successful"
    if not 18 <= extraction_yield <= 24:
        quality_flags.add("extraction_yield_outside_healthy_range_diagnostic")
    observed_weights = [row["beverage_weight_g"] for row in telemetry if row["beverage_weight_g"] is not None]
    final_observed_weight = observed_weights[-1] if observed_weights else None
    pressures = [row["pressure_bar"] for row in telemetry if row["pressure_bar"] is not None]
    flows = [row["flow_ml_s"] for row in telemetry if row["flow_ml_s"] is not None]
    temperatures = [row["temperature_c"] for row in telemetry if row["temperature_c"] is not None]
    early_count = max(1, len(flows) // 5)
    early_flow = _mean(flows[:early_count]) or 0
    flow_surge_ratio = max(flows) / early_flow if early_flow > 0.05 and flows else 0
    missing_weight_fraction = 1 - len(observed_weights) / len(telemetry) if telemetry else 1
    if missing_weight_fraction > 0:
        quality_flags.add("scale_data_missing")
    summary = {
        "outcome": outcome,
        "end_reason": end_reason,
        "duration_s": state.elapsed,
        "dose_g": effective.dose_g,
        "grind_size_um": effective.grind_size_um,
        "target_beverage_g": effective.target_beverage_g,
        "final_beverage_g": final_observed_weight,
        "beverage_ratio": final_observed_weight / effective.dose_g if final_observed_weight is not None else None,
        "max_pressure_bar": max(pressures) if pressures else None,
        "mean_pressure_bar": _mean(pressures),
        "pressure_std_bar": statistics.pstdev(pressures) if len(pressures) > 1 else 0,
        "max_flow_ml_s": max(flows) if flows else None,
        "mean_flow_ml_s": _mean(flows),
        "mean_temperature_c": _mean(temperatures),
        "flow_surge_ratio": flow_surge_ratio,
        "missing_weight_fraction": missing_weight_fraction,
        "phase_count": len({row["phase_id"] for row in telemetry}),
        "final_phase_holding": final_phase_holding,
        "quality_flags": sorted(flag for flag in quality_flags if not flag.endswith("_diagnostic")),
    }
    ground_truth = {
        "faults": sorted(fault_set),
        "original_inputs": asdict(inputs),
        "effective_inputs": asdict(effective),
        "basket_fill_fraction": effective.basket_fill_fraction,
        "headspace_ml": effective.headspace_ml,
        "soluble_mass_g": effective.soluble_mass_g,
        "extracted_solids_g": state.extracted_solids_g,
        "extraction_yield_percent": extraction_yield,
        "physical_final_beverage_g": state.beverage_g,
        "cumulative_water_g": state.cumulative_water_g,
        "retained_water_g": state.retained_water_g,
        "leaked_water_g": state.leaked_water_g,
        "final_saturation_fraction": state.saturation,
        "final_puck_temperature_c": state.temperature_c,
        "final_resistance_pa_s_m3": state.resistance_pa_s_m3,
        "final_r_bed_pa_s_m3": state.r_bed_pa_s_m3,
        "final_r_extract_pa_s_m3": state.r_extract_pa_s_m3,
        "final_r_dry_pa_s_m3": state.r_dry_pa_s_m3,
        "channel_events": channel_events,
        "physics_timestep_s": timestep,
        "telemetry_sampling_rate_hz": sampling_rate,
        "internal_step_count": len(internal_trace) if internal_trace is not None else math.ceil(state.elapsed / timestep) + 1,
        "diagnostic_trace": diagnostic_trace,
    }
    return ShotResult(summary, telemetry, ground_truth, internal_trace)
