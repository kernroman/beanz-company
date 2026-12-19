from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from beanz.config import PROJECT_ROOT, load_config
from beanz.ui.data_flow import render_data_flow
from beanz.ui.export import render_export
from beanz.ui.gold import render_gold
from beanz.ui.database import render_database
from beanz.ui.generator import render_generator
from beanz.ui.lab import render_lab
from beanz.ui.silver import render_silver

VIEWS = ["Coffee & Profile Database", "Data Generator", "Silver", "Gold", "Lab", "Export", "Data Flow"]

st.set_page_config(page_title="Beanz Espresso Analytics", page_icon="☕", layout="wide")
data_root = os.environ.get("BEANZ_DATA_ROOT", str(PROJECT_ROOT / "data"))
config_path = os.environ.get("BEANZ_CONFIG")
config = load_config(config_path)
st.sidebar.title("Beanz")
st.sidebar.caption("Synthetic Beanz BaristaMasta Bro data · local and offline")
view = st.sidebar.radio("Top-level view", VIEWS, key="top_level_view")
st.sidebar.divider()
st.sidebar.caption("Physics demonstration only — not for real equipment control")
try:
    if view == "Coffee & Profile Database":
        render_database(Path(data_root), config)
    elif view == "Data Generator":
        render_generator(Path(data_root), config)
    elif view == "Silver":
        render_silver(Path(data_root), config)
    elif view == "Gold":
        render_gold(Path(data_root), config)
    elif view == "Lab":
        render_lab(Path(data_root), config)
    elif view == "Export":
        render_export(Path(data_root), config)
    else:
        render_data_flow(Path(data_root), config)
except Exception as exc:
    st.error(f"The current action could not be completed: {exc}")
    st.info("Check the field values and catalog/rule/run status, then try again. No source-code changes are required.")
