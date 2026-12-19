from __future__ import annotations

import html
import json
from typing import Any

from beanz.analytics import Analytics, DashboardFilters
from beanz.manifests import latest_manifest
from beanz.util import utc_now
from beanz.visualization import comparison_figure, map_figure, trend_figure


def _escape(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _table(rows: list[dict[str, Any]], columns: list[tuple[str, str]]) -> str:
    header = "".join(f"<th>{_escape(label)}</th>" for _, label in columns)
    body = []
    for row in rows:
        cells = "".join(f"<td>{_escape(row.get(key))}</td>" for key, _ in columns)
        body.append(f"<tr>{cells}</tr>")
    return f"<table><thead><tr>{header}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def generate_html_report(analytics: Analytics, filters: DashboardFilters | None = None) -> str:
    filters = filters or DashboardFilters()
    kpis = analytics.kpis(filters)
    trends = analytics.trends(filters)
    profiles = analytics.comparison("profile_name", filters)
    regions = analytics.comparison("region", filters)
    points = analytics.map_points(filters)
    findings = analytics.findings(filters, 200)
    shots = analytics.filtered_shots(filters, 25)
    sequences = analytics.storage.read_dataset(analytics.run_id, "dial_in_summary", 200)
    if not sequences:
        sequences = analytics.dial_in_sequences(filters, 200)
    elif filters.active():
        shot_ids = {row["shot_event_id"] for row in analytics.filtered_shots(filters, 5000)}
        sequences = [row for row in sequences if shot_ids.intersection(json.loads(row["shot_ids_json"]))]
    manifest = latest_manifest(analytics.storage, analytics.run_id, "gold")
    gold_lineage = ""
    if manifest:
        configuration = manifest["configuration"]
        lineage = {
            "build_id": manifest["build_id"],
            "status": manifest["status"],
            "configuration_id": configuration["configuration_id"],
            "configuration_version": configuration["version"],
            "source_layers": configuration["source_layers"],
            "configuration_sha256": manifest["configuration_sha256"],
            "input_hash": manifest["input_hash"],
        }
        gold_lineage = f"<h2>Gold build lineage</h2><pre>{_escape(json.dumps(lineage, indent=2))}</pre>"
        for batch in analytics.storage.iter_dataset(analytics.run_id, "gold_aggregates"):
            run_row = next((row for row in batch if row["grain"] == "run"), None)
            if run_row and "bronze" in configuration["source_layers"]:
                gold_lineage += f"<p>Optional Bronze scope: {run_row.get('receipt_count')} receipts and {run_row.get('duplicate_receipt_count')} repeat deliveries.</p>"
            if run_row:
                break
    charts: list[str] = []
    if trends:
        charts.append(trend_figure(trends).to_html(full_html=False, include_plotlyjs=True, config={"responsive": True}))
    if profiles:
        charts.append(comparison_figure(profiles, "profile").to_html(full_html=False, include_plotlyjs=False, config={"responsive": True}))
    if regions:
        charts.append(comparison_figure(regions, "region").to_html(full_html=False, include_plotlyjs=False, config={"responsive": True}))
    if points:
        charts.append(map_figure(points).to_html(full_html=False, include_plotlyjs=False, config={"responsive": True}))
    kpi_rows = [
        {"metric": "Shots", "value": kpis["shot_count"], "definition": "Curated unique shots in the active filter scope"},
        {"metric": "Active users", "value": kpis["active_users"], "definition": "Distinct synthetic users with a curated shot"},
        {"metric": "Active Beanz BaristaMasta Bro instances", "value": kpis["active_machines"], "definition": "Distinct machine instances with a curated shot"},
        {"metric": "Shots per active user", "value": f"{kpis['shots_per_active_user']:.3f}", "definition": "Shot count divided by active users"},
        {"metric": "Beverage mass (g)", "value": f"{kpis['beverage_mass_g']:.3f}", "definition": "Sum of nonmissing final scale measurements"},
        {"metric": "Mean duration (s)", "value": f"{kpis['mean_duration_s']:.3f}" if kpis["mean_duration_s"] is not None else "", "definition": "Mean curated shot duration"},
        {"metric": "Successful rate", "value": f"{kpis['successful_rate']:.2%}", "definition": "Successful shots divided by filtered shots"},
        {"metric": "Deviating rate", "value": f"{kpis['deviating_rate']:.2%}", "definition": "Completed-but-deviating shots divided by filtered shots"},
        {"metric": "Aborted rate", "value": f"{kpis['aborted_rate']:.2%}", "definition": "Aborted shots divided by filtered shots"},
        {"metric": "Transmission completeness", "value": f"{kpis['transmission_completeness']:.2%}" if kpis["transmission_completeness"] is not None else "", "definition": kpis["transmission_scope"]},
    ]
    finding_rows = [
        {
            "shot": row["shot_event_id"],
            "issue": row["issue_type"],
            "category": row["category"],
            "severity": row["severity"],
            "score": f"{row['score']:.3f}",
            "evidence": row["evidence_json"],
            "recommendation": row["recommendation"],
        }
        for row in findings
    ]
    shot_rows = [
        {
            "shot": row["shot_event_id"],
            "timestamp": row["shot_timestamp_utc"],
            "outcome": row["outcome"],
            "duration": row["duration_s"],
            "profile": f"{row['profile_name']} v{row['profile_version']}",
        }
        for row in shots
    ]
    sequence_rows = [
        {
            "sequence": row["sequence_id"],
            "user": row["user_id"],
            "shots": row["shot_count"],
            "sweet_spot": row["sweet_spot_reached"],
            "attempts": row["attempts_to_sweet_spot"] if row["attempts_to_sweet_spot"] is not None else "Censored / not reached",
        }
        for row in sequences
    ]
    run = analytics.run
    filter_text = json.dumps(filters.active(), indent=2, sort_keys=True)
    methodology = """
        <li>All people, machines, locations, shots, and diagnoses are synthetic.</li>
        <li>Findings are transparent heuristic inferences, not authoritative service diagnoses.</li>
        <li>Business analytics use curated silver shots and telemetry; diagnostic ground-truth fault labels are excluded.</li>
        <li>Duplicate deliveries are deduplicated by (run_id, shot_event_id); missing transmissions remain missing.</li>
        <li>Missing sensor measurements are not imputed. Beverage-mass KPIs use available final scale measurements.</li>
        <li>The coupled physics model is for software demonstration and analytics, not validated engineering or real equipment control.</li>
    """
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Beanz report — {_escape(run['name'])}</title>
<style>
body{{font-family:Arial,sans-serif;max-width:1200px;margin:2rem auto;padding:0 1rem;color:#222;line-height:1.45}}
h1,h2{{color:#3b2416}}table{{border-collapse:collapse;width:100%;margin:1rem 0;font-size:.9rem}}
th,td{{border:1px solid #ccc;padding:.45rem;text-align:left;vertical-align:top}}th{{background:#eee}}
.meta{{background:#f7f3ef;padding:1rem;border-radius:.4rem}}.note{{border-left:4px solid #8b5a2b;padding:.7rem;background:#fff8ee}}
@media print{{body{{max-width:none;margin:0}}h2{{break-before:page}}table,.meta{{break-inside:avoid}}.plotly-graph-div{{max-width:100%}}}}
</style></head><body>
<h1>Beanz synthetic analytics report</h1>
<div class="meta"><strong>Run:</strong> {_escape(run['name'])}<br><strong>Run ID:</strong> {_escape(run['run_id'])}<br>
<strong>Generated:</strong> {_escape(run.get('created_at_utc'))}<br><strong>Completed:</strong> {_escape(run.get('completed_at_utc'))}<br>
<strong>Report generated:</strong> {_escape(utc_now())}<br><strong>Detector:</strong> {_escape(run.get('detector_version') or run.get('silver_rule_set_id'))}</div>
{gold_lineage}
<h2>Active filters</h2><pre>{_escape(filter_text)}</pre>
<h2>KPI summaries</h2>{_table(kpi_rows, [('metric', 'Metric'), ('value', 'Value'), ('definition', 'Definition / denominator')])}
<h2>Charts</h2>{''.join(charts) if charts else '<p>No data matches the active filters.</p>'}
<h2>Findings</h2><p class="note">These findings are synthetic heuristic inferences and require investigation.</p>
{_table(finding_rows, [('shot', 'Shot ID'), ('issue', 'Issue'), ('category', 'Category'), ('severity', 'Severity'), ('score', 'Score'), ('evidence', 'Evidence'), ('recommendation', 'Recommended action')]) if finding_rows else '<p>No findings in this filter scope.</p>'}
<h2>Dial-in sequences</h2>{_table(sequence_rows, [('sequence', 'Sequence ID'), ('user', 'Synthetic user ID'), ('shots', 'Shots'), ('sweet_spot', 'Sweet spot reached'), ('attempts', 'Attempts / censoring')]) if sequence_rows else '<p>No sequences in this filter scope.</p>'}
<h2>Representative shot references</h2>{_table(shot_rows, [('shot', 'Shot ID'), ('timestamp', 'Timestamp UTC'), ('outcome', 'Outcome'), ('duration', 'Duration (s)'), ('profile', 'Resolved profile')]) if shot_rows else '<p>No representative shots.</p>'}
<h2>Methodology and limitations</h2><ul>{methodology}</ul>
</body></html>"""
