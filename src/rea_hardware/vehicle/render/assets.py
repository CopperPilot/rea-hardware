"""Render assets (HDR environments, PBR textures) and the PBR material library.

Assets live outside the repo under ``$REA_ASSETS`` (default /media/NG/rea-hardware/assets, see LICENSES.md there:
all CC0 from Poly Haven).  Every loader has a procedural fallback so renders stay reproducible without them.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

import numpy as np

ASSETS = Path(os.environ.get("REA_ASSETS", "/media/NG/rea-hardware/assets"))

# ------------------------------------------------------------------------------------------- materials
# PBR metal / roughness values for engineering materials (base colour in sRGB hex).  Parts from the catalogue
# carry a material tag; unknown tags fall back to "default".
MATERIALS = {
    "default": dict(color="#9aa0a6", metallic=0.0, roughness=0.6),
    "steel_powder_coat": dict(color="#9b2d20", metallic=0.15, roughness=0.38),  # frame (oxide red)
    "steel_e_coat": dict(color="#2b2d30", metallic=0.2, roughness=0.45),
    "steel_zinc": dict(color="#b9bcc0", metallic=0.9, roughness=0.35),
    "steel_bright": dict(color="#c8ccd1", metallic=1.0, roughness=0.22),
    "chrome": dict(color="#e7e9ec", metallic=1.0, roughness=0.06),  # fork stanchions
    "stainless": dict(color="#c4c7ca", metallic=1.0, roughness=0.28),  # brake disc
    "cast_iron": dict(color="#6c6e70", metallic=0.9, roughness=0.55),
    "aluminium_cast": dict(color="#b8bcc2", metallic=0.95, roughness=0.42),  # rims, swingarm case, sliders
    "aluminium_machined": dict(color="#d3d6da", metallic=1.0, roughness=0.18),
    "aluminium_black": dict(color="#1d1f22", metallic=0.6, roughness=0.42),  # anodised / painted
    "rubber": dict(color="#151515", metallic=0.0, roughness=0.88),  # tyres
    "rubber_grip": dict(color="#202020", metallic=0.0, roughness=0.75),
    "plastic_black": dict(color="#1a1b1d", metallic=0.0, roughness=0.55),
    "plastic_grey": dict(color="#5c6168", metallic=0.0, roughness=0.5),
    "abs_gloss": dict(color="#e8ecef", metallic=0.0, roughness=0.18),  # body panels (white)
    "glass": dict(color="#cfe3f2", metallic=0.0, roughness=0.05),
    "lens_clear": dict(color="#f4f6f0", metallic=0.0, roughness=0.05),
    "lens_red": dict(color="#b3121b", metallic=0.0, roughness=0.12),
    "lens_amber": dict(color="#e08a12", metallic=0.0, roughness=0.12),
    "seat_vinyl": dict(color="#1c1c1e", metallic=0.0, roughness=0.62),
    "battery_pack": dict(color="#2c5d8a", metallic=0.3, roughness=0.45),
    "motor": dict(color="#30343a", metallic=0.7, roughness=0.42),
    "copper": dict(color="#b87333", metallic=1.0, roughness=0.3),
    "spring_steel": dict(color="#c3241e", metallic=0.5, roughness=0.35),  # shock spring (red)
    # dummy
    "dummy_skin": dict(color="#e8761c", metallic=0.0, roughness=0.55),  # crash-test-dummy orange
    "dummy_joint": dict(color="#2b2e33", metallic=0.6, roughness=0.35),
    "dummy_dark": dict(color="#33363b", metallic=0.2, roughness=0.5),
    "target_yellow": dict(color="#f2c300", metallic=0.0, roughness=0.4),
    "target_black": dict(color="#111111", metallic=0.0, roughness=0.4),
    "pillion_skin": dict(color="#d9a12b", metallic=0.0, roughness=0.55),  # pillion: amber so the two read apart
    # road
    "paint_white": dict(color="#eeeeea", metallic=0.0, roughness=0.55),
    "paint_yellow": dict(color="#f1c40f", metallic=0.0, roughness=0.5),
    "paint_black": dict(color="#151515", metallic=0.0, roughness=0.6),
    "cone_orange": dict(color="#ff5a00", metallic=0.0, roughness=0.45),
    "kerb_concrete": dict(color="#a7a49d", metallic=0.0, roughness=0.85),
}


def material(tag: str) -> dict:
    return dict(MATERIALS.get(tag, MATERIALS["default"]))


# ------------------------------------------------------------------------------------------- environment
@functools.lru_cache(maxsize=4)
def _hdr_array(name: str):
    import pyvista as pv

    p = ASSETS / "hdri" / name
    if not p.exists():
        return None
    tex = pv.read_texture(str(p))
    img = tex.to_image()
    key = img.point_data.keys()[0]
    return img, key, np.asarray(img.point_data[key], dtype=np.float32).copy()


def environment_texture(name: str, scale: float = 0.55, clip: float = 2.5, flip: bool = False):
    """HDR environment with the sun clipped out (the shadowing sun light replaces it: VTK's image-based lighting
    is not shadowed) and the radiance scaled.  Returns a pyvista Texture or None."""
    import pyvista as pv

    got = _hdr_array(name)
    if got is None:
        return None
    img, key, arr = got
    img = img.copy()
    out = np.minimum(arr, clip) * scale
    if flip:  # image rows run bottom-up; the sphere-projected skybox wants the zenith at the top
        nx, ny = img.dimensions[0], img.dimensions[1]
        o = out.reshape(ny, nx, -1)[::-1].copy()
        # the "puresky" zenith is a deep, nearly black blue: lift the top quarter towards the mid-sky colour so the
        # backdrop does not read as a dark vignette once tone-mapped
        ref = o[int(0.30 * ny)].mean(0)
        for r in range(int(0.25 * ny)):
            w = 1.0 - r / (0.25 * ny)
            o[r] = np.maximum(o[r], w * ref + (1 - w) * o[r])
        out = o.reshape(-1, out.shape[-1])
    img.point_data[key] = out
    tex = pv.Texture(img)
    tex.mipmap = True
    tex.interpolate = True
    return tex


@functools.lru_cache(maxsize=16)
def pbr_texture(set_name: str, kind: str = "diff"):
    """Poly Haven 2k texture (kind: diff / rough / nor_gl).  None if missing."""
    import pyvista as pv

    p = ASSETS / "textures" / f"{set_name}_{kind}_2k.jpg"
    if not p.exists():
        return None
    tex = pv.read_texture(str(p))
    tex.repeat = True
    tex.mipmap = True
    tex.interpolate = True
    if kind == "diff":
        tex.SetUseSRGBColorSpace(True)
    return tex


def texture_from_array(rgb: np.ndarray, srgb=True, repeat=False):
    """uint8 (h, w, 3|4) array -> pyvista Texture (procedural paint, markings)."""
    import pyvista as pv

    tex = pv.Texture(np.ascontiguousarray(rgb[::-1]))
    tex.repeat = repeat
    tex.mipmap = True
    tex.interpolate = True
    if srgb:
        tex.SetUseSRGBColorSpace(True)
    return tex
