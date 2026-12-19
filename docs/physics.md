# Physics and fault semantics

## Units and integration

Configuration and telemetry use seconds, bar, mL/s, °C, and grams. The solver converts pressure to Pa (`1 bar = 100000 Pa`) and volumetric flow to m³/s (`1 mL/s = 1e-6 m³/s`). Thermodynamic calculations use kelvin. The default fixed integration step is 0.005 s and validation rejects steps above 0.010 s. Telemetry defaults to 10 Hz and diagnostic latent traces default to 1 Hz; neither changes the integration step.

The Beanz BaristaMasta Bro has a fixed hard physical maximum of **10 bar**. Pressure targets above 10 bar are invalid. Pump commands, degraded/faulted operation, first-order response, ripple, realized physical pressure, and pressure-sensor observations are all clamped to their documented bounds and can never exceed 10 bar. The pressure sensor range is exactly `[0,10]` bar.

This is a synthetic demonstration model, not a validated engineering model.

## Coupled state

Each internal state contains pump command and pressure, puck-inlet pressure, delivered flow, bed/extraction/dry resistance terms, effective resistance, extracted-solids mass `E`, puck temperature, saturation, channel state, cumulative water, retained water, leakage, and beverage mass.

### Hydraulics

The porous-bed term is:

```text
R_bed = μ(T_puck) · L(dose) / (k_bed(grind, tamp, quality, porosity) · A)
Q = ΔP / R_eff
```

Permeability increases with grind size and porosity and decreases with tamp pressure. Bed depth increases with dose. Water viscosity decreases as puck temperature rises. Normal resistance is:

```text
R_normal = R_bed + R_extract(E) + R_dry · (1 − S)^n
R_extract(E) = R_x0 − a_f · (1 − exp(−E/E_f)) + (a_c/2) · max(0, E − E_c)^2
```

The fines term reduces resistance early; the configurable collapse term can increase it late. Saturation follows a bounded flow/headspace law, so greater headspace slows wetting and increasing saturation reduces dry resistance. A machine-limit resistance and explicit partial-flow water-depletion convention keep delivered flow within configured bounds while preserving the documented hydraulic relation.

Pressure mode applies a bounded-slew target to a first-order pump. Flow mode uses bounded integral feedback on realized flow error; target flow is never assigned directly. Pump ripple is bounded by machine limits.

### Extraction and temperature

```text
dE/dt = k(T_puck) · (M_soluble − E)
k(T) = k0 · exp(−Ea/(R_g · T_K))
EY(%) = 100 · E_final / dose_g
```

Grind also modifies the extraction-rate multiplier. `E` is bounded by `0 ≤ E ≤ M_soluble`, and yield is monotonically nondecreasing.

Puck temperature has finite thermal capacity and explicit heat transfer from brew water plus losses to group head and ambient:

```text
C_p · dT_p/dt = h_w·A_w·(T_w − T_p) − h_g·A_g·(T_p − T_g) − h_a·A_a·(T_p − T_a)
```

Temperature affects both viscosity and Arrhenius extraction. Sensor noise and drift never alter this latent state.

### Beverage mass balance

```text
m_beverage = ρ_water · ∫Q dt − m_retained_water + E − m_leaked_water
m_retained_water = min(configured_capacity, configured_fraction · cumulative_water)
```

Retained water is capped at a configurable fraction of cumulative water, and leakage is a configured fraction of delivered flow. These conventions keep physical cumulative beverage mass nondecreasing. Shot summaries use the final available scale observation; latent physical mass is stored only in diagnostics.

### Profiles and termination

Phases execute sequentially. Targets ramp linearly over the configured elapsed-time ending condition, or over the configured maximum duration when no time ramp is specified. Shot-level conditions are evaluated throughout the shot before phase advancement. The first satisfied phase condition advances the phase. After the final phase condition, terminal targets are held until a shot-level condition or maximum-duration safety limit ends the shot. Pump/command state remains bounded across transitions.

Outcomes are deterministic:

- `failed`: no beverage or an empty tank.
- `aborted`: water depletion or maximum-duration safety termination.
- `completed_deviating`: a programmed stop without the target, out-of-range yield, or an injected physical/sensor fault.
- `successful`: target reached, yield in the configured healthy 18–24% band, and no injected fault.

## Faults

Probabilities are independent and scoped by run seed and shot ID. A deterministic global shot index can force one fault without rescoping unrelated random streams.

Lab exposes the applicable shot/measurement faults through **Configured probabilities**, **No potential errors**, and **Selected potential errors** modes. No-error and selected modes override configured probabilities and forced-fault settings for that Lab shot. The selected mode and fault IDs are retained as provenance; actual random outcomes remain diagnostic ground truth. `transmission_failure` is exclusive to Data Generator because Lab has no transmission step.

| Fault | Mechanism |
|---|---|
| Empty tank | Zero available water; immediate failed shot |
| Water depletion | Available water limited to a configurable target fraction; partial final flow and aborted outcome |
| Poor tamping | Reduced tamp quality and pressure change bed permeability |
| Incorrect grind | Configurable grind multiplier changes permeability, flow, contact time, and extraction rate |
| Incorrect dose | Configurable dose multiplier changes soluble mass, bed depth, fill, and headspace |
| Channelling | Pressure/time-triggered localized conductance combines normal and low-resistance paths; extraction contact is reduced |
| Leakage | Configurable delivered-flow fraction is diverted and deducted from beverage mass |
| Pump degradation | Longer pump time constant and lower pressure capability |
| Temperature-sensor drift | Time-linear observation drift only |
| Pressure-sensor drift | Time-linear observation drift only |
| Scale disconnection | Beverage-weight observations are null; physical extraction continues |
| Transmission failure | Shot is generated but its delivery is omitted; it remains absent from silver |

Channelling uses `1/R_eff = (1−f_ch)/R_normal + f_ch/R_channel`, with `R_channel < R_normal`. The event, area fraction, and trigger are diagnostic ground truth. It produces an abrupt flow increase and normally lower yield than a matched non-channel shot.

## Sensor observations

Each channel has an independent deterministic random stream derived from the run seed, shot ID, and channel name. The AR(1) process is:

```text
e_t = φ · e_(t−1) + ε_t,  ε_t ~ Normal(0, σ²)
```

The initial state is drawn from the stationary distribution with standard deviation `σ/sqrt(1−φ²)`. Applied noise is clipped to the configured channel bound and observations are clipped to sensor range. Sensor faults are applied separately and explicitly flagged. Identical configuration and seeds reproduce every channel realization; changing analytics does not consume generation randomness.
