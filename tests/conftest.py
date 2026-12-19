from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from beanz.config import load_config
from beanz.physics import ShotInputs

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config() -> dict:
    return load_config()


@pytest.fixture
def catalog_root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "data" / "coffee", tmp_path / "coffee")
    shutil.copytree(ROOT / "data" / "profiles", tmp_path / "profiles")
    return tmp_path


@pytest.fixture
def fixed_profile() -> dict:
    return json.loads((ROOT / "data" / "profiles" / "default_fixed_9_bar.json").read_text(encoding="utf-8"))


@pytest.fixture
def flow_profile() -> dict:
    return json.loads((ROOT / "data" / "profiles" / "default_flow_decline.json").read_text(encoding="utf-8"))


@pytest.fixture
def shot_inputs() -> ShotInputs:
    return ShotInputs(
        coffee_id="6f1412f4-7c52-4f3d-9f3f-52d9f3f60e01",
        coffee_name="Colombia La Esperanza",
        roast_degree="medium",
        roast_scale="named_v1",
        origin="Colombia",
        coffee_age_days=12,
        dose_g=17.0,
        grind_size_um=450.0,
        tamp_pressure_n=150.0,
        tamp_quality=0.85,
        puck_bed_porosity=0.38,
        basket_volume_ml=25.0,
        coffee_bulk_density_g_ml=0.75,
        soluble_mass_fraction=0.28,
        target_beverage_g=36.0,
        water_availability_ml=250.0,
    )
