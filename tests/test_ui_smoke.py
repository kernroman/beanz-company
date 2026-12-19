from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from beanz.catalog import Catalog
from beanz.config import load_config
from beanz.generation import GenerationService
from beanz.processing import process_layer
from beanz.storage import RunStorage
from conftest import ROOT

VIEWS = ["Coffee & Profile Database", "Data Generator", "Silver", "Gold", "Lab", "Export", "Data Flow"]


def test_exact_seven_top_level_views(catalog_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("BEANZ_DATA_ROOT", str(catalog_root))
    monkeypatch.delenv("BEANZ_CONFIG", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    app.run()
    assert not app.exception
    assert not app.error
    assert app.title[0].value == "Coffee & Profile Database"
    navigation = next(radio for radio in app.radio if radio.label == "Top-level view")
    assert navigation.options == VIEWS
    for view in VIEWS[1:]:
        next(radio for radio in app.radio if radio.label == "Top-level view").set_value(view)
        app.run()
        assert not app.exception
        assert not app.error
        assert app.title[0].value == view
        assert next(radio for radio in app.radio if radio.label == "Top-level view").options == VIEWS


@pytest.fixture(scope="module")
def persisted_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("beanz-ui-run")
    for name in ("coffee", "profiles", "rules"):
        shutil.copytree(ROOT / "data" / name, root / name)
    config = load_config({"limits": {"min_duration_days": 1}})
    config["simulation"].update({"households": 1, "min_people": 2, "max_people": 2, "duration_days": 1, "shots_per_user_day_mean": 3.0, "batch_size": 2})
    config["simulation"]["fault_probabilities"] = {name: 0.0 for name in config["simulation"]["fault_probabilities"]}
    config["simulation"]["transmission"].update({"duplicate_probability": 0.2, "retry_probability": 0.1, "missing_probability": 0.0, "malformed_probability": 0.0})
    run = GenerationService(str(root), config).generate("UI persisted run", config)
    storage = RunStorage(root)
    process_layer(storage, run["run_id"], "silver", "UI fixture Silver")
    process_layer(storage, run["run_id"], "gold", "UI fixture Gold")
    return root


def test_layer_views_render_with_persisted_run(persisted_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("BEANZ_DATA_ROOT", str(persisted_root))
    monkeypatch.delenv("BEANZ_CONFIG", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    app.radio[0].set_value("Silver")
    app.run()
    assert not app.exception
    assert not app.error
    next(radio for radio in app.radio if radio.label == "Silver workflow").set_value("Rules & build")
    app.run()
    assert not app.exception
    assert not app.error
    assert "Process Bronze → Silver" in {button.label for button in app.button}
    next(radio for radio in app.radio if radio.label == "Top-level view").set_value("Gold")
    app.run()
    assert not app.exception
    assert not app.error
    next(radio for radio in app.radio if radio.label == "Gold workflow").set_value("Build & rules")
    app.run()
    assert not app.exception
    assert not app.error
    assert "Process Silver → Gold" in {button.label for button in app.button}
    next(radio for radio in app.radio if radio.label == "Gold workflow").set_value("Dashboard")
    app.run()
    assert not app.exception
    assert not app.error
    next(radio for radio in app.radio if radio.label == "Top-level view").set_value("Export")
    app.run()
    assert not app.exception
    assert not app.error
    next(radio for radio in app.radio if radio.label == "Export mode").set_value("dataset_table")
    app.run()
    assert not app.exception
    assert not app.error
    next(radio for radio in app.radio if radio.label == "Top-level view").set_value("Data Flow")
    app.run()
    assert not app.exception
    assert not app.error
    assert app.title[0].value == "Data Flow"


def test_lab_ui_simulation_is_ephemeral_until_explicit_save(catalog_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("BEANZ_DATA_ROOT", str(catalog_root))
    monkeypatch.delenv("BEANZ_CONFIG", raising=False)
    config = load_config()
    catalog = Catalog(catalog_root, config)
    coffee_id = catalog.list_coffees().records[0]["coffee_id"]
    profile_id = catalog.list_profiles().records[0]["profile_id"]
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    app.radio[0].set_value("Lab")
    app.run()
    next(select for select in app.selectbox if select.label == "Database coffee (exactly one)").set_value(coffee_id)
    next(select for select in app.selectbox if select.label == "Database profile (exactly one)").set_value(profile_id)
    app.run()
    next(button for button in app.button if button.label == "Simulate Shot").click()
    app.run()
    assert not app.exception
    assert not app.error
    assert not (catalog_root / "runs").exists()
    assert "Save to Bronze as one-shot run" in {button.label for button in app.button}
    next(button for button in app.button if button.label == "Save to Bronze as one-shot run").click()
    app.run()
    assert not app.exception
    assert not app.error
    runs = RunStorage(catalog_root).list_runs()
    assert len(runs) == 1
    assert runs[0]["status"] == "completed"
    assert runs[0]["counts"]["curated_shots"] is None


def test_lab_ui_potential_error_controls(catalog_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("BEANZ_DATA_ROOT", str(catalog_root))
    monkeypatch.delenv("BEANZ_CONFIG", raising=False)
    config = load_config()
    catalog = Catalog(catalog_root, config)
    coffee_id = catalog.list_coffees().records[0]["coffee_id"]
    profile_id = catalog.list_profiles().records[0]["profile_id"]
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    app.radio[0].set_value("Lab")
    app.run()
    next(select for select in app.selectbox if select.label == "Database coffee (exactly one)").set_value(coffee_id)
    next(select for select in app.selectbox if select.label == "Database profile (exactly one)").set_value(profile_id)
    next(radio for radio in app.radio if radio.label == "Potential error mode").set_value("none")
    app.run()
    next(button for button in app.button if button.label == "Simulate Shot").click()
    app.run()
    assert not app.exception
    assert not app.error
    first_result = app.session_state["lab_result"]
    assert first_result["fault_control"]["mode"] == "none"
    assert first_result["ground_truth"]["faults"] == []

    next(radio for radio in app.radio if radio.label == "Potential error mode").set_value("selected")
    app.run()
    assert app.session_state["lab_result"]["shot_id"] == first_result["shot_id"]
    fault_select = next(select for select in app.multiselect if select.label == "Selected potential errors")
    assert "Channelling" in fault_select.options
    assert "Transmission failure" not in fault_select.options
    fault_select.set_value(["channelling", "poor_tamping"])
    app.run()
    next(button for button in app.button if button.label == "Simulate Shot").click()
    app.run()
    assert not app.exception
    assert not app.error
    selected_result = app.session_state["lab_result"]
    assert selected_result["shot_id"] != first_result["shot_id"]
    assert selected_result["fault_control"]["mode"] == "selected"
    assert selected_result["fault_control"]["selected_faults"] == ["channelling", "poor_tamping"]
    assert set(selected_result["ground_truth"]["faults"]) == {"channelling", "poor_tamping"}
    assert not (catalog_root / "runs").exists()
