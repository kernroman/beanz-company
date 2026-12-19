from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from beanz.analytics import Analytics, DashboardFilters
from beanz.catalog import Catalog
from beanz.config import PROJECT_ROOT, ConfigError, load_config, validate_simulation
from beanz.generation import GenerationService
from beanz.reports import generate_html_report
from beanz.rules import RuleError, RuleStore
from beanz.storage import RunStorage


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="beanz", description="Local Beans Model T simulation and analytics")
    parser.add_argument("--data-root", default=str(PROJECT_ROOT / "data"), help="Catalog and run storage directory")
    parser.add_argument("--config", help="Optional JSON configuration override")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate", help="Validate configuration, shared catalogs, and versioned rules")
    validate.set_defaults(handler=_validate)
    demo = subparsers.add_parser("demo", help="Generate the 100-machine, 30-day demo run")
    demo.add_argument("--name", default="Beanz 100-machine demo")
    demo.set_defaults(handler=_demo)
    generate = subparsers.add_parser("generate", help="Generate a run from the effective configuration")
    generate.add_argument("--name", required=True)
    generate.set_defaults(handler=_generate)
    rebuild = subparsers.add_parser("rebuild", help="Idempotently rebuild silver and gold for a run")
    rebuild.add_argument("--run-id", required=True)
    rebuild.set_defaults(handler=_rebuild)
    runs = subparsers.add_parser("list-runs", help="List persisted runs")
    runs.set_defaults(handler=_list_runs)
    report = subparsers.add_parser("report", help="Generate a static offline HTML report")
    report.add_argument("--run-id", required=True)
    report.add_argument("--output", required=True)
    report.add_argument("--filters", default="{}", help="DashboardFilters JSON object")
    report.set_defaults(handler=_report)
    return parser


def _progress(stage: str, completed: int, total: int | None, message: str) -> None:
    print(f"[{stage}] {completed}/{total if total is not None else '?'} — {message}", file=sys.stderr)


def _validate(args: argparse.Namespace, config: dict[str, Any]) -> int:
    catalog = Catalog(args.data_root, config)
    coffees = catalog.list_coffees()
    profiles = catalog.list_profiles()
    errors = validate_simulation(config, [row["coffee_id"] for row in coffees.records], [row["profile_id"] for row in profiles.records])
    errors.extend(coffees.errors)
    errors.extend(profiles.errors)
    store = RuleStore(args.data_root)
    store.ensure_defaults()
    for layer in ("silver", "gold"):
        try:
            store.load(layer)
        except (RuleError, ValueError) as exc:
            errors.append(f"{layer} rules: {exc}")
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"Valid configuration and rules: {len(coffees.records)} coffees, {len(profiles.records)} profiles, Beans Model T only")
    return 0


def _demo(args: argparse.Namespace, config: dict[str, Any]) -> int:
    demo_path = PROJECT_ROOT / "config" / "demo.json"
    config = load_config(demo_path)
    if args.config:
        with Path(args.config).open(encoding="utf-8") as handle:
            custom_override = json.load(handle)
        from beanz.config import deep_merge
        config = deep_merge(config, custom_override)
    run = GenerationService(args.data_root, config).generate(args.name, config, _progress)
    print(json.dumps({"run_id": run["run_id"], "status": run["status"], "counts": run["counts"]}, indent=2))
    return 0 if run["status"] in {"completed", "partial"} else 1


def _generate(args: argparse.Namespace, config: dict[str, Any]) -> int:
    run = GenerationService(args.data_root, config).generate(args.name, config, _progress)
    print(json.dumps({"run_id": run["run_id"], "status": run["status"], "counts": run["counts"]}, indent=2))
    return 0 if run["status"] in {"completed", "partial"} else 1


def _rebuild(args: argparse.Namespace, config: dict[str, Any]) -> int:
    storage = RunStorage(args.data_root)
    run = storage.load_run(args.run_id)
    rebuilt = GenerationService(args.data_root, run["configuration"]).rebuild(args.run_id)
    print(json.dumps({"run_id": rebuilt["run_id"], "status": rebuilt["status"], "counts": rebuilt["counts"]}, indent=2))
    return 0


def _list_runs(args: argparse.Namespace, config: dict[str, Any]) -> int:
    print(json.dumps(RunStorage(args.data_root).list_runs(), indent=2))
    return 0


def _report(args: argparse.Namespace, config: dict[str, Any]) -> int:
    values = json.loads(args.filters)
    if not isinstance(values, dict):
        raise ConfigError("filters: expected a JSON object")
    filters = DashboardFilters(**values)
    analytics = Analytics(RunStorage(args.data_root), args.run_id)
    content = generate_html_report(analytics, filters)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    print(output)
    return 0


def main() -> int:
    parser = _parser()
    args = parser.parse_args()
    config = load_config(args.config)
    return int(args.handler(args, config))


if __name__ == "__main__":
    raise SystemExit(main())
