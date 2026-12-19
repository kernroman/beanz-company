from __future__ import annotations

import copy
import csv
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from beanz import SCHEMA_VERSION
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
        self.coffee_file = self.coffee_dir / "coffees.csv"
        self.profile_file = self.profile_dir / "profiles.json"
        self.config = config
        self.coffee_dir.mkdir(parents=True, exist_ok=True)
        self.profile_dir.mkdir(parents=True, exist_ok=True)

    def _coffee_rows(self) -> list[dict[str, Any]]:
        if not self.coffee_file.exists():
            return []
        with self.coffee_file.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != COFFEE_COLUMNS:
                raise CatalogError(f"coffees.csv columns must be exactly {', '.join(COFFEE_COLUMNS)}")
            return list(reader)

    def _profile_document(self) -> dict[str, Any]:
        if not self.profile_file.exists():
            return {"schema_version": SCHEMA_VERSION, "profiles": [], "version_history": []}
        document = read_json(self.profile_file)
        if not isinstance(document, dict) or document.get("schema_version") != SCHEMA_VERSION:
            raise CatalogError(f"profiles.json: root must be an object with schema_version {SCHEMA_VERSION}")
        if not isinstance(document.get("profiles"), list):
            raise CatalogError("profiles.json: profiles must be an array")
        if not isinstance(document.get("version_history", []), list):
            raise CatalogError("profiles.json: version_history must be an array when present")
        document.setdefault("version_history", [])
        return document

    def list_coffees(self) -> CatalogBatch:
        try:
            rows = self._coffee_rows()
        except (CatalogError, ValueError, csv.Error) as exc:
            return CatalogBatch([], [f"coffees.csv: {exc}"])
        records: list[dict[str, Any]] = []
        errors: list[str] = []
        seen: set[str] = set()
        for index, record in enumerate(rows, start=2):
            identifier = record.get("coffee_id", "")
            row_errors = self.validate_coffee(record, photo_must_exist=True)
            if identifier in seen:
                row_errors.append(f"coffee_id: duplicate {identifier} in shared CSV")
            seen.add(identifier)
            if row_errors:
                errors.extend(f"coffees.csv row {index}: {error}" for error in row_errors)
            else:
                records.append(record)
        return CatalogBatch(records, errors)

    def list_profiles(self) -> CatalogBatch:
        try:
            document = self._profile_document()
        except (CatalogError, ValueError) as exc:
            return CatalogBatch([], [f"profiles.json: {exc}"])
        records: list[dict[str, Any]] = []
        errors: list[str] = []
        seen: set[str] = set()
        for index, profile in enumerate(document["profiles"]):
            if not isinstance(profile, dict):
                errors.append(f"profiles[{index}]: expected an object")
                continue
            identifier = profile.get("profile_id", "")
            profile_errors = validate_profile(profile, self.config)
            if identifier in seen:
                profile_errors.append(f"profile_id: duplicate {identifier} in shared JSON")
            seen.add(identifier)
            if profile_errors:
                errors.extend(f"profiles[{index}]: {error}" for error in profile_errors)
            else:
                records.append(profile)
        for index, profile in enumerate(document["version_history"]):
            if not isinstance(profile, dict):
                errors.append(f"version_history[{index}]: expected an object")
                continue
            for error in validate_profile(profile, self.config):
                errors.append(f"version_history[{index}]: {error}")
        return CatalogBatch(records, errors)

    def get_coffee(self, coffee_id: str) -> dict[str, Any]:
        self._validate_id(coffee_id, "coffee_id")
        matches = [row for row in self._coffee_rows() if row.get("coffee_id") == coffee_id]
        if len(matches) != 1:
            raise CatalogError(f"coffee_id: expected one shared CSV record for {coffee_id}, found {len(matches)}")
        errors = self.validate_coffee(matches[0], photo_must_exist=True)
        if errors:
            raise CatalogError("; ".join(errors))
        return matches[0]

    def validate_coffee(self, record: dict[str, Any], expected_id: str | None = None, photo_must_exist: bool = True) -> list[str]:
        errors: list[str] = []
        identifier = record.get("coffee_id", "")
        try:
            self._validate_id(identifier, "coffee_id")
        except CatalogError as exc:
            errors.append(str(exc))
        if expected_id and identifier != expected_id:
            errors.append(f"coffee_id: expected {expected_id}")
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
            except (ValueError, TypeError):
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
            except (ValueError, TypeError):
                errors.append(f"{field}: must be a decimal number")
        for field in ("created_at_utc", "updated_at_utc"):
            try:
                parse_utc(record.get(field, ""))
            except (ValueError, AttributeError, TypeError):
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
        rows = self._coffee_rows()
        matches = [index for index, row in enumerate(rows) if row.get("coffee_id") == identifier]
        if len(matches) > 1:
            raise CatalogError(f"coffee_id: duplicate {identifier} in shared CSV")
        if matches and not overwrite:
            raise CatalogError(f"coffee_id: {identifier} already exists")
        existing = copy.deepcopy(rows[matches[0]]) if matches else None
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
        errors = self.validate_coffee(saved, photo_must_exist=new_photo_path is None)
        if errors:
            raise CatalogError("; ".join(errors))
        if matches:
            rows[matches[0]] = saved
        else:
            rows.append(saved)
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=COFFEE_COLUMNS, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
        if new_photo_path is not None:
            atomic_write_bytes(new_photo_path, photo_bytes or b"")
        atomic_write_text(self.coffee_file, output.getvalue())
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

    def get_profile(self, profile_id: str, version: int | None = None) -> dict[str, Any]:
        self._validate_id(profile_id, "profile_id")
        document = self._profile_document()
        candidates = list(document["profiles"]) + list(document["version_history"])
        matches = [
            profile for profile in candidates
            if isinstance(profile, dict)
            and profile.get("profile_id") == profile_id
            and (version is None or profile.get("version") == version)
        ]
        if version is None:
            current = [profile for profile in document["profiles"] if isinstance(profile, dict) and profile.get("profile_id") == profile_id]
            matches = current
        if len(matches) != 1:
            raise CatalogError(f"Profile {profile_id} version {version or 'current'} expected once, found {len(matches)}")
        profile = matches[0]
        errors = validate_profile(profile, self.config)
        if errors:
            raise CatalogError("; ".join(errors))
        return profile

    def save_profile(self, profile: dict[str, Any], overwrite: bool = False) -> dict[str, Any]:
        identifier = profile.get("profile_id", "")
        self._validate_id(identifier, "profile_id")
        document = self._profile_document()
        profiles = list(document["profiles"])
        history = list(document["version_history"])
        matches = [index for index, row in enumerate(profiles) if isinstance(row, dict) and row.get("profile_id") == identifier]
        if len(matches) > 1:
            raise CatalogError(f"profile_id: duplicate {identifier} in shared JSON")
        if matches and not overwrite:
            raise CatalogError(f"profile_id: {identifier} already exists")
        saved = copy.deepcopy(profile)
        if matches:
            current = copy.deepcopy(profiles[matches[0]])
            saved["version"] = current["version"] + 1
            saved["created_at_utc"] = current["created_at_utc"]
            saved["updated_at_utc"] = utc_now()
        errors = validate_profile(saved, self.config)
        if errors:
            raise CatalogError("; ".join(errors))
        if matches:
            current = copy.deepcopy(profiles[matches[0]])
            historical = [row for row in history if isinstance(row, dict) and row.get("profile_id") == identifier and row.get("version") == current["version"]]
            if historical and historical[0] != current:
                raise CatalogError("Profile version history is immutable and cannot be overwritten")
            if not historical:
                history.append(current)
            profiles[matches[0]] = saved
        else:
            profiles.append(saved)
        document["profiles"] = profiles
        document["version_history"] = history
        atomic_write_json(self.profile_file, document)
        return saved

    def _validate_id(self, identifier: object, field: str) -> None:
        if not isinstance(identifier, str) or not SAFE_ID.fullmatch(identifier):
            raise CatalogError(f"{field}: use 3-64 lowercase letters, digits, underscores, or hyphens")
