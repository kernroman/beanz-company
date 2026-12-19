from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from beanz.config import load_config
from beanz.generation import GenerationService
from conftest import ROOT

VIEWS = ["Coffee & Profile Database", "Data Generator", "Silver", "Gold", "Export"]


def test_exact_five_top_level_views(catalog_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("BEANZ_DATA_ROOT", str(catalog_root))
    monkeypatch.delenv("BEANZ_CONFIG", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    app.run()
    assert not app.exception
    assert app.title[0].value == "Coffee & Profile Database"
    navigation = app.radio[0]
    assert navigation.label == "Top-level view"
    assert navigation.options == VIEWS
    for view in VIEWS[1:]:
        app.radio[0].set_value(view)
        app.run()
        assert not app.exception
        assert app.title[0].value == view
        assert app.radio[0].options == VIEWS


@pytest.fixture(scope="module")
def persisted_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("beanz-ui-run")
    for name in ("coffee", "profiles", "rules"):
        shutil.copytree(ROOT / "data" / name, root / name)
    config = load_config({"limits": {"min_duration_days": 1}})
    config["simulation"].update({"households": 1, "min_people": 2, "max_people": 2, "duration_days": 1, "shots_per_user_day_mean": 3.0, "batch_size": 2})
    config["simulation"]["fault_probabilities"] = {name: 0.0 for name in config["simulation"]["fault_probabilities"]}
    config["simulation"]["transmission"].update({"duplicate_probability": 0.2, "retry_probability": 0.1, "missing_probability": 0.0, "malformed_probability": 0.0})
    GenerationService(str(root), config).generate("UI persisted run", config)
    return root


def test_layer_views_render_with_persisted_run(persisted_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("BEANZ_DATA_ROOT", str(persisted_root))
    monkeypatch.delenv("BEANZ_CONFIG", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    app.radio[0].set_value("Silver")
    app.run()
    assert not app.exception
    next(radio for radio in app.radio if radio.label == "Silver workflow").set_value("Rules & build")
    app.run()
    assert not app.exception
    next(radio for radio in app.radio if radio.label == "Top-level view").set_value("Gold")
    app.run()
    assert not app.exception
    next(radio for radio in app.radio if radio.label == "Gold workflow").set_value("Dashboard")
    app.run()
    assert not app.exception
    next(radio for radio in app.radio if radio.label == "Top-level view").set_value("Export")
    app.run()
    assert not app.exception
    next(radio for radio in app.radio if radio.label == "Export mode").set_value("dataset_table")
    app.run()
    assert not app.exception
