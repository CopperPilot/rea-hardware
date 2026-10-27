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
        shutil.copy(m, proj / f"{LIB}.3dshapes" / m.name)
    names = []
    for f in (root / "lib.pretty").glob("*.kicad_mod"):
        text = f.read_text()
        text = re.sub(r'\(model "[^"]*?([^/"\\\\]+\.(?:wrl|step))"',
                      lambda mm: f'(model "${{KIPRJMOD}}/{LIB}.3dshapes/{Path(mm.group(1)).with_suffix(".step").name}"',
                      text)
        (proj / f"{LIB}.pretty" / f.name).write_text(text)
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
