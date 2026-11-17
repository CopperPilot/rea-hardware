"""Reference manifest (references.yaml): load, validate, and write calibrated cameras back in place."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .camera import Camera

MANIFEST = Path(__file__).resolve().parent / "references.yaml"
VIEWS = ("side-left", "side-right", "front-3/4-left", "front-3/4-right", "rear-3/4-left", "rear-3/4-right",
         "top-down", "rear-section", "head-on")
METHODS = ("wheel-outline", "box-fit", "hand")
PANELS = ("hidden", "glass", "opaque")


@dataclass
class Reference:
    id: str
    image: Path
    view: str
    caption: str
    camera: Camera
    calibration: dict
    features: list
    phase: int = 1
    panels: str = "hidden"
    show: list | None = None
    hide: list | None = None  # roles not drawn (e.g. the seat, for the open-boot view)
    note: str = ""
    fit: dict = field(default_factory=dict)

    @property
    def size(self) -> tuple[int, int]:
        from PIL import Image

        with Image.open(self.image) as im:
            return im.size


def load(path: Path | None = None, root: Path | None = None) -> list[Reference]:
    d = yaml.safe_load(Path(path or MANIFEST).read_text())
    # the photos live outside the repo; the manifest's own `root` is where they are on the build server
    base = Path(root or os.environ.get("REA_VEHICLE_REFERENCES") or d["root"]).expanduser()
    out = []
    for e in d["references"]:
        out.append(Reference(
            id=e["id"], image=base / e["image"], view=e["view"], caption=e.get("caption", ""),
            camera=Camera.from_dict(e["camera"]), calibration=e.get("calibration") or {"method": "hand"},
            features=e.get("features") or [], phase=int(e.get("phase", 1)), panels=e.get("panels", "hidden"),
            show=e.get("show"), hide=e.get("hide"), note=e.get("note", ""), fit=e.get("fit") or {}))
    return out


def validate(refs: list[Reference], check_images: bool = True) -> list[str]:
    """Problems with the manifest (empty list = valid)."""
    errs = []
    ids = [r.id for r in refs]
    for i in {x for x in ids if ids.count(x) > 1}:
        errs.append(f"duplicate id {i}")
    for r in refs:
        p = f"{r.id}:"
        if r.view not in VIEWS:
            errs.append(f"{p} view {r.view!r} not in {VIEWS}")
        if r.panels not in PANELS:
            errs.append(f"{p} panels {r.panels!r}")
        m = r.calibration.get("method")
        if m not in METHODS:
            errs.append(f"{p} calibration method {m!r}")
        if m == "box-fit":
            names = {f.get("name") for f in r.features}
            ff = r.calibration.get("fit_features") or []
            if len(ff) < 1 or not set(ff) <= names:
                errs.append(f"{p} box-fit needs fit_features that are labelled features")
        if m == "wheel-outline":
            wp = r.calibration.get("wheel_points") or {}
            for w in ("front", "rear"):
                if len(wp.get(w, [])) < 3:
                    errs.append(f"{p} wheel-outline needs >= 3 points on the {w} tyre")
        c = r.camera
        if c.fov <= 1 or c.fov >= 150:
            errs.append(f"{p} fov {c.fov}")
        if sum((a - b) ** 2 for a, b in zip(c.position, c.focal_point, strict=True)) < 1e-6:
            errs.append(f"{p} camera position == focal point")
        if not r.features:
            errs.append(f"{p} no features")
        W = H = None
        if check_images:
            if not r.image.exists():
                errs.append(f"{p} image missing: {r.image}")
                continue
            W, H = r.size
        for f in r.features:
            b = f.get("box")
            if not f.get("name") or not b or len(b) != 4 or b[0] >= b[2] or b[1] >= b[3]:
                errs.append(f"{p} bad feature {f}")
            elif W and (b[0] < -2 or b[1] < -2 or b[2] > W + 2 or b[3] > H + 2):
                errs.append(f"{p} feature {f['name']} outside the {W}x{H} image")
        for w, pts in (r.calibration.get("wheel_points") or {}).items():
            for q in pts:
                if W and not (-50 <= q[0] <= W + 50 and -50 <= q[1] <= H + 50):
                    errs.append(f"{p} {w} wheel point {q} outside the image")
    return errs


def write_camera(ref_id: str, cam: Camera, fit: dict | None, path: Path | None = None) -> None:
    """Replace the ``camera:`` (and ``fit:``) line of one entry, keeping the rest of the file (and its comments)."""
    path = Path(path or MANIFEST)
    lines = path.read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if re.match(rf"\s*- id: {re.escape(ref_id)}\s*$", ln))
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"\s*- id: ", lines[i])), len(lines))
    d = cam.as_dict()
    cam_line = (f"    camera: {{position: {d['position']}, focal_point: {d['focal_point']}, up: {d['up']}, "
                f"fov: {d['fov']}}}")
    fit_line = None
    if fit:
        items = ", ".join(f"{k}: {v}" for k, v in fit.items())
        fit_line = f"    fit: {{{items}}}"
    block = lines[start:end]
    block = [ln for ln in block if not ln.startswith("    fit: ")]
    k = next(i for i, ln in enumerate(block) if ln.startswith("    camera: "))
    block[k] = cam_line
    if fit_line:
        block.insert(k + 1, fit_line)
    lines[start:end] = block
    path.write_text("\n".join(lines) + "\n")
