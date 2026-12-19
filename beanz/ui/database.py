from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st

from beanz.catalog import Catalog
from beanz.profiles import create_default_profile, derive_profile
from beanz.util import new_id, utc_now
from beanz.visualization import profile_figure


def render_database(data_root: Path, config: dict[str, Any]) -> None:
    st.title("Coffee & Profile Database")
    st.caption("Authoritative filesystem-backed catalogs used by generation and analysis")
    catalog = Catalog(data_root, config)
    coffees = catalog.list_coffees()
    profiles = catalog.list_profiles()
    for error in coffees.errors + profiles.errors:
        st.error(error)
    coffee_tab, profile_tab = st.tabs(["Coffees", "Profiles"])
    with coffee_tab:
        _coffee_view(catalog, config, coffees.records)
    with profile_tab:
        _profile_view(catalog, config, profiles.records)


def _coffee_view(catalog: Catalog, config: dict[str, Any], records: list[dict[str, Any]]) -> None:
    st.subheader("Stored coffees")
    if records:
        st.dataframe([
            {
                "coffee_id": row["coffee_id"],
                "roaster": row["roaster_name"],
                "coffee": row["coffee_name"],
                "roast": row["roast_degree"],
                "scale": row["roast_scale"],
                "origin": row["origin"],
                "photo": row["photo_filename"],
                "updated_utc": row["updated_at_utc"],
            }
            for row in records
        ], use_container_width=True, hide_index=True)
    else:
        st.info("No valid coffees are stored. Create the first record below; generation will remain blocked until one exists.")
    create_expander = st.expander("Create a coffee")
    with create_expander:
        with st.form("create_coffee"):
            roaster = st.text_input("Roaster name")
            name = st.text_input("Coffee name")
            roast = st.selectbox("Roast degree", config["limits"]["roast_degrees"])
            origin = st.text_input("Origin country or region")
            density = st.number_input("Packed coffee bulk density (g/mL)", min_value=0.01, value=0.75, step=0.01)
            soluble = st.number_input("Soluble mass fraction", min_value=0.0, max_value=1.0, value=0.28, step=0.01)
            photo = st.file_uploader("Optional photo", type=["jpg", "jpeg", "png", "webp"])
            submitted = st.form_submit_button("Create coffee")
            if submitted:
                now = utc_now()
                record = {
                    "coffee_id": new_id(),
                    "roaster_name": roaster,
                    "coffee_name": name,
                    "roast_degree": roast,
                    "roast_scale": "named_v1",
                    "origin": origin,
                    "photo_filename": "",
                    "coffee_bulk_density_g_ml": str(density),
                    "soluble_mass_fraction": str(soluble),
                    "created_at_utc": now,
                    "updated_at_utc": now,
                }
                catalog.save_coffee(record, photo.getvalue() if photo else None, photo.name if photo else None)
                st.rerun()
    if records:
        st.subheader("Edit coffee metadata")
        selected_id = st.selectbox("Coffee to edit", [row["coffee_id"] for row in records], format_func=lambda identifier: next(f"{row['roaster_name']} — {row['coffee_name']}" for row in records if row["coffee_id"] == identifier))
        selected = next(row for row in records if row["coffee_id"] == selected_id)
        if selected["photo_filename"]:
            st.image(str(data_root_path(catalog) / selected["photo_filename"]), caption="Current coffee photo", width=240)
        with st.form(f"edit_coffee_{selected_id}"):
            roaster = st.text_input("Roaster name", value=selected["roaster_name"])
            name = st.text_input("Coffee name", value=selected["coffee_name"])
            roast = st.selectbox("Roast degree", config["limits"]["roast_degrees"], index=config["limits"]["roast_degrees"].index(selected["roast_degree"]) if selected["roast_degree"] in config["limits"]["roast_degrees"] else 0)
            origin = st.text_input("Origin", value=selected["origin"])
            density = st.number_input("Bulk density (g/mL)", min_value=0.01, value=float(selected["coffee_bulk_density_g_ml"] or 0.75), step=0.01, key=f"density_{selected_id}")
            soluble = st.number_input("Soluble fraction", min_value=0.0, max_value=1.0, value=float(selected["soluble_mass_fraction"] or 0.28), step=0.01, key=f"soluble_{selected_id}")
            photo = st.file_uploader("Replacement photo", type=["jpg", "jpeg", "png", "webp"], key=f"photo_{selected_id}")
            remove_photo = st.checkbox("Remove current photo")
            submitted = st.form_submit_button("Save coffee changes")
            if submitted:
                updated = dict(selected)
                updated.update({
                    "roaster_name": roaster,
                    "coffee_name": name,
                    "roast_degree": roast,
                    "roast_scale": "named_v1",
                    "origin": origin,
                    "coffee_bulk_density_g_ml": str(density),
                    "soluble_mass_fraction": str(soluble),
                })
                catalog.save_coffee(updated, photo.getvalue() if photo else None, photo.name if photo else None, overwrite=True, remove_photo=remove_photo)
                st.rerun()


def data_root_path(catalog: Catalog) -> Path:
    return catalog.coffee_dir


def _profile_view(catalog: Catalog, config: dict[str, Any], records: list[dict[str, Any]]) -> None:
    st.subheader("Stored profiles")
    if records:
        st.dataframe([
            {
                "profile_id": row["profile_id"],
                "version": row["version"],
                "name": row["name"],
                "origin": row["origin"],
                "phases": len(row["phases"]),
                "machine": "Beanz BaristaMasta Bro",
                "updated_utc": row["updated_at_utc"],
            }
            for row in records
        ], use_container_width=True, hide_index=True)
    else:
        st.info("No valid profiles are stored. Create an automatic profile or derive one after importing a valid record.")
    if st.button("Create automatic balanced profile"):
        catalog.save_profile(create_default_profile(config))
        st.rerun()
    if records:
        with st.expander("Derive a profile without changing the source"):
            with st.form("derive_profile"):
                source_id = st.selectbox("Source profile", [row["profile_id"] for row in records])
                name = st.text_input("Derived profile name")
                submitted = st.form_submit_button("Derive profile")
                if submitted:
                    source = catalog.get_profile(source_id)
                    catalog.save_profile(derive_profile(source, config, name or None))
                    st.rerun()
        st.subheader("Profile preview")
        preview_id = st.selectbox("Profile to visualize", [row["profile_id"] for row in records], format_func=lambda identifier: next(f"{row['name']} v{row['version']}" for row in records if row["profile_id"] == identifier))
        preview = catalog.get_profile(preview_id)
        st.plotly_chart(profile_figure(preview, config), use_container_width=True)
        st.subheader("Edit profile and create a new version")
        edit_id = st.selectbox("Profile to edit", [row["profile_id"] for row in records], key="profile_edit_id")
        current = catalog.get_profile(edit_id)
        with st.form(f"edit_profile_{edit_id}_v{current['version']}"):
            document = st.text_area("Profile JSON", value=json.dumps(current, indent=2, ensure_ascii=False), height=500)
            submitted = st.form_submit_button("Validate and save new version")
            if submitted:
                updated = json.loads(document)
                if updated.get("profile_id") != edit_id:
                    raise ValueError(f"profile_id: must remain {edit_id}")
                catalog.save_profile(updated, overwrite=True)
                st.rerun()
