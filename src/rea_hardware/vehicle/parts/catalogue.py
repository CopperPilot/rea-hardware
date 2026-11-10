"""Bought-parts catalogue: load `data/parts/*.yaml` (no CAD kernel needed).

`catalogue.yaml` holds one entry per bought part: sources, OEM part number, confidence, key dimensions (the
model parameters), catalogue mass with its tolerance, material, and interfaces (hardpoints, axes, bolt patterns)
in the part's own frame. `mass_properties.yaml` is generated from the CAD by `python -m
rea_hardware.vehicle.parts build` so dynamics / structure / render code can read masses, centres of mass and
inertias without OpenCASCADE installed.

Frames: millimetres, x forward, y left, z up (ISO 8855) when the part sits on the scooter in its nominal pose,
unless the entry's `frame:` text says otherwise. Every entry states where its origin is.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import yaml

DATA = Path(__file__).resolve().parents[1] / "data" / "parts"
CONFIDENCE = ("vendor_cad", "drawing", "catalogue", "photo_estimated")


@cache
def _load(name: str) -> dict[str, Any]:
    return yaml.safe_load((DATA / name).read_text())


def catalogue() -> dict[str, dict[str, Any]]:
    """part key -> catalogue entry."""
    return _load("catalogue.yaml")["parts"]


def part(key: str) -> dict[str, Any]:
    return catalogue()[key]


def materials() -> dict[str, dict[str, Any]]:
    return _load("materials.yaml")["materials"]


def mass_properties() -> dict[str, dict[str, Any]]:
    """part key -> {mass_kg, com_mm, inertia_kgm2 (about the CoM, part axes), bodies{...}} from the CAD."""
    p = DATA / "mass_properties.yaml"
    return yaml.safe_load(p.read_text())["parts"] if p.exists() else {}


def interface(key: str, name: str) -> dict[str, Any]:
    return part(key)["interfaces"][name]


def point(key: str, name: str) -> np.ndarray:
    """Interface origin in the part frame, mm."""
    return np.asarray(interface(key, name)["at"], float)
