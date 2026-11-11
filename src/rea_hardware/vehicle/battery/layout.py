"""Pack layout in the phase-1 frame floor bay: cells, holders, busbars, fuse tabs, switchgear, enclosure, mounts.

Concept (why it looks like this):
- The floor bay between the floor trusses is ~360 mm long between the pack cross tubes' ends and the front gussets,
  <= ~227 mm wide at the lower chords / front gussets and ~107 mm tall between the pack cross tubes (z 216) and
  the upper cross tubes (z 337). 224 upright 21700 cells need ~3 layers of 78 or 2 layers of ~150 at 22 mm
  pitch: neither fits. Cells lying across the vehicle (axis y) fit: three 70 mm cell lengths fill the width, and a
  5-row hex stack (99 mm) fills the height.
- Each y-slab of cells is one FS accumulator segment (FS-Rules 2026 EV 5.3.2: <= 120 V, <= 6 MJ, <= 12 kg), split
  6S / 5S / 5S: slab A (left) holds groups 1-6, slab B (centre) 7-11, slab C (right) 12-16. The 6S segment is
  6 x 14 x 4.2 V x 4.5 Ah = 5.72 MJ (EV 5.1.2 energy definition) and 5.7 kg of cells.
- 5 hex rows of 16/15 give 78 positions per slab. Slab A needs 84: 8 more cells sit in a 6th row under a raised
  lid section ("hump") between the upper cross tubes, where the floorboard is 16 mm above the lid. Slabs B and C
  keep spare positions in their top row at both ends: that channel (plus the hump over B / C) carries the three
  front-end segment cables to the HV bay at the rear.
- The top row of slabs A and C is cut back under the front upper-cross gussets (G-fu-upper_cross_front), and the
  enclosure has a matching notch.
- Switchgear (2 AIRs, fuse, precharge, shunt, BMS, maintenance plugs, HV connectors) lives in an "HV bay" box
  behind the cell tub, between the pivot gussets, with a tower above the pivot node that carries the tool-free
  maintenance plugs and the HV connectors (service access from under the seat).

All numbers are mm, vehicle axes (x forward from the rear contact patch, y left, z up).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cache

import numpy as np

from . import components as K

# ------------------------------------------------------------------------------------------------ parameters
P = {
    # cell stack
    "pitch": 22.2,          # hex pitch: cell max 21.55 (21.40 + 0.15) + 0.65 holder rib (min moulded web ~0.6)
    "rows": 5,              # hex rows in the main stack (even rows 16 cells, odd rows 15)
    "row_len": 16,
    "cell_len": 70.45,      # cell max 70.15 + 0.3: cap proud of the holder face for the welded tab
    # z stack (bottom up)
    "floor_z": 222.0,       # enclosure bottom: 6.2 mm above the rear pack-cross tube top (215.8)
    "floor_t": 4.0,         # 5052 sheet; FS EV 5.5.5 wants >= 3.2 mm aluminium for the TSAC bottom; JLCCNC
                            #   sheet thicknesses 3.0 / 4.0 -> 4.0
    "pad": 0.8,             # compressed gap pad (1.0 mm nominal) between the bottom row and the floor
    "rim": 1.0,             # holder rim above the top row
    "flange_t": 2.5,        # tub wall top bent outward (lid seal flange)
    "gasket": 1.5,          # compressed lid gasket (closed-cell silicone sponge, 2.5 mm free, 40 % compression)
    "lid_t": 2.5,           # FS EV 5.5.5 >= 2.3 mm aluminium for walls and lids; JLCCNC 2.5
    "flange_w": 6.0,        # outward flange width (|y| up to 119.3 at the lid; inward in the notch)
    # y stack
    "wall_t": 2.5,
    "side_pad": 1.0,        # electrically insulating thermal pad between the outer busbars and the side wall
    "plate_t": 0.5,         # nickel-plated copper (C11000) group plate
    "tab_t": 0.2,           # pure nickel (Ni201) fuse tab, resistance-welded to the cell
    "seg_wall": 1.0,        # FR-4 (UL 94 V-0) segment wall, FS EV 5.5.7 / 5.4.6
    "seg_gap": 0.5,         # air each side of the segment wall
    # x stack
    "x_front": 911.9,       # enclosure front face: 5.7 mm from the front gussets G-fl-lower_chord
    "holder_border": 1.5,
    "x_clear": 0.5,
    # hump (raised lid between the upper cross tubes, over the gussets' x range)
    "hump_x": (615.0, 820.5),
    # notch under the front upper-cross gussets
    "notch_x": (843.5, 880.0), "notch_y": 100.0, "notch_z": 310.0,
    # HV bay behind the tub (between the pivot-node gussets), tower above the pivot node
    "hv_x0": 465.0, "hv_y": 100.0, "hv_floor_z": 232.0, "hv_tower_x1": 518.0, "hv_tower_top": 390.0,
    # clearance policy
    "clear_static": 5.0,    # static clearance to any frame tube / gusset (stated margin, mm)
    "crush_margin": 10.0,   # pack lowest point above the bottom of the floor tubes (mm)
    "pack_mass_for_travel": 23.0,  # kg, iteration value for the mount travel (results.json has the CAD mass)
    "mount_k": 3.0e5,       # N/m per mount (frame_p1.yaml bush_k)
    "mounts": [(820.0, 100.0, 190.0), (820.0, -100.0, 190.0), (560.0, 100.0, 203.125), (560.0, -100.0, 203.125)],
    "mount_tube_r": 12.7,   # pack_cross OD 25.4
    "mount_rubber_d": 22.0, "mount_rubber_h": 6.2,
}

N_SERIES, N_PARALLEL = 16, 14
SEGMENTS = {"A": [1, 2, 3, 4, 5, 6], "B": [7, 8, 9, 10, 11], "C": [12, 13, 14, 15, 16]}
SLAB_ORDER = ("A", "B", "C")            # +y (left) to -y (right)
SERIES_DIR = {"A": -1, "B": +1, "C": -1}  # A runs front->rear (x decreasing), B rear->front, C front->rear


@dataclass
class Box:
    name: str
    lo: tuple
    hi: tuple
    group: str               # enclosure / holder / busbar / switchgear / bms / mount / cable / connector
    material: str
    note: str = ""
    explode: tuple = (0.0, 0.0, 0.0)

    @property
    def size(self):
        return np.asarray(self.hi, float) - np.asarray(self.lo, float)


@dataclass
class Layout:
    p: dict
    cells: np.ndarray                    # (N, 3) cell centres
    slab: np.ndarray                     # slab letter per cell
    row: np.ndarray
    group: np.ndarray                    # series group 1..16
    plus_y: np.ndarray                   # +1: positive cap at +y, -1 at -y
    slab_y: dict                         # slab -> (y_min, y_max) of the cell lengths
    spares: dict                         # slab -> list of (x, z) unused positions
    boxes: list = field(default_factory=list)
    plates: list = field(default_factory=list)   # busbar plates: dict(slab, face_y, groups, cells idx, net)
    cables: list = field(default_factory=list)   # dict(name, pts, area_mm2, net)
    info: dict = field(default_factory=dict)

    def box(self, name: str) -> Box:
        return next(b for b in self.boxes if b.name == name)

    def boxes_in(self, group: str) -> list:
        return [b for b in self.boxes if b.group == group]


# ------------------------------------------------------------------------------------------------ geometry
def z_levels(p=P) -> dict:
    r = p["pitch"] * 0.5
    dz = p["pitch"] * math.sqrt(3) / 2
    z_cell_bot = p["floor_z"] + p["floor_t"] + p["pad"]
    z0 = z_cell_bot + K.CELL["d_mm"] / 2 + 0.075        # bottom row centre (max-diameter cell on the pad)
    rows = [z0 + k * dz for k in range(p["rows"] + 1)]  # last entry is the hump row
    r_max = (K.CELL["d_mm"] + K.CELL["d_tol_mm"]) / 2
    z_top_main = rows[p["rows"] - 1] + r_max + p["rim"]  # holder rim above the top main row
    z_flange0 = z_top_main - p["flange_t"]               # flange: wall top bent outward, top face = z_top_main
    z_lid0 = z_top_main + p["gasket"]
    z_lid1 = z_lid0 + p["lid_t"]
    z_hump_in = rows[p["rows"]] + r_max + p["rim"]
    return {"z_cell_bot": z_cell_bot, "rows": rows, "dz": dz, "r": r, "r_max": r_max, "z_top_main": z_top_main,
            "z_flange0": z_flange0, "z_lid0": z_lid0, "z_lid1": z_lid1, "z_hump_in": z_hump_in,
            "z_hump_top": z_hump_in + p["lid_t"]}


def y_stack(p=P) -> dict:
    outer = p["wall_t"] + p["side_pad"] + p["plate_t"] + p["tab_t"]
    inter = 2 * (p["plate_t"] + p["tab_t"]) + p["seg_wall"] + 2 * p["seg_gap"]
    half = (2 * outer + 3 * p["cell_len"] + 2 * inter) / 2
    y = half - outer
    slabs = {}
    for s in SLAB_ORDER:
        slabs[s] = (y - p["cell_len"], y)
        y -= p["cell_len"] + inter
    return {"half": half, "outer": outer, "inter": inter, "slabs": slabs}


def x_stack(p=P) -> dict:
    x1 = p["x_front"]
    cell_x1 = x1 - p["wall_t"] - p["x_clear"] - p["holder_border"]
    cell_x0 = cell_x1 - p["row_len"] * p["pitch"]
    x0 = cell_x0 - p["holder_border"] - p["x_clear"] - p["wall_t"]
    return {"x0": x0, "x1": x1, "cell_x0": cell_x0, "cell_x1": cell_x1}


def _positions(p=P) -> list:
    """(x, z, row) of the hex lattice in one slab, rows 0..rows-1 plus the hump row (index rows)."""
    zs = z_levels(p)
    xs = x_stack(p)
    pit = p["pitch"]
    out = []
    for k in range(p["rows"] + 1):
        if k % 2 == 0:
            xc = [xs["cell_x0"] + pit / 2 + i * pit for i in range(p["row_len"])]
        else:
            xc = [xs["cell_x0"] + pit + i * pit for i in range(p["row_len"] - 1)]
        if k == p["rows"]:  # hump row: only inside the hump's interior
            h0 = p["hump_x"][0] + p["wall_t"] + p["holder_border"]
            h1 = p["hump_x"][1] - p["wall_t"] - p["holder_border"]
            xc = [x for x in xc if x - pit / 2 >= h0 and x + pit / 2 <= h1]
        out += [(x, zs["rows"][k], k) for x in xc]
    return out


def _in_notch(x, z, r, p=P) -> bool:
    n0, n1 = p["notch_x"]
    return (x + r > n0 - p["wall_t"]) and (x - r < n1 + p["wall_t"]) and (z + r > p["notch_z"] - p["wall_t"])


def build(p=P) -> Layout:
    zs, ys, xs = z_levels(p), y_stack(p), x_stack(p)
    top = p["rows"] - 1
    hump_row = p["rows"]
    cells, slab_of, rows_of, spares = [], [], [], {}
    for s in SLAB_ORDER:
        pos = _positions(p)
        need = N_PARALLEL * len(SEGMENTS[s])
        main = [q for q in pos if q[2] < hump_row]
        hump = [q for q in pos if q[2] == hump_row]
        # outer slabs lose the top-row cells under the notch
        if s in ("A", "C"):
            dropped = [q for q in main if q[2] == top and _in_notch(q[0], q[1], zs["r_max"], p)]
            main = [q for q in main if q not in dropped]
        else:
            dropped = []
        if len(main) >= need:
            # slabs B / C: spares in the top row, first at the two ends (cable channel), then next to them
            hx0 = p["hump_x"][0] + p["wall_t"]
            hx1 = p["hump_x"][1] - p["wall_t"]
            toprow = sorted([q for q in main if q[2] == top],
                            key=lambda q: 0 if (q[0] - p["pitch"] / 2 < hx0 or q[0] + p["pitch"] / 2 > hx1) else 1)
            n_spare = len(main) - need
            sp = toprow[:n_spare]
            used = [q for q in main if q not in sp]
            spares[s] = [(q[0], q[1]) for q in sp + dropped]
        else:
            extra = need - len(main)
            if extra > len(hump):
                raise ValueError(f"slab {s}: needs {extra} hump cells, only {len(hump)} positions")
            hump = sorted(hump, key=lambda q: abs(q[0] - 0.5 * sum(p["hump_x"])))[:extra]
            used = main + hump
            spares[s] = [(q[0], q[1]) for q in dropped]
        yc = 0.5 * sum(ys["slabs"][s])
        for x, z, k in used:
            cells.append((x, yc, z))
            slab_of.append(s)
            rows_of.append(k)
    cells = np.array(cells)
    slab_of = np.array(slab_of)
    rows_of = np.array(rows_of)
    group = np.zeros(len(cells), int)
    plus_y = np.zeros(len(cells), int)
    for s in SLAB_ORDER:
        idx = np.where(slab_of == s)[0]
        # bands along the series direction: sort by x (front first if dir -1), ties by z
        if SERIES_DIR[s] < 0:
            order = idx[np.lexsort((cells[idx, 2], -cells[idx, 0]))]   # front (large x) first
        else:
            order = idx[np.lexsort((cells[idx, 2], cells[idx, 0]))]    # rear first
        for j, g in enumerate(SEGMENTS[s]):
            sel = order[j * N_PARALLEL:(j + 1) * N_PARALLEL]
            group[sel] = g
            plus_y[sel] = 1 if g % 2 == 1 else -1
    L = Layout(p=p, cells=cells, slab=slab_of, row=rows_of, group=group, plus_y=plus_y, slab_y=ys["slabs"],
               spares=spares)
    L.info.update({"z": zs, "y": ys, "x": xs})
    _plates(L)
    _enclosure(L)
    _holders(L)
    _switchgear(L)
    _cables(L)
    _mounts(L)
    return L


# ------------------------------------------------------------------------------------------------ busbars
def _face_y(L: Layout, s: str, sign: int) -> float:
    y0, y1 = L.slab_y[s]
    return y1 if sign > 0 else y0


def _plates(L: Layout):
    """Group plates on each slab face. On face F of a slab, group g's positive cap and group g+1's negative cap are
    joined (series link) when both are in the same slab; single-group plates are the segment terminals."""
    for s in SLAB_ORDER:
        gs = SEGMENTS[s]
        for sign in (1, -1):
            covered = set()
            for g in gs:
                if g in covered:
                    continue
                pos_here = (1 if g % 2 == 1 else -1) == sign  # g's + cap on this face
                if pos_here and g + 1 in gs:
                    members = [g, g + 1]
                    net = f"link {g}+/{g + 1}-"
                elif pos_here:
                    members = [g]
                    net = f"G{g}+ (segment {s} +)" if g != N_SERIES else "PACK+ (G16+)"
                else:
                    if g - 1 in gs:
                        continue  # covered by the plate of g-1
                    members = [g]
                    net = f"G{g}- (segment {s} -)" if g != 1 else "PACK- (G1-)"
                covered.update(members)
                idx = np.where(np.isin(L.group, members) & (L.slab == s))[0]
                L.plates.append({"slab": s, "face_sign": sign, "y": _face_y(L, s, sign), "groups": members,
                                 "cells": idx, "net": net})


# ------------------------------------------------------------------------------------------------ enclosure
def enclosure_outer(L: Layout) -> list:
    """Outer envelope of the closed pack as boxes (tub, flange+lid, hump, HV bay, tower), notch applied."""
    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    h = y["half"]
    fw = h + p["flange_w"]
    n0, n1 = p["notch_x"]
    out = [
        Box("tub_rear", (x["x0"], -h, p["floor_z"]), (n0, h, z["z_top_main"]), "enclosure", "al5052"),
        Box("tub_notch_low", (n0, -h, p["floor_z"]), (n1, h, p["notch_z"]), "enclosure", "al5052"),
        Box("tub_notch_mid", (n0, -p["notch_y"], p["notch_z"]), (n1, p["notch_y"], z["z_top_main"]), "enclosure",
            "al5052"),
        Box("tub_front", (n1, -h, p["floor_z"]), (x["x1"], h, z["z_top_main"]), "enclosure", "al5052"),
        Box("lid_rear", (x["x0"], -fw, z["z_flange0"]), (n0, fw, z["z_lid1"]), "enclosure", "al5052"),
        Box("lid_notch", (n0, -p["notch_y"], z["z_flange0"]), (n1, p["notch_y"], z["z_lid1"]), "enclosure", "al5052",
            note="inward flange in the notch (the notched top-row cells are absent)"),
        Box("lid_front", (n1, -fw, z["z_flange0"]), (x["x1"], fw, z["z_lid1"]), "enclosure", "al5052"),
        Box("hump", (p["hump_x"][0], -h, z["z_lid1"] - 1.0), (p["hump_x"][1], h, z["z_hump_top"]), "enclosure",
            "al5052"),
        Box("hv_bay", (p["hv_x0"], -p["hv_y"], p["hv_floor_z"]), (x["x0"], p["hv_y"], z["z_lid1"]), "enclosure",
            "al5052"),
        Box("hv_tower", (p["hv_x0"], -p["hv_y"], z["z_lid1"]), (p["hv_tower_x1"], p["hv_y"], p["hv_tower_top"]),
            "enclosure", "al5052"),
    ]
    return out


def _enclosure(L: Layout):
    for b in enclosure_outer(L):
        b.explode = {"lid_rear": (0, 0, 180), "lid_notch": (0, 0, 180), "lid_front": (0, 0, 180),
                     "hump": (0, 0, 180), "hv_tower": (-120, 0, 120), "hv_bay": (-120, 0, 0)}.get(b.name, (0, 0, 0))
        L.boxes.append(b)


def _notch_split(lo, hi, p=P) -> list:
    """Split a box that reaches into the enclosure notch (|y| > notch_y, z > notch_z, x in notch_x) into boxes that
    stay outside it (the notch is applied with the enclosure wall thickness around it)."""
    n0, n1 = p["notch_x"][0] - p["wall_t"], p["notch_x"][1] + p["wall_t"]
    zn = p["notch_z"] - p["wall_t"]
    yn = p["notch_y"] - p["wall_t"]
    lo, hi = list(lo), list(hi)
    if hi[0] <= n0 or lo[0] >= n1 or hi[2] <= zn or (lo[1] >= -yn and hi[1] <= yn):
        return [(tuple(lo), tuple(hi))]
    out = []
    if lo[0] < n0:
        out.append((tuple(lo), (n0, hi[1], hi[2])))
    out.append(((max(lo[0], n0), lo[1], lo[2]), (min(hi[0], n1), hi[1], zn)))
    ylo, yhi = max(lo[1], -yn), min(hi[1], yn)
    if yhi > ylo:
        out.append(((max(lo[0], n0), ylo, zn), (min(hi[0], n1), yhi, hi[2])))
    if hi[0] > n1:
        out.append(((n1, lo[1], lo[2]), tuple(hi)))
    return out


def _holders(L: Layout):
    """Two holder plates per slab (one at each cell end), 10 mm deep, FR polymer; plus a hump holder for slab A."""
    p, z = L.p, L.info["z"]
    xs = L.info["x"]
    depth = 10.0
    for s in SLAB_ORDER:
        y0, y1 = L.slab_y[s]
        idx = L.slab == s
        main = idx & (L.row < p["rows"])
        zmax = z["z_top_main"]
        for tag, (ya, yb) in (("+y", (y1 - depth, y1 - 0.3)), ("-y", (y0 + 0.3, y0 + depth))):
            for k, (lo, hi) in enumerate(_notch_split((xs["cell_x0"] - p["holder_border"], ya, z["z_cell_bot"]),
                                                      (xs["cell_x1"] + p["holder_border"], yb, zmax), p)):
                L.boxes.append(Box(f"holder_{s}{tag}" + (f"_{k}" if k else ""), lo, hi, "holder", "pc_fr",
                                   note=f"{int(main.sum())} cell pockets" if not k else "notch step"))
        hump = idx & (L.row == p["rows"])
        if hump.any():
            xh = L.cells[hump, 0]
            for tag, (ya, yb) in (("+y", (y1 - depth, y1 - 0.3)), ("-y", (y0 + 0.3, y0 + depth))):
                L.boxes.append(Box(f"holder_{s}_hump{tag}", (xh.min() - p["pitch"] / 2 - 1.0, ya, zmax - 1.0),
                                   (xh.max() + p["pitch"] / 2 + 1.0, yb, z["z_hump_in"]), "holder", "pc_fr"))
    # segment walls (FR-4) between slabs, full height up to the lid (FS EV 5.5.7)
    ys = L.info["y"]
    for a, b in (("A", "B"), ("B", "C")):
        yw = 0.5 * (L.slab_y[a][0] + L.slab_y[b][1])
        L.boxes.append(Box(f"segment_wall_{a}{b}", (xs["cell_x0"] - p["holder_border"], yw - p["seg_wall"] / 2,
                                                    p["floor_z"] + p["floor_t"]),
                           (xs["cell_x1"] + p["holder_border"], yw + p["seg_wall"] / 2, z["z_lid0"] - 0.2),
                           "holder", "fr4", note="FS EV 5.5.7 / 5.4.6 segment barrier"))
    _ = ys
    # barrier between the cells and the HV bay (FS EV 5.5.13), on the tub rear wall
    x0 = L.info["x"]["x0"]
    L.boxes.append(Box("hv_barrier_fr4", (x0 - 1.5, -p["hv_y"] + p["wall_t"], p["hv_floor_z"] + p["floor_t"]),
                       (x0, p["hv_y"] - p["wall_t"], z["z_top_main"]), "holder", "fr4",
                       note="FS EV 5.5.13: AIRs and fuse separated from the cells by FR insulation", explode=(-120, 0, 0)))


def _switchgear(L: Layout):
    p, z = L.p, L.info["z"]
    x0 = L.info["x"]["x0"]
    xa = p["hv_x0"] + p["wall_t"]
    zf = p["hv_floor_z"] + p["floor_t"]
    ex = (-120, 0, 0)
    air = K.AIR["envelope_mm"]
    for nm, yc in (("AIR+", 55.0), ("AIR-", -55.0)):
        L.boxes.append(Box(nm, (xa + 1.0, yc - air[1] / 2, zf), (xa + 1.0 + air[0], yc + air[1] / 2, zf + air[2]),
                           "switchgear", "contactor", note=K.AIR["name"], explode=ex))
    fu = K.FUSE["envelope_mm"]
    xf = xa + 1.0 + 24.0
    L.boxes.append(Box("main_fuse", (xf - fu[1] / 2, -fu[0] / 2, zf + air[2] + 4.0),
                       (xf + fu[1] / 2, fu[0] / 2, zf + air[2] + 4.0 + fu[2]), "switchgear", "fuse",
                       note=K.FUSE["name"], explode=(-120, 0, 60)))
    zt = zf + air[2] + 4.0 + fu[2] + 4.0
    pr = K.PRECHARGE_RELAY["envelope_mm"]
    L.boxes.append(Box("precharge_relay", (xa + 3.0, 20.0, zt), (xa + 3.0 + pr[0], 20.0 + pr[1], zt + pr[2]),
                       "switchgear", "relay", note=K.PRECHARGE_RELAY["name"], explode=(-120, 0, 90)))
    rr = K.PRECHARGE_RESISTOR["envelope_mm"]
    L.boxes.append(Box("precharge_resistor", (xa + 3.0, -20.0 - rr[0], zt), (xa + 3.0 + rr[1], -20.0, zt + rr[2]),
                       "switchgear", "resistor", note=K.PRECHARGE_RESISTOR["name"], explode=(-120, 0, 90)))
    sh = K.SHUNT["envelope_mm"]
    xs_ = xa + 1.0 + air[0] + 3.0
    L.boxes.append(Box("shunt", (xs_, -95.0, zf), (xs_ + sh[2], -95.0 + sh[0], zf + sh[1]), "switchgear", "shunt",
                       note=K.SHUNT["name"], explode=ex))
    # BMS: vertical board on the rear face of the cell barrier
    bw, bh = 185.0, 82.0
    L.boxes.append(Box("bms_board", (x0 - 1.5 - 14.0, -bw / 2, zf + 4.0), (x0 - 1.5 - 2.0, bw / 2, zf + 4.0 + bh),
                       "bms", "pcb", note=K.BMS["name"] + f"; board {bw:.0f} x {bh:.0f} mm, parts <= 12 mm",
                       explode=(-120, 0, 0)))
    # tower lid items: two maintenance plugs (receptacles through the tower lid), HV connectors on the tower rear
    ms = K.MSD["envelope_mm"]
    for nm, yc in (("MSD1", 45.0), ("MSD2", -45.0)):
        L.boxes.append(Box(nm, (xa + 2.0, yc - ms[1] / 2, p["hv_tower_top"] - 20.0),
                           (xa + 2.0 + ms[0], yc + ms[1] / 2, p["hv_tower_top"] + ms[2]), "connector", "msd",
                           note=K.MSD["name"], explode=(-120, 0, 200)))
    hv = K.HV_CONNECTOR["envelope_mm"]
    for nm, yc in (("HV_TS+", 22.0), ("HV_TS-", -22.0)):
        zc = 0.5 * (z["z_lid1"] + p["hv_tower_top"]) - 8.0
        L.boxes.append(Box(nm, (p["hv_x0"] - hv[0], yc - hv[1] / 2, zc - hv[2] / 2),
                           (p["hv_x0"] + 6.0, yc + hv[1] / 2, zc + hv[2] / 2), "connector", "connector",
                           note=K.HV_CONNECTOR["name"], explode=(-200, 0, 120)))
    L.boxes.append(Box("LV_connector", (p["hv_x0"] - 25.0, 60.0 - 13.0, 340.0), (p["hv_x0"] + 6.0, 60.0 + 13.0, 362.0),
                       "connector", "connector", note="Deutsch DT 12-pin class (IP67/68): 12 V, CAN, SDC, TSAL, "
                                                      "HVIL, AIR coils", explode=(-200, 0, 120)))
    L.boxes.append(Box("vent", (p["hv_tower_x1"] - 22.0, -80.0, p["hv_tower_top"]),
                       (p["hv_tower_x1"] - 8.0, -66.0, p["hv_tower_top"] + 10.0), "connector", "vent",
                       note=K.VENT["name"], explode=(-120, 0, 200)))


def _cables(L: Layout):
    """Front-end segment terminals -> HV bay through the spare top-row channel and the hump (25 mm2 silicone)."""
    p, z = L.p, L.info["z"]
    x0 = L.info["x"]["x0"]
    zt = z["rows"][p["rows"] - 1]
    zh = 0.5 * (z["z_top_main"] + z["z_hump_in"])
    xh0, xh1 = p["hump_x"]
    for k, pl in enumerate([q for q in L.plates if len(q["groups"]) == 1]):
        xs = L.cells[pl["cells"], 0]
        front = xs.mean() > 0.5 * (L.info["x"]["cell_x0"] + L.info["x"]["cell_x1"])
        y_lane = -20.0 - 18.0 * k
        if front:
            pts = [(xs.max(), pl["y"], zt), (xh1 + 20.0, y_lane, zt), (xh1 - 20.0, y_lane, zh),
                   (xh0 + 20.0, y_lane, zh), (xh0 - 20.0, y_lane, zt), (x0 - 20.0, y_lane, zt)]
            name = f"cable_{pl['net'].split()[0]}"
        else:
            pts = [(xs.min(), pl["y"], zt), (x0 - 20.0, pl["y"] * 0.6, zt)]
            name = f"lead_{pl['net'].split()[0]}"
        L.cables.append({"name": name, "net": pl["net"], "pts": np.array(pts), "area_mm2": 25.0,
                         "length_mm": float(np.sum(np.linalg.norm(np.diff(np.array(pts), axis=0), axis=1)))})


def _mounts(L: Layout):
    p = L.p
    r = p["mount_rubber_d"] / 2
    for i, (mx, my, mz) in enumerate(p["mounts"]):
        top = mz + p["mount_tube_r"]
        spacer = p["floor_z"] - p["mount_rubber_h"] - top
        if spacer > 0.05:
            L.boxes.append(Box(f"mount{i}_spacer", (mx - r, my - r, top), (mx + r, my + r, top + spacer), "mount",
                               "al6061", note="aluminium spacer on the front pack-cross boss", explode=(0, 0, -60)))
        L.boxes.append(Box(f"mount{i}_rubber", (mx - r, my - r, p["floor_z"] - p["mount_rubber_h"]),
                           (mx + r, my + r, p["floor_z"]), "mount", "rubber", note=K.RUBBER_MOUNT["name"],
                           explode=(0, 0, -60)))


# ------------------------------------------------------------------------------------------------ frame obstacles
@cache
def frame_obstacles(step: float = 1.0, frame_yaml: str | None = None) -> tuple:
    """Sampled frame geometry: (points (N, 3) mm, radius (N,) mm, names list). Tubes of every frame member and the
    swingarm (the arm sits on the pivot axis), and every gusset plate (points over the plate, radius t/2).
    ``frame_yaml``: frame definition (default: the rev-4 truss frame_p1.yaml this layout was drawn in)."""
    from ..structure import fab
    from ..structure import frame as FR
    from ..structure import run_phase1 as R
    from ..structure.render import member_chains

    spec = R.load(R.Path(frame_yaml) if frame_yaml else R.Path(R.__file__).parent / "frame_p1.yaml")
    veh = FR.build_vehicle(spec, occupants=())
    m = veh.model
    pts, rad, names = [], [], []
    members = [k for k, v in veh.member_meta.items() if v["frame"] or v["group"] == "swingarm"]
    for name, (ch, e) in member_chains(veh, members).items():
        X = m.nodes[ch] * 1e3
        r = m.elements[e[0]].sec.outer_radius * 1e3
        for a, b in zip(X[:-1], X[1:], strict=True):
            n = max(2, int(np.linalg.norm(b - a) / step) + 1)
            t = np.linspace(0, 1, n)[:, None]
            pts.append(a + t * (b - a))
            rad += [r] * n
            names += [name] * n
    for pl in fab.gusset_plates(veh):
        o = np.array(pl["outline_mm"])
        for i in range(1, len(o) - 1):
            A, B, C = o[0], o[i], o[i + 1]
            n = int(max(np.linalg.norm(B - A), np.linalg.norm(C - A)) / (2 * step)) + 2
            uu, vv = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
            msk = uu + vv <= 1.0
            q = A + uu[msk][:, None] * (B - A) + vv[msk][:, None] * (C - A)
            pts.append(q)
            rad += [pl["t_mm"] / 2] * len(q)
            names += [pl["id"]] * len(q)
    return np.vstack(pts), np.array(rad), tuple(names)


def box_clearance(lo, hi, obstacles=None) -> tuple[float, str, list]:
    """Minimum surface clearance (mm) between an axis-aligned box and the frame, the obstacle name and the point."""
    P_, r, names = obstacles or frame_obstacles()
    lo = np.asarray(lo, float)
    hi = np.asarray(hi, float)
    d = np.maximum(np.maximum(lo - P_, P_ - hi), 0.0)
    dist = np.linalg.norm(d, axis=1) - r
    i = int(np.argmin(dist))
    return float(dist[i]), names[i], P_[i].round(1).tolist()


def mount_travel_mm(mass_kg: float, g_vert: float = 3.0, p=P) -> float:
    """Extra vertical deflection of the four rubber mounts in the S11 3 g vertical case (beyond the 1 g sag)."""
    return (g_vert - 1.0) * 9.81 * mass_kg / (4 * p["mount_k"]) * 1e3


def clearance_report(L: Layout, mass_kg: float | None = None) -> dict:
    """Every pack box and every cell (as its bounding box) against every frame tube and gusset."""
    obs = frame_obstacles()
    m = mass_kg or L.p["pack_mass_for_travel"]
    travel = mount_travel_mm(m) + 9.81 * m / (4 * L.p["mount_k"]) * 1e3  # 1 g sag + 3 g bump
    need = L.p["clear_static"] + travel
    rows = []
    for b in L.boxes:
        if b.group == "mount":
            continue  # the mounts sit on the tubes by design
        c, nm, pt = box_clearance(b.lo, b.hi, obs)
        rows.append({"item": b.name, "group": b.group, "clearance_mm": round(c, 2), "nearest": nm, "at": pt,
                     "ok": c >= need})
    r = L.info["z"]["r_max"]
    worst = (1e9, "", [])
    for i, (x, _y, z) in enumerate(L.cells):
        y0, y1 = L.slab_y[L.slab[i]]
        c = box_clearance((x - r, y0, z - r), (x + r, y1, z + r), obs)
        if c[0] < worst[0]:
            worst = (c[0], c[1], c[2], i)
    rows.append({"item": f"cells (worst: cell {worst[3]})", "group": "cells", "clearance_mm": round(worst[0], 2),
                 "nearest": worst[1], "at": worst[2], "ok": worst[0] >= need})
    # crush margin: pack lowest point vs the bottom of the floor tubes
    lowest = min(b.lo[2] for b in L.boxes if b.group != "mount")
    floor_tube_bottom = 190.0 - 12.7
    return {"required_mm": round(need, 2), "static_mm": L.p["clear_static"], "mount_travel_mm": round(travel, 2),
            "rows": rows, "min_clearance_mm": min(r_["clearance_mm"] for r_ in rows),
            "all_ok": all(r_["ok"] for r_ in rows),
            "pack_lowest_z_mm": lowest, "floor_tube_bottom_z_mm": floor_tube_bottom,
            "crush_margin_mm": round(lowest - floor_tube_bottom, 1), "crush_required_mm": L.p["crush_margin"],
            "crush_ok": lowest - floor_tube_bottom >= L.p["crush_margin"]}


# ------------------------------------------------------------------------------------------------ checks
def topology(L: Layout) -> dict:
    groups = {g: int((L.group == g).sum()) for g in range(1, N_SERIES + 1)}
    seg = {}
    for s, gs in SEGMENTS.items():
        n = int(np.isin(L.group, gs).sum())
        v_max = 4.2 * len(gs)
        e_mj = n * 4.2 * 4.5 * 3600 / 1e6  # FS EV 5.1.2: max cell voltage x nominal capacity (4.5 Ah typical)
        seg[s] = {"groups": gs, "cells": n, "v_max": v_max, "energy_MJ_FS": round(e_mj, 2),
                  "cell_mass_kg": round(n * K.CELL["mass_kg"], 2),
                  "fs_ok": v_max <= 120 and e_mj <= 6.0 and n * K.CELL["mass_max_kg"] <= 12.0}
    same_polarity = all(len(set(L.plus_y[L.group == g])) == 1 for g in range(1, N_SERIES + 1))
    one_slab = all(len(set(L.slab[L.group == g])) == 1 for g in range(1, N_SERIES + 1))
    return {"n_cells": len(L.cells), "groups": groups, "segments": seg, "same_polarity_in_group": same_polarity,
            "group_in_one_slab": one_slab, "config": f"{N_SERIES}S{N_PARALLEL}P",
            "pack_energy_MJ_FS": round(len(L.cells) * 4.2 * 4.5 * 3600 / 1e6, 2)}


def sheet_parts(L: Layout) -> list:
    """Flat-pattern sizes of the enclosure sheet parts (JLCCNC: <= 800 mm, 0.5-6 mm, 5052 at 3.0 / 4.0 / 2.5)."""
    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    h = y["half"]
    wall_h = z["z_top_main"] - p["floor_z"]
    L_tub = x["x1"] - x["x0"]
    hv_l = x["x0"] - p["hv_x0"]
    parts = [
        {"part": "tub floor", "t": p["floor_t"], "flat": (L_tub, 2 * h), "process": "laser cut, PEM studs"},
        {"part": "tub side wall L / R (with lid flange, x2)", "t": p["wall_t"],
         "flat": (L_tub, wall_h + p["flange_w"] + 8.0), "process": "laser cut, 2 bends (floor flange, lid flange)"},
        {"part": "tub end walls front / rear (x2)", "t": p["wall_t"], "flat": (2 * h + 16.0, wall_h + p["flange_w"] + 8.0),
         "process": "laser cut, 3 bends"},
        {"part": "lid (main)", "t": p["lid_t"], "flat": (L_tub, 2 * (h + p["flange_w"])),
         "process": "laser cut, hump cut-out, rivet-nut holes"},
        {"part": "hump hat", "t": p["lid_t"],
         "flat": (p["hump_x"][1] - p["hump_x"][0] + 2 * 20.0, 2 * h + 2 * (z["z_hump_top"] - z["z_lid1"]) + 2 * 10.0),
         "process": "laser cut, 4 bends, welded corners"},
        {"part": "HV bay box (U-shell + 2 sides)", "t": p["wall_t"],
         "flat": (2 * p["hv_y"] + 2 * (p["hv_tower_top"] - p["hv_floor_z"]) + hv_l, hv_l + 20.0),
         "process": "laser cut, bends, welded / sealed seams"},
        {"part": "HV bay tower lid", "t": p["lid_t"], "flat": (p["hv_tower_x1"] - p["hv_x0"] + 16, 2 * p["hv_y"] + 16),
         "process": "laser cut (MSD + vent cut-outs)"},
    ]
    for q in parts:
        q["max_mm"] = round(max(q["flat"]), 1)
        q["ok"] = q["max_mm"] <= 800.0 and 0.5 <= q["t"] <= 6.0
        q["flat"] = [round(v, 1) for v in q["flat"]]
    return parts


def mount_stiffness_estimate(d=P["mount_rubber_d"], h=P["mount_rubber_h"], E=2.2e6, k_mat=0.73) -> float:
    """Gent compression stiffness of a bonded rubber disc [N/m] (E_c = E (1 + 2 k S^2), S = d / 4h)."""
    S = d / (4 * h)
    Ec = E * (1 + 2 * k_mat * S * S)
    return Ec * math.pi * (d * 1e-3) ** 2 / 4 / (h * 1e-3)


def precharge(c_link_f: float = 2.0e-3, r_ohm: float = K.PRECHARGE_RESISTOR["ohm"], v: float = 67.2) -> dict:
    """RC precharge of the controller DC link to 95 % (FS EV 5.7.1). C ASSUMED 2 mF (Fardriver does not publish it;
    1-4 mF range checked)."""
    tau = r_ohm * c_link_f
    out = {"tau_s": tau, "t95_s": tau * math.log(1 / 0.05), "energy_resistor_J": 0.5 * c_link_f * v * v,
           "peak_current_A": v / r_ohm, "peak_power_W": v * v / r_ohm}
    out["range"] = {f"C={c * 1e3:.0f}mF": round(r_ohm * c * math.log(20), 3) for c in (1e-3, 2e-3, 4e-3)}
    return out


def discharge(c_link_f: float = 2.0e-3, r_ohm: float = K.DISCHARGE_RESISTOR["ohm"], v: float = 67.2) -> dict:
    """Time to < 60 V after the SDC opens (FS EV 6.1.5: < 5 s)."""
    t = r_ohm * c_link_f * math.log(v / 60.0)
    return {"t_below_60V_s": t, "t_below_60V_4mF_s": r_ohm * 4e-3 * math.log(v / 60.0), "peak_W": v * v / r_ohm,
            "energy_J": 0.5 * c_link_f * v * v}


def prospective_fault_current(r_interconnect_ohm: float) -> dict:
    """Bolted pack-terminal fault: 16 x cell resistance / 14 + interconnect, ACIR (fast) and DCIR (1 s) bounds."""
    v = 16 * 4.2
    out = {}
    for tag, rc in (("acir_6.2m", K.CELL["acir_meas_ohm"]), ("acir_8m", K.CELL["acir_max_ohm"]),
                    ("dcir_16.9m", 0.0169)):
        out[tag] = v / (16 * rc / 14 + r_interconnect_ohm)
    return out
