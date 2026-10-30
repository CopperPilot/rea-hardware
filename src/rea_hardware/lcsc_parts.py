"""Real parts from LCSC: the symbol, footprint and 3D model of an LCSC part, from its EasyEDA library entry.

Owner rule (2026-10-27): every part has a real LCSC part number, and its real symbol, footprint and 3D model; no
placeholders. Watch i9's crown encoder (Alps EC10E, C398938) sat on a different encoder's footprint (Bourns PEC09)
with a 12-face box as its 3D model, so the crown checks measured a box.

``easyeda2kicad`` (AGPL-3.0, github.com/uPesy/easyeda2kicad.py) is run as an external command (``uvx``), never
imported or copied: it fetches the part from EasyEDA at build time.

    rea-hw lcsc-part C398938 hardware/    # -> hardware/lcsc.kicad_sym, lcsc.pretty/, lcsc.3dshapes/, lib tables
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from . import sexpr as sx

LIB = "lcsc"


def _cache(code: str) -> Path:
    return Path.home() / ".cache" / "rea-hardware" / "easyeda" / code.upper()


def _runner() -> list[str] | None:
    if shutil.which("easyeda2kicad"):
        return ["easyeda2kicad"]
    if shutil.which("uvx"):
        return ["uvx", "--quiet", "easyeda2kicad"]
    return None


def fetch(code: str) -> Path | None:
    """The part's EasyEDA library (``lib.kicad_sym``, ``lib.pretty/``, ``lib.3dshapes/``), cached; None if it
    could not be fetched (no network, unknown part, no runner)."""
    code = code.strip().upper()
    root = _cache(code)
    if (root / ".ok").exists():
        return root
    run = _runner()
    if run is None:
        return None
    root.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run([*run, "--full", f"--lcsc_id={code}", "--output", str(root / "lib")], capture_output=True,
                       text=True, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if not any((root / "lib.pretty").glob("*.kicad_mod")):
        return None
    (root / ".ok").write_text(code)
    return root


WRL_UNIT_MM = 2.54  # easyeda2kicad writes VRML in 0.1-inch units


def _wrl_bounds(wrl: Path) -> np.ndarray | None:
    pts = []
    for blk in re.findall(r"point\s*\[(.*?)\]", wrl.read_text(errors="ignore"), re.S):
        nums = [float(x) for x in re.findall(r"-?\d+\.?\d*(?:[eE][-+]?\d+)?", blk)]
        pts += [nums[i:i + 3] for i in range(0, len(nums) - 2, 3)]
    if not pts:
        return None
    a = np.array(pts) * WRL_UNIT_MM
    return np.array([a.min(axis=0), a.max(axis=0)])


def _step_shape(step: Path):
    from OCP.STEPControl import STEPControl_Reader

    r = STEPControl_Reader()
    if r.ReadFile(str(step)) != 1:
        return None
    r.TransferRoots()
    shape = r.OneShape()
    return None if shape is None or shape.IsNull() else shape


def _bounds(shape) -> np.ndarray:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    b = Bnd_Box()
    BRepBndLib.Add_s(shape, b)
    lo, hi = b.CornerMin(), b.CornerMax()
    return np.array([[lo.X(), lo.Y(), lo.Z()], [hi.X(), hi.Y(), hi.Z()]])


def step_offset(step: Path, wrl: Path) -> np.ndarray | None:
    """How far a part's STEP sits from its VRML, which is the one placed for the footprint (centre to centre, mm).
    easyeda2kicad leaves the STEP at its own origin: a C0805 spans z -0.65..0.65 instead of 0..1.3, so every LCSC
    part rendered from its STEP sat up to half its height inside the board (laptop i11's headphone jack 3.1 mm)."""
    shape, wb = _step_shape(step), _wrl_bounds(wrl)
    if shape is None or wb is None:
        return None
    sb = _bounds(shape)
    return wb.mean(axis=0) - sb.mean(axis=0)


def align_step(step: Path, wrl: Path, out: Path) -> np.ndarray | None:
    """Write ``step`` moved onto ``wrl``'s placement to ``out``; returns the shift (None if it could not be read)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    d = step_offset(step, wrl)
    if d is None:
        return None
    if np.abs(d).max() < 0.01:
        if out != step:
            shutil.copy(step, out)
        return d
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(*map(float, d)))
    moved = BRepBuilderAPI_Transform(_step_shape(step), t, True).Shape()
    w = STEPControl_Writer()
    w.Transfer(moved, STEPControl_AsIs)
    tmp = out.with_suffix(".tmp.step")
    w.Write(str(tmp))
    tmp.replace(out)
    return d


def footprint_file(code: str) -> Path | None:
    root = fetch(code)
    return next(iter(sorted((root / "lib.pretty").glob("*.kicad_mod"))), None) if root else None


def pin_centres(fp_node) -> dict[str, np.ndarray]:
    """Centre of each numbered pin of a footprint node, in its own frame. Unnumbered pads (mounting posts, paste
    windows) are left out; a pin drawn as several pads (an exposed pad split for paste) is their centroid."""
    groups: dict[str, list[np.ndarray]] = {}
    for pd in sx.children(fp_node, "pad"):
        at = sx.child(pd, "at")
        num = str(sx.value(pd, 1, "")).strip()
        if at is None or not num or str(sx.value(pd, 2, "")) == "np_thru_hole":
            continue
        groups.setdefault(num, []).append(np.array([sx.num(at, 1), sx.num(at, 2)]))
    return {k: np.mean(v, axis=0) for k, v in groups.items()}


def pad_centres(fp_node) -> np.ndarray:
    pins = pin_centres(fp_node)
    return np.array(list(pins.values())) if pins else np.zeros((0, 2))


def pins_match(a: dict[str, np.ndarray], b: dict[str, np.ndarray]) -> tuple[bool, float]:
    """Do two footprints place the same numbered pins in the same places (any rotation/mirror, any origin)?
    Electrical pins must agree; a mounting pin (non-numeric name) present on one side only is ignored. Tolerance:
    0.35 mm or 10% of the footprint's span (land-pattern styles differ: SOT-23 pads sit 0.2 mm further out in EasyEDA)."""
    def numeric(k: str) -> bool:
        return k.isdigit() or (k[:1].isalpha() and k[1:].isdigit() and len(k) <= 3)  # 1, 12, A1, B12 (BGA)

    ea, eb = {k for k in a if numeric(k)}, {k for k in b if numeric(k)}
    if ea != eb or not ea:
        return False, float("inf")
    keys = sorted(ea)
    pa = np.array([a[k] for k in keys])
    pb = np.array([b[k] for k in keys])
    pa = pa - pa.mean(axis=0)
    pb = pb - pb.mean(axis=0)
    span = float(np.ptp(pb, axis=0).max()) if len(pb) > 1 else 0.0
    tol = max(0.35, 0.1 * span)
    best = float("inf")
    for mirror in (1.0, -1.0):
        for c, s_ in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            R = np.array([[c, -s_], [s_, c]])
            t = (pa * np.array([mirror, 1.0])) @ R.T
            best = min(best, float(np.max(np.linalg.norm(t - pb, axis=1))))
    return best <= tol, best


def pads_match(a, b, tol: float = 0.2):  # kept for callers passing arrays
    if isinstance(a, dict):
        return pins_match(a, b)
    return pins_match({str(i): p for i, p in enumerate(a)}, {str(i): p for i, p in enumerate(b)})


def install(code: str, project_dir: str | Path) -> dict:
    """Copy the part's symbol, footprint and 3D model into ``project_dir`` as library ``lcsc``."""
    from .refs import _ensure_table, _sexpr_block

    code = code.strip().upper()
    root = fetch(code)
    if root is None:
        raise RuntimeError(f"{code}: could not fetch it from EasyEDA (network, unknown part, or no uvx)")
    proj = Path(project_dir)
    proj.mkdir(parents=True, exist_ok=True)
    (proj / f"{LIB}.pretty").mkdir(exist_ok=True)
    (proj / f"{LIB}.3dshapes").mkdir(exist_ok=True)
    for m in (root / "lib.3dshapes").glob("*"):
        dst = proj / f"{LIB}.3dshapes" / m.name
        wrl = m.with_suffix(".wrl")
        if m.suffix.lower() == ".step" and wrl.exists():
            if align_step(m, wrl, dst) is None:
                shutil.copy(m, dst)
        else:
            shutil.copy(m, dst)
    names = []
    for f in (root / "lib.pretty").glob("*.kicad_mod"):
        text = f.read_text()
        text = re.sub(r'\(model "[^"]*?([^/"\\\\]+\.(?:wrl|step))"',
                      lambda mm: f'(model "${{KIPRJMOD}}/{LIB}.3dshapes/{Path(mm.group(1)).with_suffix(".step").name}"',
                      text)
        (proj / f"{LIB}.pretty" / f.name).write_text(text)
        # A connector's footprint carries its mating zone, so KiCad DRC flags parts where the plug goes.
        from .connectors import add_zone_to_mod

        add_zone_to_mod(proj / f"{LIB}.pretty" / f.name)
        names.append(f.stem)
    src = root / "lib.kicad_sym"
    sym_names: list[str] = []
    if src.exists():
        lib_text = src.read_text()
        dst = proj / f"{LIB}.kicad_sym"
        existing = dst.read_text() if dst.exists() else '(kicad_symbol_lib\n  (version 20231120)\n  (generator "rea-hardware")\n)\n'
        for m in re.finditer(r'\(symbol "([^"]+)"', lib_text):
            name = m.group(1)
            if re.search(r"_\d+_\d+$", name) or f'(symbol "{name}"' in existing:
                continue
            block = _sexpr_block(lib_text, m.start())
            block = re.sub(r'\(property "Footprint" "[^"]*"', f'(property "Footprint" "{LIB}:{names[0]}"', block) \
                if names else block
            existing = existing.rstrip()
            existing = existing[:existing.rfind(")")] + "  " + block + "\n)\n"
            sym_names.append(name)
        dst.write_text(existing)
    _ensure_table(proj / "sym-lib-table", "sym", f"${{KIPRJMOD}}/{LIB}.kicad_sym", name=LIB)
    _ensure_table(proj / "fp-lib-table", "fp", f"${{KIPRJMOD}}/{LIB}.pretty", name=LIB)
    return {"lcsc": code, "footprints": [f"{LIB}:{n}" for n in names], "symbols": [f"{LIB}:{n}" for n in sym_names]}


def pad_positions(fp_node, merge_mm: float = 0.3) -> np.ndarray:
    """Distinct centres of every numbered (electrical) pad, names ignored; pads within ``merge_mm`` are one."""
    pts: list[np.ndarray] = []
    for pd in sx.children(fp_node, "pad"):
        at = sx.child(pd, "at")
        if at is None or not str(sx.value(pd, 1, "")).strip() or str(sx.value(pd, 2, "")) == "np_thru_hole":
            continue
        q = np.array([sx.num(at, 1), sx.num(at, 2)])
        if not any(np.linalg.norm(q - p) < merge_mm for p in pts):
            pts.append(q)
    return np.array(pts) if pts else np.zeros((0, 2))


def same_part_footprint(board_fp, lcsc_fp) -> tuple[bool, float]:
    """Same pins by number, or (libraries number tabs/shields differently) the same pad positions."""
    ok, d = pins_match(pin_centres(board_fp), pin_centres(lcsc_fp))
    if ok:
        return ok, d
    a, b = pad_positions(board_fp), pad_positions(lcsc_fp)
    if len(a) != len(b) or not len(a):
        return False, float("inf")
    a = a - a.mean(axis=0)
    b = b - b.mean(axis=0)
    tol = max(0.35, 0.1 * float(np.ptp(b, axis=0).max()))
    best = float("inf")
    for mirror in (1.0, -1.0):
        for c, s_ in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            t = (a * np.array([mirror, 1.0])) @ np.array([[c, -s_], [s_, c]]).T
            best = min(best, max(float(np.min(np.linalg.norm(b - q, axis=1))) for q in t))
    return best <= tol, best


def repair_project(project_dir: str | Path) -> list[tuple[str, list[float]]]:
    """Re-align every STEP in a project's lcsc.3dshapes onto its cached VRML (projects installed before v68)."""
    fixed = []
    shapes = Path(project_dir) / f"{LIB}.3dshapes"
    cache = Path.home() / ".cache" / "rea-hardware" / "easyeda"
    for step in sorted(shapes.glob("*.step")) if shapes.exists() else []:
        src = next(iter(sorted(cache.glob(f"*/lib.3dshapes/{step.name}"))), None)
        wrl = src.with_suffix(".wrl") if src else None
        if src is None or wrl is None or not wrl.exists():
            continue
        d = align_step(step, wrl, step)  # the project's own STEP (a cached copy can be unreadable)
        if d is not None and np.abs(d).max() >= 0.01:
            fixed.append((step.name, [round(float(x), 2) for x in d]))
    return fixed
