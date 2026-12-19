from __future__ import annotations

import os
from pathlib import Path

from streamlit.testing.v1 import AppTest

from conftest import ROOT


def test_exact_three_top_level_views(catalog_root: Path, monkeypatch) -> None:
    monkeypatch.setenv("BEANZ_DATA_ROOT", str(catalog_root))
    monkeypatch.delenv("BEANZ_CONFIG", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    app.run()
    assert not app.exception
    assert app.title[0].value == "Coffee & Profile Database"
    navigation = app.radio[0]
    assert navigation.label == "Top-level view"
    assert navigation.options == ["Coffee & Profile Database", "Data Generator", "Analysis"]
    navigation.set_value("Data Generator")
    app.run()
    assert not app.exception
    assert app.title[0].value == "Data Generator"
    app.radio[0].set_value("Analysis")
    app.run()
    assert not app.exception
    assert app.title[0].value == "Analysis"
    assert app.radio[0].options == ["Coffee & Profile Database", "Data Generator", "Analysis"]
