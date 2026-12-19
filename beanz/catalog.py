from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from beanz.profiles import SAFE_ID, validate_profile
from beanz.util import atomic_write_bytes, atomic_write_json, atomic_write_text, parse_utc, read_json, utc_now

COFFEE_COLUMNS = [
    "coffee_id",
    "roaster_name",
    "coffee_name",
    "roast_degree",
    "roast_scale",
    "origin",
    "photo_filename",
    "coffee_bulk_density_g_ml",
    "soluble_mass_fraction",
    "created_at_utc",
    "updated_at_utc",
]
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
IMAGE_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


@dataclass
class CatalogBatch:
    records: list[dict[str, Any]]
    errors: list[str]


class CatalogError(ValueError):
    pass


class Catalog:
    def __init__(self, data_root: str | Path, config: dict[str, Any]):
        self.data_root = Path(data_root)
        self.coffee_dir = self.data_root / "coffee"
        self.profile_dir = self.data_root / "profiles"
        self.config = config
        self.coffee_dir.mkdir(parents=True, exist_ok=True)
        self.profile_dir.mkdir(parents=True, exist_ok=True)

    def list_coffees(self) -> CatalogBatch:
        records: list[dict[str, Any]] = []
        errors: list[str] = []
        for path in sorted(self.coffee_dir.glob("*.csv")):
            try:
                records.append(self.read_coffee(path))
            except (CatalogError, ValueError, csv.Error, json.JSONDecodeError) as exc:
                errors.append(f"{path.name}: {exc}")
        return CatalogBatch(records, errors)

    def list_profiles(self) -> CatalogBatch:
        records: list[dict[str, Any]] = []
        errors: list[str] = []
        for path in sorted(self.profile_dir.glob("*.json")):
            try:
                records.append(self.read_profile(path))
            except (CatalogError, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"{path.name}: {exc}")
        return CatalogBatch(records, errors)

    def read_coffee(self, path: Path) -> dict[str, Any]:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != COFFEE_COLUMNS:
                raise CatalogError(f"coffee CSV columns must be exactly {', '.join(COFFEE_COLUMNS)}")
            rows = list(reader)
        if len(rows) != 1:
            raise CatalogError("coffee CSV must contain exactly one data row")
        record = rows[0]
        errors = self.validate_coffee(record, expected_id=path.stem, photo_must_exist=True)
        if errors:
            raise CatalogError("; ".join(errors))
        return record

    def get_coffee(self, coffee_id: str) -> dict[str, Any]:
        self._validate_id(coffee_id, "coffee_id")
        path = self.coffee_dir / f"{coffee_id}.csv"
        if not path.exists():
            raise CatalogError(f"Coffee {coffee_id} does not exist")
        return self.read_coffee(path)

    def validate_coffee(
        self,
        record: dict[str, Any],
        expected_id: str | None = None,
        photo_must_exist: bool = True,
    ) -> list[str]:
        errors: list[str] = []
        identifier = record.get("coffee_id", "")
        try:
            self._validate_id(identifier, "coffee_id")
        except CatalogError as exc:
            errors.append(str(exc))
        if expected_id and identifier != expected_id:
            errors.append(f"coffee_id: {identifier} must match filename stem {expected_id}")
        for field in ("roaster_name", "coffee_name", "roast_degree", "roast_scale", "origin"):
            if not str(record.get(field, "")).strip():
                errors.append(f"{field}: required")
        scale = record.get("roast_scale")
        degree = record.get("roast_degree", "")
        if scale == "named_v1" and degree not in self.config["limits"]["roast_degrees"]:
            errors.append("roast_degree: choose a granular named_v1 roast grade")
        elif scale and scale != "named_v1":
            try:
                numeric = float(degree)
                if not 0 <= numeric <= 100:
                    errors.append("roast_degree: numeric roast values must be between 0 and 100")
            except ValueError:
                errors.append("roast_degree: numeric scale requires a decimal value")
        photo = record.get("photo_filename", "")
        if photo:
            photo_path = Path(photo)
            if photo_path.name != photo or photo_path.suffix.lower() not in IMAGE_EXTENSIONS:
                errors.append("photo_filename: use only a safe sibling .jpg, .jpeg, .png, or .webp basename")
            elif photo_path.stem != identifier:
                errors.append("photo_filename: image filename stem must match coffee_id")
            elif photo_must_exist and not (self.coffee_dir / photo).is_file():
                errors.append("photo_filename: sibling image is missing")
        for field in ("coffee_bulk_density_g_ml", "soluble_mass_fraction"):
            value = record.get(field, "")
            if value in (None, ""):
                continue
            try:
                numeric = float(value)
                if field == "coffee_bulk_density_g_ml" and numeric <= 0:
                    errors.append(f"{field}: must be positive")
                if field == "soluble_mass_fraction" and not 0 <= numeric <= 1:
                    errors.append(f"{field}: must be between 0 and 1")
            except ValueError:
                errors.append(f"{field}: must be a decimal number")
        for field in ("created_at_utc", "updated_at_utc"):
            try:
                parse_utc(record.get(field, ""))
            except (ValueError, AttributeError):
                errors.append(f"{field}: use an ISO 8601 UTC timestamp")
        return errors

    def save_coffee(
        self,
        record: dict[str, Any],
        photo_bytes: bytes | None = None,
        photo_name: str | None = None,
        overwrite: bool = False,
        remove_photo: bool = False,
    ) -> dict[str, Any]:
        identifier = record.get("coffee_id", "")
        self._validate_id(identifier, "coffee_id")
        path = self.coffee_dir / f"{identifier}.csv"
        if path.exists() and not overwrite:
            raise CatalogError(f"coffee_id: {identifier} already exists")
        existing = self.read_coffee(path) if path.exists() else None
        saved = {column: str(record.get(column, "") or "") for column in COFFEE_COLUMNS}
        if existing and not saved.get("created_at_utc"):
            saved["created_at_utc"] = existing["created_at_utc"]
        now = utc_now()
        if not saved.get("created_at_utc"):
            saved["created_at_utc"] = now
        saved["updated_at_utc"] = now
        old_photo = existing.get("photo_filename", "") if existing else ""
        new_photo_path: Path | None = None
        if photo_bytes is not None:
            extension = self._validate_image(photo_bytes, photo_name or "")
            filename = f"{identifier}{extension}"
            saved["photo_filename"] = filename
            new_photo_path = self.coffee_dir / filename
        elif remove_photo:
            saved["photo_filename"] = ""
        elif not saved.get("photo_filename") and old_photo:
            saved["photo_filename"] = old_photo
        errors = self.validate_coffee(saved, expected_id=identifier, photo_must_exist=new_photo_path is None)
        if errors:
            raise CatalogError("; ".join(errors))
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=COFFEE_COLUMNS, lineterminator="\r\n")
        writer.writeheader()
        writer.writerow(saved)
        if new_photo_path is not None:
            atomic_write_bytes(new_photo_path, photo_bytes or b"")
        atomic_write_text(path, output.getvalue())
        final_photo = saved.get("photo_filename", "")
        if old_photo and old_photo != final_photo:
            (self.coffee_dir / old_photo).unlink(missing_ok=True)
        return saved

    def _validate_image(self, content: bytes, filename: str) -> str:
        if not content:
            raise CatalogError("photo: empty uploads are not supported")
        if len(content) > self.config["limits"]["max_photo_bytes"]:
            raise CatalogError(f"photo: exceeds {self.config['limits']['max_photo_bytes']} bytes")
        suffix = Path(filename).suffix.lower()
        if suffix not in IMAGE_EXTENSIONS:
            raise CatalogError("photo: filename extension must be .jpg, .jpeg, .png, or .webp")
        try:
            with Image.open(io.BytesIO(content)) as image:
                image.verify()
            with Image.open(io.BytesIO(content)) as image:
                extension = IMAGE_FORMATS.get(image.format or "")
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise CatalogError("photo: content is not a valid supported image") from exc
        if extension is None or extension != (".jpg" if suffix == ".jpeg" else suffix):
            raise CatalogError("photo: filename extension does not match decoded image content")
        return extension

    def read_profile(self, path: Path) -> dict[str, Any]:
        profile = read_json(path)
        if not isinstance(profile, dict):
            raise CatalogError("profile: expected a JSON object")
        errors = validate_profile(profile, self.config)
        if profile.get("profile_id") != path.stem:
            errors.append(f"profile_id: must match filename stem {path.stem}")
        if errors:
            raise CatalogError("; ".join(errors))
        return profile

    def get_profile(self, profile_id: str, version: int | None = None) -> dict[str, Any]:
        self._validate_id(profile_id, "profile_id")
        current_path = self.profile_dir / f"{profile_id}.json"
        if not current_path.exists():
            raise CatalogError(f"Profile {profile_id} does not exist")
        current = self.read_profile(current_path)
        if version is None or version == current["version"]:
            return current
        historical_path = self.profile_dir / "versions" / f"{profile_id}_v{version}.json"
        if not historical_path.exists():
            raise CatalogError(f"Profile {profile_id} version {version} does not exist")
        historical = read_json(historical_path)
        if not isinstance(historical, dict):
            raise CatalogError("Historical profile: expected a JSON object")
        errors = validate_profile(historical, self.config)
        if historical.get("profile_id") != profile_id or historical.get("version") != version:
            errors.append("Historical profile identity or version does not match its filename")
        if errors:
            raise CatalogError("; ".join(errors))
        return historical

    def save_profile(self, profile: dict[str, Any], overwrite: bool = False) -> dict[str, Any]:
        identifier = profile.get("profile_id", "")
        self._validate_id(identifier, "profile_id")
        path = self.profile_dir / f"{identifier}.json"
        exists = path.exists()
        if exists and not overwrite:
            raise CatalogError(f"profile_id: {identifier} already exists")
        saved = dict(profile)
        if exists:
            current = self.read_profile(path)
            saved["version"] = current["version"] + 1
            saved["created_at_utc"] = current["created_at_utc"]
            saved["updated_at_utc"] = utc_now()
            historical_path = self.profile_dir / "versions" / f"{identifier}_v{current['version']}.json"
            if historical_path.exists() and read_json(historical_path) != current:
                raise CatalogError("Profile version history is immutable and cannot be overwritten")
        errors = validate_profile(saved, self.config)
        if errors:
            raise CatalogError("; ".join(errors))
        if exists:
            current = self.read_profile(path)
            historical_path = self.profile_dir / "versions" / f"{identifier}_v{current['version']}.json"
            if not historical_path.exists():
                atomic_write_json(historical_path, current)
        atomic_write_json(path, saved)
        return saved

    def _validate_id(self, identifier: object, field: str) -> None:
        if not isinstance(identifier, str) or not SAFE_ID.fullmatch(identifier):
            raise CatalogError(f"{field}: use 3-64 lowercase letters, digits, underscores, or hyphens")
