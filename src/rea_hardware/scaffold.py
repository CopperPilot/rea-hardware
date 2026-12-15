"""Deterministic scaffolding: new workspace, and a KiCad project generated from the spec.

Everything that can be derived from the spec is written by rea, not by an agent: fab design rules,
stackup, board outline, mounting holes, the test suite, Makefile and fab profile. Agents only add
the circuit, the placement/routing, and the enclosure geometry.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import uuid
from importlib import resources
from pathlib import Path

from .gates import load_fab_profile
from .spec import Spec

TEMPLATE = resources.files("rea_hardware") / "template"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
LOCKED = ["tests/test_design.py", "tests/conftest.py"]


def _add_input_image(src: Path, inputs: Path, max_px: int = 1280) -> Path:
    """Keep the original under inputs/original/ and give agents a <=1280 px JPEG (faster, cheaper turns)."""
    from PIL import Image

    (inputs / "original").mkdir(parents=True, exist_ok=True)
    shutil.copy(src, inputs / "original" / src.name)
    im = Image.open(src)
    im = im.convert("RGB")
    im.thumbnail((max_px, max_px))
    out = inputs / (src.stem + ".jpg")
    im.save(out, quality=88)
    return out


def _u(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"rea-hardware/{seed}"))


def init_workspace(workspace: Path, images: list[Path], prompt: str, fab: str = "jlcpcb", force: bool = False) -> Path:
    workspace = Path(workspace).resolve()
    if workspace.exists() and any(workspace.iterdir()) and not force:
        if (workspace / "rea").exists():
            return workspace
        raise FileExistsError(f"{workspace} is not empty (use --force to scaffold into it)")
    (workspace / "inputs").mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    for img in images:
        img = Path(img).expanduser()
        files += sorted(s for s in img.iterdir() if s.suffix.lower() in IMAGE_SUFFIXES) if img.is_dir() else [img]
    for f in files:
        _add_input_image(f, workspace / "inputs")
    (workspace / "inputs" / "prompt.md").write_text(prompt.strip() + "\n")
    for d in ("rea/runs", "hardware", "case/out", "docs", "fab"):
        (workspace / d).mkdir(parents=True, exist_ok=True)
    for name in ("Makefile", "pyproject.toml", ".gitignore", "tests/test_design.py", "tests/conftest.py",
                 "case/README.md", "hardware/README.md"):
        src = TEMPLATE / name.replace(".gitignore", "gitignore")
        dst = workspace / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(src.read_text())
    shutil.copy(Path(str(resources.files("rea_hardware") / "fab_profiles" / f"{fab}.yaml")), workspace / "fab" / f"{fab}.yaml")
    lock = {rel: hashlib.sha256((workspace / rel).read_bytes()).hexdigest() for rel in LOCKED}
    (workspace / "rea" / "tests.lock.json").write_text(json.dumps(lock, indent=2))
    if not (workspace / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=workspace, check=False)
    return workspace


# ----------------------------------------------------------------------------- KiCad project

_LAYERS_2 = ['(0 "F.Cu" signal)', '(2 "B.Cu" signal)']
_LAYERS_4 = ['(0 "F.Cu" signal)', '(4 "In1.Cu" signal)', '(6 "In2.Cu" signal)', '(2 "B.Cu" signal)']
_LAYERS_6 = ['(0 "F.Cu" signal)', '(4 "In1.Cu" signal)', '(6 "In2.Cu" signal)', '(8 "In3.Cu" signal)',
             '(10 "In4.Cu" signal)', '(2 "B.Cu" signal)']
_LAYERS_8 = ['(0 "F.Cu" signal)', '(4 "In1.Cu" signal)', '(6 "In2.Cu" signal)', '(8 "In3.Cu" signal)',
             '(10 "In4.Cu" signal)', '(12 "In5.Cu" signal)', '(14 "In6.Cu" signal)', '(2 "B.Cu" signal)']
# v183: 10 layers for an SoC with LPDDR (tau-zero, 11 Dec 2026): S G S S G P S S G S, every signal layer next to a plane,
# the two signal pairs 0.21 mm apart (7628) to keep broadside coupling down, the split power plane on In5.
_LAYERS_10 = ['(0 "F.Cu" signal)', '(4 "In1.Cu" power)', '(6 "In2.Cu" signal)', '(8 "In3.Cu" signal)',
              '(10 "In4.Cu" power)', '(12 "In5.Cu" power)', '(14 "In6.Cu" signal)', '(16 "In7.Cu" signal)',
              '(18 "In8.Cu" power)', '(2 "B.Cu" signal)']
# JLC's own materials (https://jlcpcb.com/impedance: 1080 0.0764 mm Dk 3.91, 7628 0.2104 mm Dk 4.4, core Dk 4.6). JLC
# publishes no 10-layer table: the stack is reviewed at quote. Inner signal Z0 at 0.09 mm ~49.6 ohm, outer ~54.8 ohm.
_JLC_10L_1MM6 = [("prepreg", 0.0764, "1080", 3.91), ("core", 0.075, "FR4", 4.6), ("prepreg", 0.2104, "7628", 4.4),
                 ("core", 0.075, "FR4", 4.6), ("prepreg", 0.5208, "7628+core+7628", 4.45), ("core", 0.075, "FR4", 4.6),
                 ("prepreg", 0.2104, "7628", 4.4), ("core", 0.075, "FR4", 4.6), ("prepreg", 0.0764, "1080", 3.91)]
OUTER_CU_MM, INNER_CU_MM, MASK_MM, ER = 0.035, 0.0152, 0.01, 4.1


def _stackup(layers: int, thickness: float) -> str:
    """A planning stackup that adds up to the board thickness: 1 oz outer and 0.5 oz inner copper, FR-4 between,
    prepreg next to the outer layers and cores in the middle. The impedance gate (board.high_speed) reads its
    dielectric heights; confirm the real stack in the fab's impedance calculator before ordering."""
    names = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, layers - 1)] + ["B.Cu"]
    if layers == 10 and abs(thickness - 1.6) < 0.05:
        parts = ['(layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))']
        for i, n in enumerate(names):
            cu = OUTER_CU_MM if n in ("F.Cu", "B.Cu") else INNER_CU_MM
            parts.append(f'(layer "{n}" (type "copper") (thickness {cu}))')
            if i < 9:
                kind, th, mat, er = _JLC_10L_1MM6[i]
                parts.append(f'(layer "dielectric {i + 1}" (type "{kind}") (thickness {th}) (material "{mat}") '
                             f'(epsilon_r {er}) (loss_tangent 0.02))')
        parts.append('(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))')
        return "(stackup " + " ".join(parts) + " (copper_finish \"ENIG\") (dielectric_constraints yes))"
    copper = 2 * OUTER_CU_MM + (layers - 2) * INNER_CU_MM
    gaps = layers - 1
    total = max(thickness - copper - 2 * MASK_MM, 0.05 * gaps)
    # outer prepregs slightly thinner than the cores (tight coupling to the reference plane under the outer layer)
    weights = [0.8 if i in (0, gaps - 1) else 1.0 for i in range(gaps)]
    dz = [total * w / sum(weights) for w in weights]
    parts = ['(layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))']
    for i, n in enumerate(names):
        cu = OUTER_CU_MM if n in ("F.Cu", "B.Cu") else INNER_CU_MM
        parts.append(f'(layer "{n}" (type "copper") (thickness {cu}))')
        if i < gaps:
            kind = "prepreg" if i % 2 == 0 else "core"
            parts.append(f'(layer "dielectric {i + 1}" (type "{kind}") (thickness {dz[i]:.4f}) (material "FR4") '
                         f'(epsilon_r {ER}) (loss_tangent 0.02))')
    parts.append('(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))')
    return "(stackup " + " ".join(parts) + " (copper_finish \"ENIG\") (dielectric_constraints no))"


_USER_LAYERS = """(9 "F.Adhes" user "F.Adhesive") (11 "B.Adhes" user "B.Adhesive") (13 "F.Paste" user)
 (15 "B.Paste" user) (5 "F.SilkS" user "F.Silkscreen") (7 "B.SilkS" user "B.Silkscreen") (1 "F.Mask" user)
 (3 "B.Mask" user) (17 "Dwgs.User" user "User.Drawings") (19 "Cmts.User" user "User.Comments")
 (21 "Eco1.User" user "User.Eco1") (23 "Eco2.User" user "User.Eco2") (25 "Edge.Cuts" user) (27 "Margin" user)
 (31 "F.CrtYd" user "F.Courtyard") (29 "B.CrtYd" user "B.Courtyard") (35 "F.Fab" user) (33 "B.Fab" user)"""


SHEETS = ("A4", "A3", "A2", "A1", "A0")
SHEET_MARGIN_MM = 20.0  # room around the board for the title block and dimensions


def sheet_for(w: float, h: float) -> tuple[str, float, float]:
    """The smallest landscape ISO sheet the board fits on with a margin: (name, width, height)."""
    from .kicad import PAPER_MM

    for name in SHEETS:
        sw, sh = PAPER_MM[name]
        if w + 2 * SHEET_MARGIN_MM <= sw and h + 2 * SHEET_MARGIN_MM <= sh:
            return name, sw, sh
    return ("A0", *PAPER_MM["A0"])


def board_origin(w: float, h: float) -> tuple[str, float, float]:
    """Where the outline's top-left corner goes so the board sits in the middle of its drawing sheet (on a 0.1 mm
    grid): (sheet name, x, y). A board drawn at (0, 0) hangs off the sheet's top-left corner in every view."""
    name, sw, sh = sheet_for(w, h)
    return name, round(sw / 2 - w / 2, 1), round(sh / 2 - h / 2, 1)


def _outline(w: float, h: float, r: float, ox: float = 0.0, oy: float = 0.0) -> list[str]:
    def line(x0, y0, x1, y1, k):
        x0, y0, x1, y1 = x0 + ox, y0 + oy, x1 + ox, y1 + oy
        return (f'(gr_line (start {x0:.4f} {y0:.4f}) (end {x1:.4f} {y1:.4f}) (stroke (width 0.05) (type solid))'
                f' (layer "Edge.Cuts") (uuid "{_u(f"edge{k}")}"))')

    if r <= 0:
        return [line(0, 0, w, 0, 1), line(w, 0, w, h, 2), line(w, h, 0, h, 3), line(0, h, 0, 0, 4)]
    c = r * (1 - math.cos(math.pi / 4))
    out = [line(r, 0, w - r, 0, 1), line(w, r, w, h - r, 2), line(w - r, h, r, h, 3), line(0, h - r, 0, r, 4)]
    arcs = [((w - r, 0), (w - c, c), (w, r)), ((w, h - r), (w - c, h - c), (w - r, h)),
            ((r, h), (c, h - c), (0, h - r)), ((0, r), (c, c), (r, 0))]
    for k, (s, m, e) in enumerate(arcs):
        s, m, e = (s[0] + ox, s[1] + oy), (m[0] + ox, m[1] + oy), (e[0] + ox, e[1] + oy)
        out.append(f'(gr_arc (start {s[0]:.4f} {s[1]:.4f}) (mid {m[0]:.4f} {m[1]:.4f}) (end {e[0]:.4f} {e[1]:.4f})'
                   f' (stroke (width 0.05) (type solid)) (layer "Edge.Cuts") (uuid "{_u(f"arc{k}")}"))')
    return out


def _stock_hole(i: int, x: float, y: float, drill: float) -> str | None:
    """Insert the stock KiCad mounting-hole footprint (so DRC's library check passes)."""
    import re


    for base in ("/usr/share/kicad/footprints", "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints"):
        lib = Path(base) / "MountingHole.pretty"
        if not lib.exists():
            continue
        names = sorted(p.stem for p in lib.glob(f"MountingHole_{drill:g}mm*.kicad_mod")
                       if re.fullmatch(rf"MountingHole_{re.escape(f'{drill:g}')}mm(_M[0-9.]+)?", p.stem))
        if not names:
            return None
        name = names[0]
        text = (lib / f"{name}.kicad_mod").read_text()
        text = re.sub(r'^\(footprint "[^"]+"', f'(footprint "MountingHole:{name}"', text, count=1)
        text = re.sub(r'\n\s*\((version|generator|generator_version) [^\n]*\)', "", text)
        text = text.replace('"REF**"', f'"H{i}"', 1)
        # Board-only: holes are mechanical, not in the schematic (keeps schematic parity clean).
        text = re.sub(r"\(attr ([^)]*)\)", lambda m: "(attr board_only " + m.group(1).replace("board_only", "").strip() + ")", text, count=1)
        if "(attr " not in text:
            text = text.replace(f'(at {x:.4f} {y:.4f})', f'(at {x:.4f} {y:.4f})\n\t(attr board_only exclude_from_pos_files exclude_from_bom)', 1)
        text = re.sub(r'(\(layer "F.Cu"\))', rf'\1\n\t(uuid "{_u(f"mh{i}")}")\n\t(at {x:.4f} {y:.4f})', text, count=1)
        return text
    return None


def _hole(i: int, x: float, y: float, drill: float) -> str:
    stock = _stock_hole(i, x, y, drill)
    if stock:
        return stock
    pad = drill + 0.0
    return (f'(footprint "MountingHole:MountingHole_{drill:g}mm" (layer "F.Cu") (uuid "{_u(f"mh{i}")}") (at {x:.4f} {y:.4f})'
            f' (property "Reference" "H{i}" (at 0 -{drill:g} 0) (layer "F.SilkS") (hide yes) (uuid "{_u(f"mhr{i}")}")'
            f' (effects (font (size 1 1) (thickness 0.15))))'
            f' (property "Value" "MountingHole" (at 0 {drill:g} 0) (layer "F.Fab") (hide yes) (uuid "{_u(f"mhv{i}")}")'
            f' (effects (font (size 1 1) (thickness 0.15))))'
            f' (attr board_only exclude_from_pos_files exclude_from_bom)'
            f' (fp_circle (center 0 0) (end {drill / 2 + 0.25:.3f} 0) (stroke (width 0.05) (type solid)) (fill no)'
            f' (layer "F.CrtYd") (uuid "{_u(f"mhc{i}")}"))'
            f' (pad "" np_thru_hole circle (at 0 0) (size {pad:g} {pad:g}) (drill {drill:g}) (layers "*.Cu" "*.Mask")'
            f' (uuid "{_u(f"mhp{i}")}")))')


def kicad_rules(fab: dict, layers: int) -> tuple[dict, list[dict]]:
    pcb = fab["pcb"]
    cls = "two_layer" if layers <= 2 else "multilayer"

    def pick(v):
        return v[cls] if isinstance(v, dict) else v

    rec = fab.get("recommended", {})
    rules = {
        "min_clearance": pick(pcb["min_clearance_mm"]),
        "min_track_width": pick(pcb["min_track_mm"]),
        "min_via_annular_width": pick(pcb["min_annular_ring_mm"]),
        "min_via_diameter": pcb["min_via_diameter_mm"],
        "min_through_hole_diameter": pcb["min_pth_drill_mm"],
        "min_hole_to_hole": pcb["min_hole_to_hole_mm"],
        "min_copper_edge_clearance": max(pcb["min_copper_to_edge_mm"], rec.get("copper_to_edge_mm", 0)),
        "min_hole_clearance": pcb.get("min_hole_to_copper_mm", 0.2),  # v170: from the profile (was a fixed 0.2)
        "min_silk_clearance": 0.0,
        "min_text_height": pcb.get("min_silk_text_height_mm", 0.8),
        "min_text_thickness": pcb.get("min_silk_line_mm", 0.15),
        "solder_mask_to_copper_clearance": 0.0,
        "min_microvia_diameter": 0.2,
        "min_microvia_drill": 0.1,
        "min_resolved_spokes": 2,
    }
    classes = [{
        "name": "Default",
        "clearance": rec.get("clearance_mm", 0.2),
        "track_width": rec.get("track_mm", 0.2),
        "via_diameter": rec.get("via_diameter_mm", 0.6),
        "via_drill": rec.get("via_drill_mm", 0.3),
        "microvia_diameter": 0.3, "microvia_drill": 0.1,
        "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
        "wire_width": 6, "bus_width": 12, "line_style": 0, "schematic_color": "rgba(0, 0, 0, 0.000)",
        "pcb_color": "rgba(0, 0, 0, 0.000)", "priority": 2147483647,
    }, {
        "name": "Power",
        "clearance": rec.get("clearance_mm", 0.2),
        "track_width": 0.5,
        "via_diameter": rec.get("via_diameter_mm", 0.6),
        "via_drill": rec.get("via_drill_mm", 0.3),
        "microvia_diameter": 0.3, "microvia_drill": 0.1,
        "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
        "wire_width": 6, "bus_width": 12, "line_style": 0, "schematic_color": "rgba(0, 0, 0, 0.000)",
        "pcb_color": "rgba(0, 0, 0, 0.000)", "priority": 0,
    }]
    return rules, classes


def create_kicad_project(workspace: Path, spec: Spec, overwrite: bool = False) -> Path:
    """Main board at hardware/<slug>.*; each sub-board at hardware/<id>/<slug>-<id>.*"""
    main = _create_board_project(workspace / "hardware", spec.product.slug, spec, spec.board, spec.fab.layers, overwrite)
    for sb in spec.sub_boards:
        _create_board_project(workspace / "hardware" / sb.id, f"{spec.product.slug}-{sb.id}", spec, sb,
                              sb.layers or spec.fab.layers, overwrite)
    return main


def _create_board_project(hw: Path, slug: str, spec: Spec, b, layers: int, overwrite: bool) -> Path:
    workspace = hw.parent if hw.name == "hardware" else hw.parent.parent
    hw.mkdir(parents=True, exist_ok=True)
    pro, sch, pcb = (hw / f"{slug}.{ext}" for ext in ("kicad_pro", "kicad_sch", "kicad_pcb"))
    if pcb.exists() and not overwrite:
        return pro
    fab = load_fab_profile(spec.fab.profile, workspace)
    rules, classes = kicad_rules(fab, layers)
    severities = {"missing_courtyard": "error", "courtyards_overlap": "error", "silk_overlap": "warning",
                  "lib_footprint_mismatch": "warning", "lib_footprint_issues": "warning"}
    pro.write_text(json.dumps({
        "board": {"design_settings": {"defaults": {}, "rules": rules, "rule_severities": severities,
                                      "track_widths": [0.0, 0.15, 0.2, 0.3, 0.5, 0.8], "via_dimensions": [
                                          {"diameter": 0.0, "drill": 0.0}, {"diameter": classes[0]["via_diameter"], "drill": classes[0]["via_drill"]}]}},
        "meta": {"filename": pro.name, "version": 3},
        # KiCad 10 names schematic nets with a sheet path ("/+5V", "/VBUS"), so patterns must allow a prefix.
        "net_settings": {"classes": classes, "meta": {"version": 4}, "netclass_patterns": [
            {"netclass": "Power", "pattern": p} for p in (
                "+*", "/+*", "*/+*", "VBAT*", "*VBAT*", "VBUS*", "*VBUS*", "VSYS*", "*VSYS*", "VIN*", "*VIN*",
                "*5V*", "*3V3*", "*12V*", "GND", "/GND", "*PGND*")]},
        "rea_hardware": {"generated_from": "rea/spec.yaml", "fab": fab["id"]},
    }, indent=2))
    if layers not in (2, 4, 6, 8, 10):
        raise ValueError(f"{layers}-layer boards are not supported (2, 4, 6, 8 or 10)")
    copper = {2: _LAYERS_2, 4: _LAYERS_4, 6: _LAYERS_6, 8: _LAYERS_8, 10: _LAYERS_10}[layers]
    stack = _stackup(layers, spec.fab.thickness_mm) if layers >= 4 else ""
    # The board sits in the middle of its drawing sheet; spec coordinates stay relative to the outline's top-left,
    # which is also the board's grid and auxiliary (drill/place) origin, so KiCad shows them as they are in the spec.
    paper, ox, oy = board_origin(b.width_mm, b.height_mm)
    body = [
        "(kicad_pcb", "(version 20260206)", '(generator "rea-hardware")', '(generator_version "10.0")',
        f"(general (thickness {spec.fab.thickness_mm}) (legacy_teardrops no))", f'(paper "{paper}")',
        f'(title_block (title "{spec.product.name}") (comment 1 "generated by rea-hardware from rea/spec.yaml"))',
        "(layers " + " ".join(copper) + " " + _USER_LAYERS + ")",
        f"(setup {stack} (pad_to_mask_clearance 0) (allow_soldermask_bridges_in_footprints no)"
        f" (aux_axis_origin {ox} {oy}) (grid_origin {ox} {oy}))",
        '(net 0 "")',
        *_outline(b.width_mm, b.height_mm, b.corner_radius_mm, ox, oy),
        *[_hole(i + 1, h.x_mm + ox, h.y_mm + oy, h.drill_mm) for i, h in enumerate(b.mounting_holes)],
        ")",
    ]
    pcb.write_text("\n".join(body) + "\n")
    sch.write_text(
        f'(kicad_sch (version 20260306) (generator "eeschema") (generator_version "10.0") (uuid "{_u(slug + "sch")}")'
        f' (paper "A3") (title_block (title "{spec.product.name}")) (lib_symbols)'
        f' (sheet_instances (path "/" (page "1"))) (embedded_fonts no))\n'
    )
    for table in ("fp-lib-table", "sym-lib-table"):
        p = hw / table
        if not p.exists():
            kind = "fp" if table.startswith("fp") else "sym"
            p.write_text(f"({kind}_lib_table\n  (version 7)\n)\n")
    return pro
