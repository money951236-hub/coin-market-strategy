"""Resolve writable application data paths for source and frozen builds."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        destination = base / "ChainPulse" / "data"
    else:
        destination = Path(__file__).resolve().parent.parent / "data"
    destination.mkdir(parents=True, exist_ok=True)
    return destination
