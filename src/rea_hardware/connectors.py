"""Which way every connector mates, and a keep-clear mating zone for it inside its KiCad footprint.

Owner feedback, laptop i12 (2026-10-30): eight 2-pin JST PH connectors faced *into* the main board. They passed
`integration.mating`, whose 3D cavity probe took the open back of the PH housing (around the leads) for the mouth,
and 0.5 mm FPC sockets were only ever "unsure" (a warning). The mating direction now comes from the part, not from
guessing at a mesh:

- side-entry wire-to-board and FPC/FFC sockets (JST PH/XH/SH/GH/ZH, Molex PicoBlade, 0.5/1.0 mm FPC): the signal
  pads form one row at the back; the mouth faces the other way (datasheets of those families);
- top-entry (vertical) and board-to-board stacking connectors mate along the board normal;
- a receptacle tagged with a case opening (USB, jack, card) mates through that opening;
- anything else must be declared in the spec (`placement[].mates`, with the datasheet as `mates_source`), or it fails.

Each resolved connector gets a rule area in its footprint (named "MATING"): the mating plug's outline in front of the
mouth, with footprints not allowed. KiCad's own DRC then flags any part placed where the plug has to go
(`items_not_allowed`), the way the owner asked for.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import sexpr as sx

ZONE_NAME = "MATING"  # one name in board and library copies, so KiCad sees them as the same footprint


@dataclass(frozen=True)
class Family:
    name: str
    pattern: str        # matched against footprint name, value and MPN
    entry: str          # side | vertical
    plug_mm: float      # how far the mating plug/cable reaches out from the mouth (plug size only)
    width_extra_mm: float = 1.0  # the plug is this much wider than the pad row


FAMILIES: tuple[Family, ...] = (
    Family("JST PH side-entry", r"S\d+B-PH-SM4|PH-SM4|JST_PH_S\d+B", "side", 6.0),
    Family("JST XH side-entry", r"S\d+B-XH-SM4|XH-SM4|JST_XH_S\d+B", "side", 9.8),
    Family("JST SH side-entry", r"SM\d+B-SRSS|JST_SH_SM\d+B", "side", 4.3),
    Family("JST GH side-entry", r"SM\d+B-GHS|JST_GH_SM\d+B", "side", 4.6),
    Family("JST ZH side-entry", r"S\d+B-ZR-SM4|JST_ZH_S\d+B", "side", 5.5),
    Family("Molex PicoBlade side-entry", r"53261|53398-?\d*R|PicoBlade.*Horizontal", "side", 5.5),
    Family("Hirose DF58 side-entry", r"DF58-\d+P", "side", 3.5),
    Family("FPC/FFC socket", r"FPC|FFC|FH12|FH19|FH34|0\.5K-QX|05[AB]20|AFC\d+", "side", 6.0, 0.6),
    Family("SD/microSD card socket", r"SD-SMD|TF-SMD|MICRO-?SD|SD-106|TF-PUSH|TFCARD|SDCARD", "side", 15.0),
    Family("2.54 mm pin header, vertical", r"HDR-.*-V-|PinHeader.*Vertical|HDR-SMD_\d+P-P2\.54-V", "vertical", 0.0),
    Family("JST PH top-entry", r"B\d+B-PH-K|PH-K|B\d+B-PH-SM4-TB|JST_PH_B\d+B", "vertical", 6.0),
    Family("JST SH top-entry", r"BM\d+B-SRSS|JST_SH_BM\d+B", "vertical", 4.3),
    Family("JST GH top-entry", r"BM\d+B-GHS|JST_GH_BM\d+B", "vertical", 4.6),
    Family("board-to-board stacking", r"DF40|DF12|DF17|BM\d\d|CM5|ComputeModule|Hirose_DF", "vertical", 0.0),
)

DIRS = {"+x": (1.0, 0.0), "-x": (-1.0, 0.0), "+y": (0.0, 1.0), "-y": (0.0, -1.0)}  # board coords, y down


def family_of(text: str) -> Family | None:
    for f in FAMILIES:
        if re.search(f.pattern, text, re.I):
            return f
    return None


def _pads(fp) -> list[tuple[str, float, float, float, float]]:
    out = []
    for p in sx.children(fp, "pad"):
        a, z = sx.child(p, "at"), sx.child(p, "size")
        if a is None or z is None:
            continue
        out.append((str(p[1]), float(a[1]), float(a[2]), float(z[1]), float(z[2])))
    return out


def mouth_local(fp) -> tuple[np.ndarray, float, tuple[float, float]] | None:
    """(mouth unit vector, distance from pad-row centre to the front of the pads, (row half-width, front offset))
    in footprint coordinates, for a side-entry part: the numbered signal pads (the smallest, numbered ones) form a
    row at the back, and the mouth faces away from it, past the larger retention tabs."""
    pads = _pads(fp)
    num = [p for p in pads if p[0].isdigit()]
    if len(num) < 2:
        return None
    amin = min(w * h for _, _, _, w, h in num)
    sig = [p for p in num if p[3] * p[4] <= amin * 1.05]
    if len(sig) < 1 or len(sig) == len(pads):
        return None
    sv = np.mean([[p[1], p[2]] for p in sig], axis=0)
    allp = np.array([[p[1], p[2]] for p in pads])
    centre = (allp.min(axis=0) + allp.max(axis=0)) / 2
    d = centre - sv
    if np.linalg.norm(d) < 0.3:
        return None
    d = d / np.linalg.norm(d)
    along = np.array([-d[1], d[0]])
    proj_d = allp @ d
    proj_a = allp @ along
    half_w = float(np.max(np.abs(proj_a - float(sv @ along)))) + 0.5
    front = float(np.max(proj_d)) + 0.6
    return d, front, (half_w, front)


def board_dir(local: np.ndarray, rot_deg: float) -> np.ndarray:
    """A footprint-local direction in board coordinates (KiCad: y down, rotation counter-clockwise on screen)."""
    r = math.radians(rot_deg)
    x, y = float(local[0]), float(local[1])
    return np.array([x * math.cos(r) + y * math.sin(r), -x * math.sin(r) + y * math.cos(r)])


def local_dir(board: np.ndarray, rot_deg: float) -> np.ndarray:
    return board_dir(board, -rot_deg)


def mating_rect(local_mouth: np.ndarray, front: float, half_w: float, plug: float, extra: float) -> list[tuple]:
    """The plug's outline in front of the mouth, as a polygon in footprint coordinates."""
    d = local_mouth / np.linalg.norm(local_mouth)
    a = np.array([-d[1], d[0]])
    w = half_w + extra / 2
    p0 = d * front
    p1 = d * (front + plug)
    pts = [p0 - a * w, p0 + a * w, p1 + a * w, p1 - a * w]
    return [(round(float(q[0]), 3), round(float(q[1]), 3)) for q in pts]


def zone_sexpr(layer: str, pts: list[tuple], indent: str = "\t\t") -> str:
    xy = " ".join(f"(xy {x} {y})" for x, y in pts)
    return (f"\n{indent}(zone (net 0) (net_name \"\") (layers \"{layer}\") (name \"{ZONE_NAME}\") "
            f"(hatch edge 0.5)\n{indent}\t(connect_pads (clearance 0)) (min_thickness 0.25) "
            f"(filled_areas_thickness no)\n{indent}\t(keepout (tracks allowed) (vias allowed) (pads allowed) "
            f"(copperpour allowed) (footprints not_allowed))\n{indent}\t(fill (thermal_gap 0.5) "
            f"(thermal_bridge_width 0.5))\n{indent}\t(polygon (pts {xy})))\n")


@dataclass
class Mating:
    ref: str
    footprint: str
    family: str
    entry: str               # side | vertical | port
    mouth_board: np.ndarray | None  # 2D board direction (side entry), None for vertical
    zone_local: list[tuple] | None
    source: str              # pads | declared | port-opening
    at: tuple[float, float, float]
    layer: str


def _fp_text(fp) -> tuple[str, str, str, str]:
    ref = val = mpn = ""
    for p in sx.children(fp, "property"):
        if len(p) > 2:
            k = str(p[1])
            if k == "Reference":
                ref = str(p[2])
            elif k == "Value":
                val = str(p[2])
            elif k.upper() in ("MPN", "LCSC PART", "PART"):
                mpn += " " + str(p[2])
    return ref, str(fp[1]), val, mpn


def resolve(fp, declared: dict[str, str] | None = None, port_dirs: dict[str, np.ndarray] | None = None
            ) -> tuple[Mating | None, str | None]:
    """(mating, problem). problem is set when a connector's mating direction cannot be established."""
    ref, name, val, mpn = _fp_text(fp)
    at = sx.child(fp, "at")  # absent in a library footprint (.kicad_mod): footprint frame
    x, y = (float(at[1]), float(at[2])) if at is not None else (0.0, 0.0)
    rot = float(at[3]) if at is not None and len(at) > 3 else 0.0
    layer = str(sx.value(sx.child(fp, "layer"), 1, "F.Cu"))
    fam = family_of(f"{name} {val} {mpn}")
    declared = declared or {}
    port_dirs = port_dirs or {}
    if ref in port_dirs:
        d = np.asarray(port_dirs[ref], float)
        return Mating(ref, name, fam.name if fam else "receptacle", "port", d, None, "port-opening", (x, y, rot),
                      layer), None
    if ref in declared:
        mv = declared[ref]
        if mv in ("up", "down"):
            return Mating(ref, name, fam.name if fam else "declared", "vertical", None, None, "declared", (x, y, rot),
                          layer), None
        d = np.array(DIRS[mv])
        ml = local_dir(d, rot)
        geo = mouth_local(fp)
        front, half_w = (geo[1], geo[2][0]) if geo else (2.0, 3.0)
        plug = fam.plug_mm if fam else 6.0
        return Mating(ref, name, fam.name if fam else "declared", "side", d,
                      mating_rect(ml, front, half_w, plug, fam.width_extra_mm if fam else 1.0), "declared",
                      (x, y, rot), layer), None
    if fam is None:
        return None, None
    if fam.entry == "vertical":
        return Mating(ref, name, fam.name, "vertical", None, None, "family", (x, y, rot), layer), None
    geo = mouth_local(fp)
    if geo is None:
        return None, (f"{ref} ({name}) is a {fam.name} connector but its pads do not show which way it mates: "
                      "declare `mates` (+x/-x/+y/-y/up/down, board coords) with `mates_source` (datasheet) in its "
                      "placement")
    ml, front, (half_w, _) = geo
    return Mating(ref, name, fam.name, "side", board_dir(ml, rot),
                  mating_rect(ml, front, half_w, fam.plug_mm, fam.width_extra_mm), "pads", (x, y, rot), layer), None


def _matching_paren(s: str, start: int) -> int:
    depth = 0
    for j in range(start, len(s)):
        if s[j] == "(":
            depth += 1
        elif s[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    raise ValueError("unbalanced s-expression")


def _strip_zones(block: str) -> str:
    """Remove existing MATING_ zones from a footprint block."""
    while True:
        i = block.find(f'(name "{ZONE_NAME}"')
        if i < 0:
            return block
        z = block.rfind("(zone", 0, i)
        e = _matching_paren(block, z)
        block = block[:z].rstrip(" \t") + block[e + 1:]


def write_zones(pcb: Path, matings: list[Mating], libs: list[Path] | None = None) -> int:
    """Put each mating zone into its footprint on the board (replacing any old one) and into the project's library
    copy of that footprint (so KiCad does not report the board footprint as differing from its library)."""
    s = pcb.read_text()
    n = 0
    by_ref = {m.ref: m for m in matings if m.zone_local}
    out, pos = [], 0
    for mt in re.finditer(r"\(footprint \"", s):
        st = mt.start()
        if st < pos:
            continue
        en = _matching_paren(s, st)
        block = s[st:en + 1]
        m = re.search(r'\(property "Reference" "([^"]+)"', block)
        ref = m.group(1) if m else ""
        mg = by_ref.get(ref)
        new = _strip_zones(block)
        if mg is not None:
            body = new[:-1].rstrip()
            # KiCad stores footprint rule areas in board coordinates on a PCB.
            # Keep the library polygon local even when multiple instances share it.
            x, y, rotation = mg.at
            corners = [tuple(round(float(v), 6) for v in board_dir(pt, rotation) + (x, y))
                       for pt in mg.zone_local]
            new = body + zone_sexpr(mg.layer, corners) + "\t)"
            n += 1
        out.append(s[pos:st])
        out.append(new)
        pos = en + 1
    out.append(s[pos:])
    pcb.write_text("".join(out))
    # library copies: one zone per footprint name (same local geometry for every instance of that footprint)
    for lib in libs or []:
        for mg in by_ref.values():
            libname = mg.footprint.split(":", 1)[-1]
            f = lib / f"{libname}.kicad_mod"
            if not f.exists():
                continue
            t = _strip_zones(f.read_text())
            end = t.rstrip().rfind(")")
            t = t[:end].rstrip() + zone_sexpr(mg.layer, mg.zone_local, "\t") + ")\n"
            f.write_text(t)
    return n


def add_zone_to_mod(mod: Path) -> bool:
    """Give a library footprint its mating zone, when its family and pads say which way it mates."""
    m, _ = resolve(sx.load(mod))
    if m is None or not m.zone_local:
        return False
    t = _strip_zones(mod.read_text())
    end = t.rstrip().rfind(")")
    mod.write_text(t[:end].rstrip() + zone_sexpr(m.layer, m.zone_local, "\t") + ")\n")
    return True
