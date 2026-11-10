"""Labelled contact sheet of every bought-part model, and single-part close-ups (pyvista, off-screen)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from . import catalogue as C
from .build import build
from .model import PartModel

# camera direction per kind (from the part's centre; vehicle axes x fwd, y left, z up): three-quarter views
VIEWS = {
    "tyre": (0.55, 0.75, 0.35), "wheel": (0.45, 0.8, 0.3), "disc": (0.35, 0.9, 0.25), "caliper": (0.25, 0.9, 0.3),
    "drum_shoes": (0.4, 0.85, 0.3), "fork": (1.0, 0.75, 0.35), "head_bearing": (0.5, 0.4, 0.75),
    "shock": (0.9, 0.55, 0.25), "handlebar": (-0.9, 0.25, 0.6), "switch_housing": (-0.8, 0.5, 0.4),
    "master_cylinder": (-0.6, -0.6, 0.6), "cbs_lever": (-0.6, 0.6, 0.6), "mirror": (-0.8, 0.5, 0.3),
    "seat": (0.5, 0.8, 0.55), "side_stand": (0.6, 0.9, 0.3), "centre_stand": (0.8, 0.8, 0.4),
}
HIDDEN = {"fork_oil", "switch_internals"}  # internal lumped-mass bodies are not drawn
FRAME_SKIP = {"harness_tail"}  # bodies left out of the camera framing


def _short(s: str, n: int = 46) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _display_colour(base: list[float]) -> list[float]:
    """Lift near-black materials so black paint / rubber read as shapes, not silhouettes."""
    return [0.16 + 0.84 * c for c in base] if max(base) < 0.1 else list(base)


def add_part(pl, m: PartModel, tol: float = 0.15) -> None:
    import pyvista as pv

    mats = C.materials()
    for b, v, f in m.meshes(tol=tol):
        if b.material in HIDDEN or len(f) == 0:
            continue
        mat = mats[b.material]
        faces = np.hstack([np.full((len(f), 1), 3), f]).ravel()
        mesh = pv.PolyData(v, faces).clean().compute_normals(split_vertices=True, feature_angle=35)
        met = mat["metallic"]
        pl.add_mesh(mesh, color=_display_colour(mat["base_color"]), smooth_shading=True,
                    specular=0.15 + 0.6 * met, specular_power=10 + 60 * (1 - mat["roughness"]), ambient=0.18,
                    diffuse=0.85)


def frame_camera(pl, m: PartModel, direction, zoom: float = 1.9, focus=None, span=None) -> None:
    from . import occ

    lo, hi = occ.bbox(occ.compound([b.shape for b in m.bodies if b.name not in FRAME_SKIP]))
    c = (lo + hi) / 2 if focus is None else np.asarray(focus, float)
    span = float(np.linalg.norm(hi - lo)) if span is None else span
    dvec = np.asarray(direction, float)
    dvec /= np.linalg.norm(dvec)
    pl.camera.focal_point = c
    pl.camera.position = c + dvec * span * zoom
    pl.camera.up = (0, 0, 1)
    pl.camera.view_angle = 30


def contact_sheet(out: Path, only: list[str] | None = None, cols: int = 5, tile: int = 620) -> Path:
    import pyvista as pv

    pv.OFF_SCREEN = True
    keys = only or list(C.catalogue())
    rows = math.ceil(len(keys) / cols)
    pl = pv.Plotter(shape=(rows, cols), off_screen=True, window_size=(cols * tile, rows * tile), border=False)
    mps = C.mass_properties()
    for i, k in enumerate(keys):
        pl.subplot(i // cols, i % cols)
        pl.set_background("#eceef1", top="#ffffff")
        e = C.part(k)
        m = build(k)
        add_part(pl, m)
        frame_camera(pl, m, VIEWS.get(e["kind"], (1, 1, 0.5)))
        lo, hi = m.bbox()
        mp = mps.get(k, {}).get("mass_kg")
        cad = m.mass_properties()["mass_kg"] if mp is None else mp
        cm = e["mass"]
        err = cad / cm["kg"] - 1
        size = hi - lo
        txt = (f"{k}\n{_short(e['name'])}\n{_short(e['fits'], 48)}\n"
               f"bbox {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm\n"
               f"CAD {cad:.3f} kg | cat {cm['kg']:.3f} ±{cm['tol']:.0%} ({cm['basis']}) "
               f"{err:+.0%} {'OK' if abs(err) <= cm['tol'] else 'OUT'}\n"
               f"confidence: {e['confidence']}")
        pl.add_text(txt, position="upper_left", font_size=8, color="#1b1f24")
        pl.add_axes(line_width=2)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    png = out / "contact_sheet.png"
    pl.screenshot(str(png))
    pl.close()
    return png


def closeup(key: str, out: Path, direction=None, zoom: float = 1.5, focus=None, span=None,
            size: int = 1200, model: PartModel | None = None) -> Path:
    """Single-part close-up; pass `model` to render an already-built (e.g. assembled) PartModel under `key`."""
    import pyvista as pv

    pv.OFF_SCREEN = True
    m = model or build(key)
    pl = pv.Plotter(off_screen=True, window_size=(size, size))
    pl.set_background("#eceef1", top="#ffffff")
    add_part(pl, m, tol=0.08)
    frame_camera(pl, m, direction or VIEWS.get(C.part(key)["kind"], (1, 1, 0.5)) if model is None
                 else direction or (1, 1, 0.5), zoom, focus, span)
    pl.add_text(key, position="upper_left", font_size=10, color="#1b1f24")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    png = out / f"closeup_{key}.png"
    pl.screenshot(str(png))
    pl.close()
    return png
