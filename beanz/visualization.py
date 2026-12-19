from __future__ import annotations

from typing import Any

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from beanz.profiles import ramp_duration, targets_at

PRESSURE_COLOR = "red"
FLOW_COLOR = "blue"
TEMPERATURE_COLOR = "green"
WEIGHT_COLOR = "#8B5A2B"
FLOW_BACKGROUND = "#ADD8E6"
PRESSURE_BACKGROUND = "#F4CCCC"


def _phase_segments(rows: list[dict[str, Any]]) -> list[tuple[float, float, str, str]]:
    if not rows:
        return []
    segments: list[tuple[float, float, str, str]] = []
    start = float(rows[0]["elapsed_time_s"])
    phase_id = rows[0]["phase_id"]
    mode = rows[0]["control_mode"]
    for row in rows[1:]:
        if row["phase_id"] != phase_id or row["control_mode"] != mode:
            end = float(row["elapsed_time_s"])
            segments.append((start, end, phase_id, mode))
            start = end
            phase_id = row["phase_id"]
            mode = row["control_mode"]
    segments.append((start, float(rows[-1]["elapsed_time_s"]), phase_id, mode))
    return segments


def _style_shot_axes(figure: go.Figure) -> None:
    figure.update_yaxes(title_text="Pressure (bar) / Flow (mL/s)", range=[0, 10], secondary_y=False)
    figure.update_yaxes(title_text="Temperature (°C) / Beverage weight (g)", range=[0, 100], secondary_y=True)
    figure.update_xaxes(title_text="Elapsed time (s)")
    figure.update_layout(hovermode="x unified", legend_title_text="Trace / axis")


def shot_figure(telemetry: list[dict[str, Any]]) -> go.Figure:
    figure = make_subplots(specs=[[{"secondary_y": True}]])
    elapsed = [row["elapsed_time_s"] for row in telemetry]
    pressure_target = [row.get("pressure_target_bar") if row["control_mode"] == "pressure" else None for row in telemetry]
    flow_target = [row.get("flow_target_ml_s") if row["control_mode"] == "flow" else None for row in telemetry]
    figure.add_trace(go.Scatter(x=elapsed, y=[row.get("pressure_bar") for row in telemetry], name="Actual pressure (bar), primary", line={"color": PRESSURE_COLOR}, connectgaps=False), secondary_y=False)
    figure.add_trace(go.Scatter(x=elapsed, y=pressure_target, name="Target pressure (bar), primary", line={"color": PRESSURE_COLOR, "dash": "dash"}, connectgaps=False), secondary_y=False)
    figure.add_trace(go.Scatter(x=elapsed, y=[row.get("flow_ml_s") for row in telemetry], name="Actual flow (mL/s), primary", line={"color": FLOW_COLOR}, connectgaps=False), secondary_y=False)
    figure.add_trace(go.Scatter(x=elapsed, y=flow_target, name="Target flow (mL/s), primary", line={"color": FLOW_COLOR, "dash": "dash"}, connectgaps=False), secondary_y=False)
    figure.add_trace(go.Scatter(x=elapsed, y=[row.get("temperature_c") for row in telemetry], name="Actual temperature (°C), secondary", line={"color": TEMPERATURE_COLOR}, connectgaps=False), secondary_y=True)
    figure.add_trace(go.Scatter(x=elapsed, y=[row.get("temperature_target_c") for row in telemetry], name="Target temperature (°C), secondary", line={"color": TEMPERATURE_COLOR, "dash": "dash"}), secondary_y=True)
    figure.add_trace(go.Scatter(x=elapsed, y=[row.get("beverage_weight_g") for row in telemetry], name="Beverage weight (g), secondary", line={"color": WEIGHT_COLOR}, connectgaps=False), secondary_y=True)
    for start, end, phase_id, mode in _phase_segments(telemetry):
        color = FLOW_BACKGROUND if mode == "flow" else PRESSURE_BACKGROUND
        figure.add_vrect(x0=start, x1=end, fillcolor=color, opacity=0.18, line_width=0, layer="below")
        figure.add_annotation(x=(start + end) / 2, y=1, yref="y domain", text=f"{phase_id}<br>{mode}", showarrow=False, bgcolor=color, opacity=0.8)
    _style_shot_axes(figure)
    return figure


def profile_figure(profile: dict[str, Any], config: dict[str, Any]) -> go.Figure:
    figure = make_subplots(specs=[[{"secondary_y": True}]])
    offset = 0.0
    for phase in profile["phases"]:
        duration = min(ramp_duration(phase, config), config["limits"]["max_phase_duration_s"])
        times = [duration * index / 50 for index in range(51)]
        targets = [targets_at(phase, value, config) for value in times]
        elapsed = [offset + value for value in times]
        mode = phase["control_mode"]
        if mode == "pressure":
            figure.add_trace(go.Scatter(x=elapsed, y=[row["pressure_target_bar"] for row in targets], name=f"{phase['phase_id']} pressure (bar)", line={"color": PRESSURE_COLOR}, legendgroup=phase["phase_id"]), secondary_y=False)
        else:
            figure.add_trace(go.Scatter(x=elapsed, y=[row["flow_target_ml_s"] for row in targets], name=f"{phase['phase_id']} flow (mL/s)", line={"color": FLOW_COLOR}, legendgroup=phase["phase_id"]), secondary_y=False)
        figure.add_trace(go.Scatter(x=elapsed, y=[row["temperature_c"] for row in targets], name=f"{phase['phase_id']} temperature (°C)", line={"color": TEMPERATURE_COLOR, "dash": "dot"}, legendgroup=phase["phase_id"], showlegend=False), secondary_y=True)
        color = FLOW_BACKGROUND if mode == "flow" else PRESSURE_BACKGROUND
        figure.add_vrect(x0=offset, x1=offset + duration, fillcolor=color, opacity=0.18, line_width=0, layer="below")
        figure.add_annotation(x=offset + duration / 2, y=1, yref="y domain", text=f"{phase['phase_id']}<br>{mode}", showarrow=False, bgcolor=color)
        offset += duration
    _style_shot_axes(figure)
    figure.update_layout(title=f"{profile['name']} — version {profile['version']}")
    return figure


def trend_figure(rows: list[dict[str, Any]]) -> go.Figure:
    figure = make_subplots(specs=[[{"secondary_y": True}]])
    dates = [row["shot_date"] for row in rows]
    figure.add_trace(go.Bar(x=dates, y=[row["shot_count"] for row in rows], name="Shots", marker_color=FLOW_COLOR), secondary_y=False)
    figure.add_trace(go.Scatter(x=dates, y=[row["beverage_mass_g"] for row in rows], name="Beverage mass (g)", line={"color": WEIGHT_COLOR}), secondary_y=True)
    figure.update_yaxes(title_text="Shots", secondary_y=False)
    figure.update_yaxes(title_text="Beverage mass (g)", secondary_y=True)
    figure.update_xaxes(title_text="Shot date")
    return figure


def comparison_figure(rows: list[dict[str, Any]], dimension: str) -> go.Figure:
    figure = go.Figure(go.Bar(x=[str(row["dimension"]) for row in rows], y=[row["shot_count"] for row in rows], marker_color=FLOW_COLOR, name="Shots"))
    figure.update_xaxes(title_text=dimension.replace("_", " ").title())
    figure.update_yaxes(title_text="Shots")
    return figure


def map_figure(rows: list[dict[str, Any]]) -> go.Figure:
    figure = go.Figure(go.Scattergeo(
        lon=[row["longitude"] for row in rows],
        lat=[row["latitude"] for row in rows],
        text=[f"{row['city']}<br>Shots: {row['shot_count']}<br>Active users: {row['active_users']}<br>Beanz BaristaMasta Bro instances: {row['beanz_baristamasta_bro_instances']}" for row in rows],
        marker={"size": [8 + min(30, row["shot_count"]) for row in rows], "color": FLOW_COLOR, "opacity": 0.65},
        name="Beanz BaristaMasta Bro households",
        hovertemplate="%{text}<extra></extra>",
    ))
    figure.update_geos(
        scope="europe",
        center={"lat": 47.7, "lon": 13.4},
        projection_scale=5.5,
        showcountries=True,
        showland=True,
        landcolor="#F2F2F2",
        showocean=True,
        oceancolor="#FFFFFF",
        bgcolor="#FFFFFF",
    )
    figure.update_layout(title="Synthetic Austrian activity — Beanz BaristaMasta Bro", margin={"l": 0, "r": 0, "t": 50, "b": 0})
    return figure
