"""Deterministic manufacturing package: Gerbers, drill, BOM + CPL in the fab's format, STEP, PDFs.

Agents never hand-write these. ``rea-hw fab`` regenerates them from the KiCad files.
"""

from __future__ import annotations

import csv
import io
import shutil
import subprocess
import zipfile
from collections import defaultdict
from pathlib import Path

from . import kicad
from .gates import load_fab_profile
from .gates.sourcing import _needs_part, lcsc_of, mpn_of

PANEL_GAP_MM = 3.0  # routed gap between boards, bridged by mouse-bite tabs
PANEL_RAIL_MM = 5.0


def panel_grid(w: float, h: float, min_wh: tuple[float, float], gap: float = PANEL_GAP_MM,
               rail: float = PANEL_RAIL_MM) -> tuple[int, int, float, float] | None:
    """Smallest rows x cols panel (rails top and bottom) whose size meets the assembler's minimum in either
    orientation. None when one board already meets it."""
    lo, hi = sorted(min_wh)
    if min(w, h) >= lo and max(w, h) >= hi:
        return None
    best = None
    for rows in range(1, 7):
        for cols in range(1, 7):
            pw = cols * w + (cols - 1) * gap
            ph = rows * h + (rows - 1) * gap + 2 * (rail + gap)
            if min(pw, ph) >= lo and max(pw, ph) >= hi:
                key = (rows * cols, pw * ph)
                if best is None or key < best[0]:
                    best = (key, (rows, cols, round(pw, 2), round(ph, 2)))
    return best[1] if best else None


def _panel(proj: kicad.Project, fab: dict, board: kicad.Board, out: Path) -> dict:
    """An assembly panel (KiKit) when the board is below the fab's machine-assembly minimum: N-up grid, mouse-bite
    tabs, rails top and bottom with 3 tooling holes and 3 fiducials. Gerbers and a panel CPL in the fab's columns."""
    min_wh = (fab.get("assembly") or {}).get("min_board_mm")
    w, h = board.size
    if not min_wh or not w:
        return {}
    grid = panel_grid(w, h, tuple(min_wh))
    if grid is None:
        return {}
    rows, cols, pw, ph = grid
    pdir = out / "panel"
    if pdir.exists():
        shutil.rmtree(pdir)
    pdir.mkdir(parents=True)
    ppcb = pdir / f"{proj.name}-panel.kicad_pcb"
    cmd = ["kikit", "panelize",
           "--layout", f"grid; rows: {rows}; cols: {cols}; space: {PANEL_GAP_MM}mm",
           "--tabs", "fixed; width: 4mm; vcount: 2; hcount: 2",
           "--cuts", "mousebites; drill: 0.5mm; spacing: 0.8mm; offset: 0.2mm",
           "--framing", f"railstb; width: {PANEL_RAIL_MM}mm; space: {PANEL_GAP_MM}mm",
           "--tooling", "3hole; hoffset: 2.5mm; voffset: 2.5mm; size: 2mm",
           "--fiducials", "3fid; hoffset: 6mm; voffset: 2.5mm; coppersize: 1mm; opening: 2mm",
           "--post", "millradius: 1mm", str(proj.pcb), str(ppcb)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"panel_error": f"kikit: {exc}"[:300]}
    if p.returncode != 0 or not ppcb.exists():
        return {"panel_error": ("kikit: " + (p.stderr or p.stdout)[-600:])}
    gerb = pdir / "gerbers"
    gerb.mkdir()
    pb = kicad.load_board(ppcb)
    layers = pb.copper_layers + ["F.Paste", "B.Paste", "F.Silkscreen", "B.Silkscreen", "F.Mask", "B.Mask", "Edge.Cuts"]
    kicad.run_cli("pcb", "export", "gerbers", "-o", str(gerb) + "/", "-l", ",".join(layers), "--subtract-soldermask",
                  str(ppcb))
    kicad.run_cli("pcb", "export", "drill", "-o", str(gerb) + "/", "--format", "excellon", "--excellon-separate-th",
                  str(ppcb))
    zpath = out / f"{proj.name}-panel-gerbers.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(gerb.iterdir()):
            z.write(f, f.name)
    # Panel CPL: every instance of every placed part, in panel coordinates (x right, y up from the panel origin).
    x0, y0, _, y1 = pb.outline_bbox or (0, 0, 0, 0)
    keep = {f.ref for f in _rows_for_bom(board)}
    cols_ = fab["assembly"]["cpl_columns"]
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow(cols_)
    n = 0
    seen: dict[str, int] = {}
    for f in sorted(pb.footprints, key=lambda f: (f.ref, f.x, f.y)):
        if f.ref not in keep or f.dnp:
            continue
        # one row per board instance, each with its own designator (C1_1, C1_2): Lion's uploader keys rows by
        # designator, and a repeated C1 reads as one part placed twice (camera i1 discovery, 9 Nov)
        seen[f.ref] = seen.get(f.ref, 0) + 1
        row = {"Designator": f"{f.ref}_{seen[f.ref]}", "Mid X": f"{f.x - x0:.4f}mm", "Mid Y": f"{-(f.y - y1):.4f}mm",
               "Layer": "Top" if f.side == "top" else "Bottom", "Rotation": f"{f.rot % 360:.1f}"}
        wr.writerow([row.get(c, "") for c in cols_])
        n += 1
    cpl = out / f"{proj.name}-panel-cpl.csv"
    cpl.write_text(buf.getvalue())
    return {"panel": {"grid": f"{rows}x{cols}", "size_mm": [pw, ph], "boards": rows * cols, "placements": n,
                      "files": [zpath.name, cpl.name], "reason": f"board {w:.1f} x {h:.1f} mm is below the "
                      f"{min_wh[0]} x {min_wh[1]} mm machine-assembly minimum"}}


def _drill_map(f: Path) -> bool:
    """KiCad's drill maps (*-drl_map.gbr) are drawings for people, not fab data. Lion Circuits' uploader read them as
    a second board outline and a second drill layer (camera i1, 9 Nov), so they stay in gerbers/ but out of the zip."""
    return "-drl_map." in f.name


def _rows_for_bom(board: kicad.Board) -> list[kicad.Footprint]:
    return [f for f in board.footprints if not f.dnp and f.pads > 0 and "exclude_from_bom" not in f.attrs
            and _needs_part(f.ref, f.lib_id)]


def jlc_rotations(workspace, name, parts):
    """Match opt-in supplier pad centers to the actual top-side lands, in mm, Y down."""
    import json
    import math

    path = workspace / "rea" / f"{name}.jlc-pads.json"
    if not path.exists():
        return {}
    maps = json.loads(path.read_text())
    if not isinstance(maps, dict) or not maps:
        raise ValueError("Expected supplier pad maps")
    result = {}
    by_ref = {f.ref: f for f in parts}
    for item in maps.values():
        pads = item["pads"]
        if len(pads) < 2 or not item["refs"] or not item["source"].strip():
            raise ValueError("Incomplete supplier geometry")
        for ref in item["refs"]:
            f = by_ref.get(ref)
            if (not f or ref in result or f.side != "top" or not item["lcsc"]
                    or lcsc_of(f.fields) != item["lcsc"] or f.lib_id != item["footprint"]
                    or f.pads != len(pads) or pads.keys() != f.pad_xy.keys()):
                raise ValueError(f"{ref}: stale, duplicate or unsupported supplier pad map")
            # Limit to orthogonal assembly orientations. Ambiguity must stop the export.
            matches = []
            for quarter in range(4):
                if all(math.isfinite(x) and math.isfinite(y) and
                       abs(complex(x, y) * (-1j)**quarter -
                           (complex(*f.pad_xy[n]) - complex(f.x, f.y))) <= 0.025 + 1e-12  # mm, coordinate subtraction noise
                       for n, (x, y) in pads.items()):
                    matches.append(90 * quarter)
            if len(matches) != 1:
                raise ValueError(f"{ref}: no unique supplier rotation within 0.025 mm")
            result[ref] = matches[0]
    return result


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
    try:
        from . import assembly_guide

        main["assembly_guide"] = assembly_guide.write(workspace, spec, logs.get("main", {})).name
    except Exception as exc:  # noqa: BLE001 - the fab files are still valid without it
        main["assembly_guide_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return main


def _board_package(workspace: Path, proj: kicad.Project, profile: str, out: Path) -> dict:
    fab = load_fab_profile(profile, workspace)
    gerb = out / "gerbers"
    if gerb.exists():
        shutil.rmtree(gerb)
    gerb.mkdir(parents=True)
    log: dict = {"profile": fab["id"], "files": []}

    # v184: plot fresh fills, and keep them in the file (the board people open is the board that was plotted)
    kicad.refill_zones(proj)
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
            if not _drill_map(f):
                z.write(f, f.name)
    log["files"].append(zpath.name)

    x0, y0 = (0, 0) if fab["id"] == "jlcpcb" else (board.outline_bbox or (0, 0, 0, 0))[:2]
    parts = _rows_for_bom(board)

    angles = jlc_rotations(workspace, proj.name, parts) if fab["id"] == "jlcpcb" else {}
    # JLCDFM overlays CPL on absolute Gerber coordinates. Keep other profile origins unchanged.
    cpl_cols = fab["assembly"]["cpl_columns"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cpl_cols)
    for f in sorted(parts, key=lambda f: f.ref):
        if f.mount == "other" and not (lcsc_of(f.fields) or mpn_of(f.fields)):
            continue
        row = {"Designator": f.ref, "Mid X": f"{f.x - x0:.4f}mm", "Mid Y": f"{-(f.y - y0):.4f}mm",
               "Layer": "Top" if f.side == "top" else "Bottom", "Rotation": f"{angles.get(f.ref, f.rot) % 360:.1f}"}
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
               "Manufacturer": any_fp.field_ci("Manufacturer", "MFR Name") or "",
               "Description": any_fp.field_ci("Description", "Desc") or ""}
        w.writerow([row.get(c, "") for c in bom_cols])
    bom = out / f"{proj.name}-bom.csv"
    bom.write_text(buf.getvalue())
    log["files"].append(bom.name)

    if fab["assembly"].get("bom_format") == "lioncircuits":
        log["files"] += lion_bom(parts, out / f"{proj.name}-bom-lioncircuits.csv")
    if fab["assembly"].get("pos_per_side"):
        log["files"] += pos_per_side(proj, out)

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
    log.update(_panel(proj, fab, board, out))
    return log


# Lion Circuits' sample BOM (https://order-lioncircuits.s3-us-west-1.amazonaws.com/resources/public/BOM/sample_bom.xlsx,
# linked from their "standardized format" FAQ), row 2 of the sheet.
LION_BOM_COLUMNS = ["S.No", "Manufacturing Part No", "Designator", "Quantity", "Description (VALUE)", "Package (Case)",
                    "Top/Bottom", "Points (No. of Pins)", "Comments"]


def _ref_key(r: str) -> tuple:
    return (r.rstrip("0123456789"), int("0" + "".join(c for c in r if c.isdigit())))


def lion_bom(parts: list[kicad.Footprint], path: Path) -> list[str]:
    """The BOM in Lion's own columns, one line per manufacturer part number (their BOM upload matches by MPN):
    the side each line sits on and its pin count, which their sample asks for and the generic BOM lacks."""
    groups: dict[str, list[kicad.Footprint]] = defaultdict(list)
    for f in parts:
        mpn = f.field_ci("MPN", "Manufacturer_Part_Number", "MFR") or ""
        groups[mpn or f"(no MPN) {f.value} {f.lib_id.split(':')[-1]}"].append(f)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(LION_BOM_COLUMNS)
    rows = sorted(groups.items(), key=lambda kv: min(_ref_key(f.ref) for f in kv[1]))
    for i, (mpn, fps) in enumerate(rows, 1):
        refs = ", ".join(sorted((f.ref for f in fps), key=_ref_key))
        sides = sorted({"Top" if f.side == "top" else "Bottom" for f in fps}, reverse=True)
        f0 = fps[0]
        desc = f0.field_ci("Description", "Desc") or ""
        value = f"{f0.value} - {desc}" if desc and f0.value and f0.value not in desc else (desc or f0.value)
        maker = f0.field_ci("Manufacturer", "MFR Name") or ""
        w.writerow([i, "" if mpn.startswith("(no MPN)") else mpn, refs, len(fps), value,
                    f0.lib_id.split(":")[-1], ", ".join(sides), f0.pads, f"Manufacturer: {maker}" if maker else ""])
    path.write_text(buf.getvalue())
    return [path.name]


def pos_per_side(proj: kicad.Project, out: Path) -> list[str]:
    """Pick-and-place as Lion's KiCad FAQ asks: KiCad's own position file, CSV, mm, one file per side, only
    footprints with the SMD (insert) attribute, zipped together."""
    files = []
    for side, tag in (("front", "top"), ("back", "bottom")):
        dst = out / f"{proj.name}-pos-{tag}.csv"
        p = kicad.run_cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", side,
                          "--smd-only", "--exclude-dnp", "-o", str(dst), str(proj.pcb))
        if p.returncode == 0 and dst.exists():
            files.append(dst)
    if not files:
        return []
    zpath = out / f"{proj.name}-pos.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.name)
    return [f.name for f in files] + [zpath.name]
