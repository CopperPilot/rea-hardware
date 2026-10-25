"""Mechanical manufacturing: per-part process profiles, wall-thickness DFM, and the mechanical fab package
(STL for printing, STEP for CNC/sheet metal, and a manifest with process, material, volume, mass, service)."""

from __future__ import annotations

import csv
import io
import shutil
from pathlib import Path

import numpy as np
import trimesh

# Minimums are conservative published guidance; each cites where it comes from.
PROCESSES: dict[str, dict] = {
    "fdm": {"min_wall_mm": 0.8, "max_mm": [250, 250, 250], "service": "JLC3DP FDM (PLA/PETG/ABS)",
            "default_material": "PETG", "source": "https://jlc3dp.com/help/article/3D-Printing-Design-Guidelines"},
    "sla": {"min_wall_mm": 0.6, "max_mm": [400, 400, 300], "service": "JLC3DP SLA resin",
            "default_material": "8228 resin", "source": "https://jlc3dp.com/help/article/3D-Printing-Design-Guidelines"},
    "mjf": {"min_wall_mm": 0.8, "max_mm": [370, 274, 370], "service": "JLC3DP MJF PA12",
            "default_material": "PA12", "source": "https://jlc3dp.com/help/article/3D-Printing-Design-Guidelines"},
    "cnc": {"min_wall_mm": 0.8, "max_mm": [600, 400, 200], "service": "JLCCNC 3-axis milling",
            "default_material": "6061-T6 aluminium", "source": "https://jlccnc.com/help/article/cnc-machining-design-guide"},
    "sheet_metal": {"min_wall_mm": 0.5, "max_mm": [1000, 500, 200], "service": "JLCCNC sheet metal",
                    "default_material": "5052 aluminium 1.0 mm", "source": "https://jlccnc.com/help/article/sheet-metal-design-guide"},
    "injection": {"min_wall_mm": 0.8, "max_mm": [500, 500, 300], "service": "injection moulding (quote)",
                  "default_material": "PC/ABS", "source": "general moulding guidance"},
    "purchased": {"min_wall_mm": 0.0, "max_mm": [10_000, 10_000, 10_000], "service": "buy",
                  "default_material": "-", "source": "-"},
}
DENSITY_G_CM3 = {"pla": 1.24, "petg": 1.27, "abs": 1.04, "pa12": 1.01, "resin": 1.18, "aluminium": 2.70,
                 "aluminum": 2.70, "steel": 7.85, "titanium": 4.43, "pc": 1.20, "tpu": 1.21, "silicone": 1.10}


def part_process(ep, default: str) -> str:
    return (getattr(ep, "process", None) or default or "fdm").lower()


def density(material: str) -> float:
    m = material.lower()
    for k, v in DENSITY_G_CM3.items():
        if k in m:
            return v
    return 1.2


def wall_thickness(mesh: trimesh.Trimesh, samples: int = 1500, seed: int = 7) -> np.ndarray:
    """Local wall thickness: from points on the surface, cast inward along -normal to the opposite wall."""
    if len(mesh.faces) == 0:
        return np.array([])
    pts, fidx = trimesh.sample.sample_surface(mesh, samples, seed=seed)
    normals = mesh.face_normals[fidx]
    origins = pts - normals * 1e-3
    locs, ray_idx, _ = mesh.ray.intersects_location(origins, -normals, multiple_hits=False)
    if len(locs) == 0:
        return np.array([])
    d = np.linalg.norm(locs - origins[ray_idx], axis=1)
    return d[d > 1e-3]


def to_step(stl: Path, step: Path) -> bool:
    """Faceted solid STEP from an STL (sewn, so CAM sees a closed body). Needs the `cad` extra (cadquery-ocp)."""
    try:
        from OCP.BRep import BRep_Builder
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
        from OCP.StlAPI import StlAPI_Reader
        from OCP.TopAbs import TopAbs_SHELL
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS, TopoDS_Shape
    except ImportError:
        return False
    shape = TopoDS_Shape()
    StlAPI_Reader().Read(shape, str(stl))
    sew = BRepBuilderAPI_Sewing(1e-4)
    sew.Add(shape)
    sew.Perform()
    sewn = sew.SewedShape()
    out = sewn
    exp = TopExp_Explorer(sewn, TopAbs_SHELL)
    if exp.More():
        try:
            maker = BRepBuilderAPI_MakeSolid()
            while exp.More():
                maker.Add(TopoDS.Shell_s(exp.Current()))
                exp.Next()
            out = maker.Solid()
        except Exception:  # noqa: BLE001 - fall back to the sewn shell
            out = sewn
    _ = BRep_Builder
    w = STEPControl_Writer()
    w.Transfer(out, STEPControl_AsIs)
    return w.Write(str(step)) == IFSelect_RetDone


def build_mech_package(workspace: Path, spec) -> dict:
    out = workspace / "fab" / "mech"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    rows, log = [], {"parts": [], "step": [], "step_unavailable": False}
    default = spec.enclosure.process
    for ep in spec.enclosure.parts:
        src = workspace / ep.file
        if not src.exists():
            continue
        proc = part_process(ep, default)
        prof = PROCESSES.get(proc, PROCESSES["fdm"])
        material = getattr(ep, "material", None) or prof["default_material"]
        qty = int(getattr(ep, "qty", 1) or 1)
        dst = out / f"{ep.id}.stl"
        shutil.copy(src, dst)
        files = [dst.name]
        if proc in ("cnc", "sheet_metal", "injection"):
            step = out / f"{ep.id}.step"
            if to_step(dst, step):
                files.append(step.name)
                log["step"].append(step.name)
            else:
                log["step_unavailable"] = True
        m = trimesh.load(src, force="mesh")
        vol_cm3 = abs(float(m.volume)) / 1000.0
        rows.append({"part": ep.id, "files": " ".join(files), "process": proc, "material": material,
                     "finish": getattr(ep, "finish", "") or "", "qty": qty,
                     "bbox_mm": "x".join(f"{v:.1f}" for v in m.extents), "volume_cm3": f"{vol_cm3:.2f}",
                     "mass_g": f"{vol_cm3 * density(material):.1f}", "service": prof["service"]})
        log["parts"].append(ep.id)
    for pp in spec.purchased:
        rows.append({"part": pp.id, "files": "", "process": "purchased", "material": pp.mpn or pp.description,
                     "finish": "", "qty": 1, "bbox_mm": "x".join(f"{v:.1f}" for v in pp.dims_mm),
                     "volume_cm3": "", "mass_g": "", "service": pp.url or pp.datasheet or ""})
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out / "manifest.csv").write_text(buf.getvalue())
    return log
