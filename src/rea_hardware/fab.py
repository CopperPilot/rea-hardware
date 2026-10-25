"""Deterministic manufacturing package: Gerbers, drill, BOM + CPL in the fab's format, STEP, PDFs.

Agents never hand-write these. ``rea-hw fab`` regenerates them from the KiCad files.
"""

from __future__ import annotations

import csv
import io
import shutil
import zipfile
from collections import defaultdict
from pathlib import Path

from . import kicad
from .gates import load_fab_profile
from .gates.sourcing import _needs_part, lcsc_of


def _rows_for_bom(board: kicad.Board) -> list[kicad.Footprint]:
    return [f for f in board.footprints if not f.dnp and f.pads > 0 and "exclude_from_bom" not in f.attrs
            and _needs_part(f.ref, f.lib_id)]


def build_package(workspace: Path, profile: str = "jlcpcb") -> dict:
    """Fab package for every board: fab/ for the main board, fab/<id>/ for each sub-board."""
    from .spec import load_spec

    try:
        spec = load_spec(workspace)
        projects = kicad.find_projects(workspace, spec.product.slug, [b.id for b in spec.sub_boards])
    except Exception:  # noqa: BLE001
        projects = {"main": kicad.find_project(workspace)}
    logs = {}
    for bid, proj in projects.items():
        logs[bid] = _board_package(workspace, proj, profile, workspace / "fab" / ("" if bid == "main" else bid))
    main = logs.get("main", {})
    if len(logs) > 1:
        main = {**main, "boards": {k: v.get("files") for k, v in logs.items()}}
    try:
        from .mechfab import build_mech_package

        main["mech"] = build_mech_package(workspace, spec)
    except Exception as exc:  # noqa: BLE001 - the PCB package is still valid without it
        main["mech_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return main


def _board_package(workspace: Path, proj: kicad.Project, profile: str, out: Path) -> dict:
    fab = load_fab_profile(profile, workspace)
    gerb = out / "gerbers"
    if gerb.exists():
        shutil.rmtree(gerb)
    gerb.mkdir(parents=True)
    log: dict = {"profile": fab["id"], "files": []}

    board = kicad.load_board(proj.pcb)
    layers = board.copper_layers + ["F.Paste", "B.Paste", "F.Silkscreen", "B.Silkscreen", "F.Mask", "B.Mask",
                                    "Edge.Cuts"]
    p = kicad.run_cli("pcb", "export", "gerbers", "-o", str(gerb) + "/", "-l", ",".join(layers),
                      "--subtract-soldermask", str(proj.pcb))
    if p.returncode != 0:
        raise kicad.KiCadError(f"gerber export failed: {p.stderr[-1500:]}")
    kicad.run_cli("pcb", "export", "drill", "-o", str(gerb) + "/", "--format", "excellon",
                  "--excellon-separate-th", "--generate-map", "--map-format", "gerberx2", str(proj.pcb))
    zpath = out / f"{proj.name}-gerbers.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(gerb.iterdir()):
            z.write(f, f.name)
    log["files"].append(zpath.name)

    x0, y0 = (board.outline_bbox or (0, 0, 0, 0))[:2]
    parts = _rows_for_bom(board)

    # CPL (pick and place) in fab columns. Board coords -> fab coords: x right, y up from outline origin.
    cpl_cols = fab["assembly"]["cpl_columns"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cpl_cols)
    for f in sorted(parts, key=lambda f: f.ref):
        if f.mount == "other" and not lcsc_of(f.fields):
            continue
        row = {"Designator": f.ref, "Mid X": f"{f.x - x0:.4f}mm", "Mid Y": f"{-(f.y - y0):.4f}mm",
               "Layer": "Top" if f.side == "top" else "Bottom", "Rotation": f"{f.rot % 360:.1f}"}
        w.writerow([row.get(c, "") for c in cpl_cols])
    cpl = out / f"{proj.name}-cpl.csv"
    cpl.write_text(buf.getvalue())
    log["files"].append(cpl.name)

    # BOM grouped by (value, footprint, LCSC).
    groups: dict[tuple, list[kicad.Footprint]] = defaultdict(list)
    for f in parts:
        groups[(f.value, f.lib_id.split(":")[-1], lcsc_of(f.fields) or "")].append(f)
    bom_cols = fab["assembly"]["bom_columns"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(bom_cols)
    for (value, fp, code), fps in sorted(groups.items(), key=lambda kv: sorted(f.ref for f in kv[1])[0]):
        refs = ",".join(sorted((f.ref for f in fps), key=lambda r: (r.rstrip("0123456789"), int("0" + "".join(c for c in r if c.isdigit())))))
        any_fp = fps[0]
        row = {"Comment": value, "Designator": refs, "Footprint": fp, "LCSC Part #": code, "Value": value,
               "Quantity": str(len(fps)), "MPN": any_fp.field_ci("MPN", "Manufacturer_Part_Number", "MFR") or "",
               "Manufacturer": any_fp.field_ci("Manufacturer", "MFR Name") or ""}
        w.writerow([row.get(c, "") for c in bom_cols])
    bom = out / f"{proj.name}-bom.csv"
    bom.write_text(buf.getvalue())
    log["files"].append(bom.name)

    step = out / f"{proj.name}.step"
    try:
        kicad.export_3d(proj, step, "step")
        log["files"].append(step.name)
    except kicad.KiCadError as exc:
        log["step_error"] = str(exc)[:300]
    pdf = out / f"{proj.name}-schematic.pdf"
    kicad.run_cli("sch", "export", "pdf", "-o", str(pdf), str(proj.sch))
    if pdf.exists():
        log["files"].append(pdf.name)
    log["gerber_files"] = sorted(f.name for f in gerb.iterdir())
    return log
