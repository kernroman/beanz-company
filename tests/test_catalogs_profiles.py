from __future__ import annotations

import copy
import csv
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from beanz.catalog import COFFEE_COLUMNS, Catalog, CatalogError
from beanz.profiles import create_default_profile, derive_profile, validate_profile


def test_starter_catalogs_are_filesystem_records(catalog_root: Path, config: dict) -> None:
    catalog = Catalog(catalog_root, config)
    coffees = catalog.list_coffees()
    profiles = catalog.list_profiles()
    assert not coffees.errors
    assert not profiles.errors
    assert len(coffees.records) == 2
    assert {row["profile_id"] for row in profiles.records} == {"default_fixed_9_bar", "default_flow_decline"}
    assert all(row["machine_model_id"] == "beanz_baristamasta_bro" for row in profiles.records)


def test_empty_catalog_has_no_embedded_fallback(tmp_path: Path, config: dict) -> None:
    catalog = Catalog(tmp_path, config)
    assert catalog.list_coffees().records == []
    assert catalog.list_profiles().records == []


def test_shared_catalog_layout_is_authoritative(catalog_root: Path, config: dict) -> None:
    assert (catalog_root / "coffee" / "coffees.csv").is_file()
    assert (catalog_root / "profiles" / "profiles.json").is_file()
    assert not (catalog_root / "coffee" / "6f1412f4-7c52-4f3d-9f3f-52d9f3f60e01.csv").exists()
    assert not (catalog_root / "profiles" / "default_fixed_9_bar.json").exists()
    document = json.loads((catalog_root / "profiles" / "profiles.json").read_text(encoding="utf-8"))
    assert document["schema_version"] == 1
    assert len(document["profiles"]) == 2


def test_profile_validation_rejects_invalid_structure(config: dict, fixed_profile: dict) -> None:
    invalid = copy.deepcopy(fixed_profile)
    invalid["phases"][0]["pressure_start_bar"] = 13
    invalid["phases"][0]["sequence"] = 2
    invalid["shot_end_conditions"] = []
    errors = validate_profile(invalid, config)
    assert any("pressure_start_bar" in error for error in errors)
    assert any("sequence" in error for error in errors)
    assert any("shot_end_conditions" in error for error in errors)
    invalid["phases"] = []
    assert any("phases" in error for error in validate_profile(invalid, config))


def test_automatic_and_derived_profiles_are_valid_and_unique(config: dict, fixed_profile: dict) -> None:
    automatic = create_default_profile(config)
    derived = derive_profile(fixed_profile, config)
    assert validate_profile(automatic, config) == []
    assert validate_profile(derived, config) == []
    assert automatic["profile_id"] != derived["profile_id"]
    assert derived["derived_from"] == {"profile_id": fixed_profile["profile_id"], "version": 1}
    assert fixed_profile["origin"] == "starter"


def test_profile_edit_preserves_immutable_history(catalog_root: Path, config: dict, fixed_profile: dict) -> None:
    catalog = Catalog(catalog_root, config)
    created = copy.deepcopy(fixed_profile)
    created.update({"profile_id": "user_profile", "name": "User profile", "origin": "user"})
    catalog.save_profile(created)
    edited = copy.deepcopy(created)
    edited["name"] = "Edited profile"
    current = catalog.save_profile(edited, overwrite=True)
    assert current["version"] == 2
    assert catalog.get_profile("user_profile", 1)["name"] == "User profile"
    assert catalog.get_profile("user_profile", 2)["name"] == "Edited profile"
    invalid = copy.deepcopy(current)
    invalid["phases"] = []
    with pytest.raises(CatalogError):
        catalog.save_profile(invalid, overwrite=True)
    assert catalog.get_profile("user_profile")["version"] == 2
    document = json.loads((catalog_root / "profiles" / "profiles.json").read_text(encoding="utf-8"))
    assert [row["version"] for row in document["version_history"] if row["profile_id"] == "user_profile"] == [1]


def test_coffee_schema_duplicates_and_malformed_records(catalog_root: Path, config: dict) -> None:
    catalog = Catalog(catalog_root, config)
    record = catalog.list_coffees().records[0]
    with pytest.raises(CatalogError, match="already exists"):
        catalog.save_coffee(record)
    unsafe = dict(record)
    unsafe["coffee_id"] = "../unsafe"
    with pytest.raises(CatalogError):
        catalog.save_coffee(unsafe)
    path = catalog_root / "coffee" / "coffees.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    broken = {column: "" for column in COFFEE_COLUMNS}
    broken["coffee_id"] = "broken"
    rows.append(broken)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COFFEE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    batch = catalog.list_coffees()
    assert len(batch.records) == 2
    assert len(batch.errors) >= 1


def test_invalid_catalog_values_and_json_shapes_are_rejected(catalog_root: Path, config: dict) -> None:
    catalog = Catalog(catalog_root, config)
    record = dict(catalog.list_coffees().records[0])
    record.update({"coffee_id": "invalid_coffee", "soluble_mass_fraction": "2.0", "photo_filename": ""})
    path = catalog_root / "coffee" / "coffees.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    rows.append(record)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COFFEE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    profile_path = catalog_root / "profiles" / "profiles.json"
    document = json.loads(profile_path.read_text(encoding="utf-8"))
    document["profiles"].append([])
    profile_path.write_text(json.dumps(document), encoding="utf-8")
    coffees = catalog.list_coffees()
    profiles = catalog.list_profiles()
    assert len(coffees.records) == 2
    assert any("soluble_mass_fraction" in error for error in coffees.errors)
    assert len(profiles.records) == 2
    assert any("expected an object" in error for error in profiles.errors)


def test_coffee_photo_decoding_and_atomic_record(catalog_root: Path, config: dict) -> None:
    catalog = Catalog(catalog_root, config)
    now = "2026-01-01T00:00:00Z"
    record = {
        "coffee_id": "new_coffee",
        "roaster_name": "Roaster",
        "coffee_name": "Lot",
        "roast_degree": "medium-dark",
        "roast_scale": "named_v1",
        "origin": "Kenya",
        "photo_filename": "",
        "coffee_bulk_density_g_ml": "0.75",
        "soluble_mass_fraction": "0.28",
        "created_at_utc": now,
        "updated_at_utc": now,
    }
    content = io.BytesIO()
    Image.new("RGB", (8, 8), "brown").save(content, format="PNG")
    saved = catalog.save_coffee(record, content.getvalue(), "photo.png")
    assert saved["photo_filename"] == "new_coffee.png"
    assert (catalog_root / "coffee" / "new_coffee.png").is_file()
    assert catalog.get_coffee("new_coffee")["coffee_name"] == "Lot"
    with pytest.raises(CatalogError, match="valid supported image"):
        catalog.save_coffee({**record, "coffee_id": "bad_photo"}, b"not an image", "photo.png")
    with (catalog_root / "coffee" / "coffees.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == COFFEE_COLUMNS
        rows = list(reader)
        assert len(rows) == 3
        assert sum(row["coffee_id"] == "new_coffee" for row in rows) == 1
    assert not (catalog_root / "coffee" / "new_coffee.csv").exists()
