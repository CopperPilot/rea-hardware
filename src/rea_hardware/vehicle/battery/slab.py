"""Phase-1b pack: ONE flat slab of upright cells between the rev-6 floor rails, lid at floor level.

Concept (DESIGN.md section 11, reference parity: "a flat battery slab between the floor rails, its top face at floor
level"; scooter-grade HV: one contactor, a main fuse, precharge, the BMS):
- 224 Molicel P45B cells stand upright (axis z) in one hex layer of 21 rows x 11 cells (231 positions, the last 7 of
  the series order at the rear are spare). Rows run across the vehicle (y) and step back in x by pitch x sqrt(3)/2.
- 16 parallel groups of 14 cells follow the row order front -> rear in a serpentine, so each group is a band one to
  two rows deep across the pack. Odd groups have + up, even groups + down: top plates join G(2k-1)+ / G(2k)-,
  bottom plates join G(2k)+ / G(2k+1)-; G1- (PACK-) is the bottom plate at the front, G16+ (PACK+) the bottom plate
  at the rear. PACK- returns to the switchgear bay along a flat 25 mm2-equivalent copper strip in the -y side lane.
- Switchgear bay in-plane at the rear end of the tub (same height as the cells): main fuse, ONE main contactor,
  precharge relay + resistor, shunt and the BMS board (vertical on the FR-4 barrier). A small raised connector box
  on the lid above the bay (under the seat front) carries the two HV receptacles, the LV connector and the vent
  pointing up: nothing points rearward into the swingarm-pivot zone.
- Enclosure: 5052-H32. Tub = one 3.0 mm blank bent up on four sides, corner seams TIG-welded; a 3.0 mm flange
  frame TIG-welded round the top; 2.5 mm lid on a silicone sponge gasket; raised connector box TIG-welded to the lid.
  Every flat pattern is inside JLCCNC's 800 mm sheet limit.
- Mounts: four 5052 lugs welded to the tub side walls sit on bonded rubber pads (300 kN/m class) on steel brackets
  welded under the floor-rail inner faces at the frame's pack-mount nodes (x 860 and 520, frame_p1_rev6.yaml), M8
  through-bolts with rebound washers.

All numbers mm, vehicle axes (x forward from the rear contact patch, y left, z up).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from . import components as K
from .layout import N_PARALLEL, N_SERIES, Box, Layout

FRAME_YAML = Path(__file__).resolve().parents[1] / "structure" / "frame_p1_rev6.yaml"
CELL_H_MAX = K.CELL["h_mm"] + K.CELL["h_tol_mm"]  # 70.15
R_MAX = (K.CELL["d_mm"] + K.CELL["d_tol_mm"]) / 2  # 10.775

P = {
    "orientation": "upright",
    "pitch": 22.2,          # hex pitch (cell max 21.55 + 0.65 holder rib), as the rev-4 pack
    "n_across": 11,         # cells per row (across the vehicle)
    "rows": 21,             # rows along x (231 positions)
    "cell_len": CELL_H_MAX,
    # z stack (top down from the lid, lowered into the floor bay)
    "lid_top_z": 280.0,     # lowered into the floor bay (within +-30 mm of both rail centre 262 and rail top 300.15)
    "lid_t": 2.5,           # 5052 2.5 mm (JLCCNC thickness)
    "gasket": 1.5,          # compressed silicone sponge (2.5 free, 40 %)
    "flange_t": 3.0,        # welded flange frame on the wall tops
    "flange_w": 6.0,        # outward flange width
    "flange_r": 15.0,       # plan corner radius of the flange / gasket / lid (clears the front-brace feet)
    "top_gap": 1.8,         # air between the top insulation sheet and the lid
    "insul_t": 0.5,         # FR insulation sheet over the top plates
    "plate_t": 0.5,         # nickel-plated C11000 copper group plate
    "tab_t": 0.2,           # Ni201 fuse tab
    "pad": 0.8,             # compressed insulating gap pad under the bottom plates
    "floor_t": 3.0,         # tub blank (floor = skid face) 5052 3.0 mm
    "wall_t": 3.0,          # same blank, bent up
    "holder_depth": 10.0,   # top and bottom holder plates (UL 94 V-0 PC)
    # y stack
    "holder_border": 1.5,
    "lane": 3.0,            # side lanes inside the walls: PACK- strip (-y), sense harness (+y)
    "y_clear": 0.5,
    # x stack
    "x_front": 886.0,       # tub front outer face inside the open floor bay (clears floor_loop CLR 155 front bends)
    "x_rear": 408.0,        # tub rear outer face ahead of the pivot cross (x 355); rear bay houses switchgear under the lid
    "x_clear": 0.5,
    "barrier_t": 1.5,       # FR-4 between the cells and the internal rear switchgear bay
    # internal rear switchgear bay under the floor lid (no raised hat above lid_top_z)
    "cbox_x": (411.0, 471.0), "cbox_y": 132.0, "cbox_top": 280.0, "cbox_t": 2.5,
    # mounts (frame pack-mount nodes on the rails, frame_p1_rev6.yaml masses.pack.mounts)
    "mount_x": (840.0, 520.0),  # on the frame pack-mount nodes (pmf x 840, pmr x 520, frame_p1_rev6.yaml)
    "mount_k": 3.0e5,       # N/m per mount (frame bush_k)
    "mount_rubber_d": 22.0, "mount_rubber_h": 6.2,
    "lug_t": 4.0, "lug_len": 40.0, "lug_y1": 157.0, "lug_z0": 225.0,  # lug under the rail (CHS 76.3: bottom 223.85 at y 192)
    "bracket_t": 4.0, "bracket_y": (134.0, 160.0),
    # clearance policy
    "clear_static": 5.0,
    "pack_mass_for_travel": 22.0,
    # ground clearance / sag (ASSUMED static sag, see sag_table)
    "ground_clearance_min": 160.0,
}


# ------------------------------------------------------------------------------------------------ geometry
def stack(p=P) -> dict:
    z_lid1 = p["lid_top_z"]
    z_lid0 = z_lid1 - p["lid_t"]
    z_top = z_lid0 - p["gasket"]                         # wall / flange top
    z_cell_top = z_lid0 - p["top_gap"] - p["insul_t"] - p["plate_t"] - p["tab_t"]
    z_cell_bot = z_cell_top - p["cell_len"]
    z_floor_top = z_cell_bot - p["tab_t"] - p["plate_t"] - p["pad"]
    floor_z = z_floor_top - p["floor_t"]
    zc = 0.5 * (z_cell_top + z_cell_bot)
    span_y = (p["n_across"] - 0.5) * p["pitch"] + 2 * R_MAX
    half_in = span_y / 2 + p["holder_border"] + p["lane"] + p["y_clear"]
    half = half_in + p["wall_t"]
    x1 = p["x_front"]
    cell_x1 = x1 - p["wall_t"] - p["x_clear"] - p["holder_border"]      # front extent of the cell field
    span_x = (p["rows"] - 1) * p["pitch"] * math.sqrt(3) / 2 + 2 * R_MAX
    cell_x0 = cell_x1 - span_x
    x_barrier1 = cell_x0 - p["holder_border"] - p["x_clear"]
    x_barrier0 = x_barrier1 - p["barrier_t"]
    x0 = p["x_rear"]
    z = {"z_lid1": z_lid1, "z_lid0": z_lid0, "z_top_main": z_top, "z_flange0": z_top - p["flange_t"],
         "z_cell_top": z_cell_top, "z_cell_bot": z_cell_bot, "z_floor_top": z_floor_top, "zc": zc,
         "r": p["pitch"] / 2, "r_max": R_MAX, "rows": [zc], "z_cbox_top": p["cbox_top"]}
    y = {"half": half, "half_in": half_in, "span": span_y}
    x = {"x0": x0, "x1": x1, "cell_x0": cell_x0, "cell_x1": cell_x1, "bay_x0": x0 + p["wall_t"],
         "bay_x1": x_barrier0, "barrier": (x_barrier0, x_barrier1)}
    return {"z": z, "y": y, "x": x, "floor_z": floor_z}


def _positions(p=P, st=None) -> list:
    """(x, y, row, col) of the 231 positions, in series order: rows front -> rear, serpentine across."""
    st = st or stack(p)
    pit = p["pitch"]
    dx = pit * math.sqrt(3) / 2
    y0 = -st["y"]["span"] / 2 + R_MAX
    out = []
    for k in range(p["rows"]):
        xk = st["x"]["cell_x1"] - R_MAX - k * dx
        cols = range(p["n_across"]) if k % 2 == 0 else range(p["n_across"] - 1, -1, -1)
        for c in cols:
            out.append((xk, y0 + c * pit + (pit / 2 if k % 2 else 0.0), k, c))
    return out


def build(p=P) -> Layout:
    p = dict(p)
    st = stack(p)
    p["floor_z"] = st["floor_z"]
    pos = _positions(p, st)
    n = N_SERIES * N_PARALLEL
    used, spare = pos[:n], pos[n:]
    zc = st["z"]["zc"]
    cells = np.array([(x, y, zc) for x, y, _, _ in used])
    group = np.repeat(np.arange(1, N_SERIES + 1), N_PARALLEL)
    plus_up = np.where(group % 2 == 1, 1, -1)
    L = Layout(p=p, cells=cells, slab=np.full(n, "S"), row=np.array([q[2] for q in used]), group=group,
               plus_y=plus_up, slab_y={"S": (st["z"]["z_cell_bot"], st["z"]["z_cell_top"])},
               spares={"S": [(q[0], q[1]) for q in spare]})
    L.info.update({"orientation": "upright", "hv": "scooter", "z": st["z"], "y": st["y"], "x": st["x"],
                   "floor_z": st["floor_z"], "frame": str(FRAME_YAML.name)})
    _plates(L)
    _enclosure(L)
    _holders(L)
    _switchgear(L)
    _cables(L)
    _mounts(L)
    L.info["envelope"] = envelope(L)
    return L


def _plates(L: Layout):
    z = L.info["z"]
    p = L.p
    zt = z["z_cell_top"] + p["tab_t"]          # top plate underside
    zb = z["z_cell_bot"] - p["tab_t"]          # bottom plate top side
    for g in range(1, N_SERIES + 1, 2):        # top plates: G(g)+ / G(g+1)-
        members = [g, g + 1]
        L.plates.append({"slab": "S", "face_sign": 1, "z": zt, "groups": members,
                         "cells": np.where(np.isin(L.group, members))[0], "net": f"link {g}+/{g + 1}-"})
    L.plates.append({"slab": "S", "face_sign": -1, "z": zb, "groups": [1], "cells": np.where(L.group == 1)[0],
                     "net": "PACK- (G1-)"})
    for g in range(2, N_SERIES, 2):            # bottom plates: G(g)+ / G(g+1)-
        members = [g, g + 1]
        L.plates.append({"slab": "S", "face_sign": -1, "z": zb, "groups": members,
                         "cells": np.where(np.isin(L.group, members))[0], "net": f"link {g}+/{g + 1}-"})
    L.plates.append({"slab": "S", "face_sign": -1, "z": zb, "groups": [N_SERIES],
                     "cells": np.where(L.group == N_SERIES)[0], "net": "PACK+ (G16+)"})


def _enclosure(L: Layout):
    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    h, fw = y["half"], y["half"] + p["flange_w"]
    fz = L.info["floor_z"]
    L.boxes += [
        Box("tub", (x["x0"], -h, fz), (x["x1"], h, z["z_top_main"]), "enclosure", "al5052",
            note="one 3.0 mm 5052 blank, 4 bends, TIG-welded corner seams"),
        Box("flange_lid", (x["x0"] - p["flange_w"], -fw, z["z_flange0"]), (x["x1"] + p["flange_w"], fw, z["z_lid1"]),
            "enclosure", "al5052", note="welded flange frame + gasket + 2.5 mm lid", explode=(0, 0, 220)),
    ]
    if p.get("cbox_top", z["z_lid1"]) > z["z_lid1"]:
        L.boxes.append(
            Box("hv_box", (p["cbox_x"][0], -p["cbox_y"], z["z_lid1"] - 0.5), (p["cbox_x"][1], p["cbox_y"], p["cbox_top"]),
                "enclosure", "al5052", note="raised HV box on the lid", explode=(0, 0, 320))
        )


def _holders(L: Layout):
    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    hy = y["span"] / 2 + p["holder_border"]
    xa, xb = x["cell_x0"] - p["holder_border"], x["cell_x1"] + p["holder_border"]
    d = p["holder_depth"]
    L.boxes += [
        Box("holder_bottom", (xa, -hy, z["z_cell_bot"]), (xb, hy, z["z_cell_bot"] + d), "holder", "pc_fr",
            note=f"{len(L.cells)} cell pockets", explode=(0, 0, 40)),
        Box("holder_top", (xa, -hy, z["z_cell_top"] - d), (xb, hy, z["z_cell_top"]), "holder", "pc_fr",
            note=f"{len(L.cells)} cell pockets", explode=(0, 0, 150)),
        Box("bay_barrier_fr4", (x["barrier"][0], -y["half_in"], z["z_floor_top"]),
            (x["barrier"][1], y["half_in"], z["z_top_main"]), "holder", "fr4",
            note="FR-4 barrier between the cells and the switchgear bay", explode=(-150, 0, 0)),
    ]


def _switchgear(L: Layout):
    """Internal rear switchgear bay under the floor lid (between the tub rear wall and the FR-4 cell barrier),
    biased to the right (-y) side to help counter-balance the left-side swingarm/motor: ONE main contactor,
    main fuse, precharge relay + resistor, shunt, vertical BMS board, and the 2-pole Amphenol HVSL800022A16I
    HV receptacle + mated HVSL800062A125 straight plug on the rear lid behind the x = 455 mm seat-frame hoop."""
    p, z, x = L.p, L.info["z"], L.info["x"]
    xa = x["bay_x0"] + 1.0  # 412.0 mm
    zf = z["z_floor_top"] + 1.5  # 204.35 mm: insulated mounting plate on the tub floor inside the rear bay
    ex = (-160, 0, 180)
    a = K.AIR["envelope_mm"]  # 54 x 54 x 58
    L.boxes.append(Box("main_contactor", (xa, -128.0, zf), (xa + a[0], -128.0 + a[1], zf + a[2]), "switchgear",
                       "contactor", note=K.AIR["name"] + " (single main contactor on PACK+, under the floor lid)",
                       explode=ex))
    fu = K.FUSE["envelope_mm"]  # 79 x 31 x 31 -> 31 along x, 79 along y, 31 tall (z <= 235.35 mm, under HVSL800 posts)
    L.boxes.append(Box("main_fuse", (xa, -70.0, zf), (xa + fu[1], -70.0 + fu[0], zf + fu[2]), "switchgear", "fuse",
                       note=K.FUSE["name"], explode=ex))
    sh = K.SHUNT["envelope_mm"]  # 60 x 20 x 6 -> 20 along x, 60 along y, 6 tall (z <= 210.35 mm)
    L.boxes.append(Box("shunt", (xa + 25.0, 12.0, zf), (xa + 25.0 + sh[1], 12.0 + sh[0], zf + sh[2]), "switchgear",
                       "shunt", note=K.SHUNT["name"], explode=ex))
    pr = K.PRECHARGE_RELAY["envelope_mm"]  # 40 x 30 x 35
    L.boxes.append(Box("precharge_relay", (xa, 75.0, zf), (xa + pr[0], 75.0 + pr[1], zf + pr[2]), "switchgear",
                       "relay", note=K.PRECHARGE_RELAY["name"], explode=ex))
    rr = K.PRECHARGE_RESISTOR["envelope_mm"]  # 50 x 30 x 17 -> 30 along x, 50 along y on stand-off bracket above relay
    L.boxes.append(Box("precharge_resistor", (xa, 75.0, zf + 37.5), (xa + rr[1], 75.0 + rr[0], zf + 37.5 + rr[2]),
                       "switchgear", "resistor", note=K.PRECHARGE_RESISTOR["name"], explode=ex))
    bx1 = x["bay_x1"] - 1.0  # 471.5 mm (vertical on the FR-4 barrier at x = 459.5..471.5 mm, y = -70..+90 mm)
    L.boxes.append(Box("bms_board", (bx1 - 12.0, -70.0, zf), (bx1, 90.0, z["z_top_main"] - 5.5),
                       "bms", "pcb", note=K.BMS["name"] + "; board 160 x ~66 mm, vertical on the FR-4 barrier; J7 HVIL "
                                                         "header wired to HVSL800022A16I interlock pins",
                       explode=(-120, 0, 120)))
    # Amphenol Excel|Mate S HVSL800022A16I 2-pole HV receptacle + mated HVSL800062A125 straight plug on the rear lid
    # at [436.0, -28.0, 280.0] mm (behind the x = 455.0 mm seat-frame hoop / footwell shroud, inside the under-seat bay)
    xc, yc_hv = 436.0, -28.0
    z_lid1 = z["z_lid1"]
    fl_x, fl_y = K.HV_CONNECTOR["flange_mm"]
    boss_z = K.HV_CONNECTOR["boss_below_lid_mm"]
    shroud_z = K.HV_CONNECTOR["shroud_above_lid_mm"]
    L.boxes.append(Box("HV_connector", (xc - fl_x / 2, yc_hv - fl_y / 2, z_lid1 - boss_z),
                       (xc + fl_x / 2, yc_hv + fl_y / 2, z_lid1 + shroud_z),
                       "connector", "connector",
                       note=K.HV_CONNECTOR["name"] + " (mounted on rear lid behind x = 455 mm hoop; HV_TS+ at y = -39.5, "
                                                     "HV_TS- at y = -16.5, underside M6 posts at z = 260.6 mm, built-in "
                                                     "HVIL wired to BMS J7)",
                       explode=(0, 0, 260)))
    pl_x, pl_y, pl_z = K.HV_CONNECTOR["plug_envelope_mm"]
    L.boxes.append(Box("HV_plug", (xc - pl_x / 2, yc_hv - pl_y / 2, z_lid1 + 10.0),
                       (xc + pl_x / 2, yc_hv + pl_y / 2, z_lid1 + K.HV_CONNECTOR["plug_above_lid_mm"]),
                       "connector", "connector",
                       note="Amphenol HVSL800062A125 straight 2-pole HV plug + CPA latch +HVIL shunt bridge "
                            "(vertical pull-up service access under the seat)",
                       explode=(0, 0, 320)))
    L.boxes.append(Box("hv_pole_barrier_fr4", (xc - 18.0, yc_hv - 1.5, z_lid1 - boss_z - 12.0),
                       (xc + 18.0, yc_hv + 1.5, z["z_lid0"]),
                       "holder", "fr4",
                       note="3.0 mm FR-4 inter-pole phase barrier between HV_TS+ (y = -39.5) and HV_TS- (y = -16.5) M6 posts",
                       explode=(0, 0, 220)))
    L.boxes.append(Box("LV_connector", (xc - 13.0, 76.0, z_lid1 - 18.0), (xc + 13.0, 98.0, z_lid1 + 14.0),
                       "connector", "connector",
                       note="Deutsch DT 12-pin class (IP67/68): 12 V, CAN, enable, contactor coil, HVIL return",
                       explode=(0, 0, 260)))
    L.boxes.append(Box("vent", (xc - 7.0, 108.0, z_lid1 - 10.0), (xc + 7.0, 122.0, z_lid1 + 4.0), "connector",
                       "vent", note=K.VENT["name"], explode=(0, 0, 260)))


def _cables(L: Layout):
    """PACK- strip (front bottom plate -> -y side lane -> rear bay shunt -> HV_TS- M6 post), PACK+ lead
    (rear bottom plate -> fuse -> main contactor -> HV_TS+ M6 post), internal HVIL jumper (HVSL800 -> BMS J7),
    and the mated HVSL800062A125 plug's R = 60 mm 25 mm2 HV cable bends up into the under-seat bay."""
    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    zl = z["z_floor_top"] + 4.0
    yl = -(y["half_in"] - 1.5)
    xr = x["x0"] + p["wall_t"] + 5.0           # rear strip inside the switchgear bay
    zup = z["z_lid1"] - K.HV_CONNECTOR["boss_below_lid_mm"]  # 260.6 mm (underside M6 posts of HVSL800022A16I)
    g1 = L.cells[L.group == 1]
    pts_neg = [(g1[:, 0].max(), g1[:, 1].min(), zl), (g1[:, 0].max(), yl, zl), (447.0, yl, zl), (447.0, 68.0, zl),
               (436.0, 68.0, zl), (436.0, -16.5, zl), (436.0, -16.5, zup - 18.0)]
    L.cables.append({"name": "strip_PACK-", "net": "PACK- (G1- -> shunt -> HV_TS-)", "pts": np.array(pts_neg),
                     "area_mm2": 25.0, "in_pack_power": True,
                     "note": "20 x 1.25 mm C11000 strip in -y lane to shunt and HVSL800022A16I HV_TS- M6 post"})
    g16 = L.cells[L.group == N_SERIES]
    pts_pos = [(g16[:, 0].min(), -86.0, zl), (427.5, -65.0, zl + 14.0), (439.0, -101.0, zup - 2.0),
               (436.0, -39.5, zup)]
    L.cables.append({"name": "lead_PACK+", "net": "PACK+ (G16+ -> fuse -> K_MAIN -> HV_TS+)",
                     "pts": np.array(pts_pos), "area_mm2": 25.0, "in_pack_power": True})
    # Built-in HVIL 2-pin interlock loop wired from HVSL800022A16I underside pins to mushak-bms J7 (B2B-PH-SM4-TB)
    pts_hvil = [(436.0, -28.0, zup), (448.0, -28.0, zup - 4.0), (459.5, -28.0, zup - 0.6)]
    L.cables.append({"name": "hvil_jumper_BMS_J7", "net": "HVIL_CONN_OUT / HVIL_CONN_IN (to BMS J7)",
                     "pts": np.array(pts_hvil), "area_mm2": 0.5, "radius_mm": 1.5, "in_pack_power": False,
                     "note": "2 x 0.5 mm2 twisted internal HVIL jumper from HVSL800022A16I interlock pins to BMS J7"})
    # Vehicle-side 25 mm2 shielded HV cable bends (R = 60 mm >= 5 x 11.5 mm OD) from HVSL800062A125 plug top
    r_bend = K.HV_CONNECTOR["cable_min_bend_r_mm"]
    z_plug_top = z["z_lid1"] + K.HV_CONNECTOR["plug_above_lid_mm"]  # 356.0 mm
    th = np.linspace(0.0, math.pi / 2, 9)
    for pole, yp in (("TS+", -39.5), ("TS-", -16.5)):
        arc = np.c_[(436.0 - r_bend) + r_bend * np.cos(th), np.full_like(th, yp), z_plug_top + r_bend * np.sin(th)]
        L.cables.append({"name": f"hv_cable_bend_{pole}", "net": f"HV_LINK{pole[-1]} (25 mm2 shielded, R={r_bend:.0f} mm)",
                         "pts": arc, "area_mm2": 25.0, "radius_mm": 5.75, "in_pack_power": False,
                         "bend_radius_mm": r_bend,
                         "note": f"25 mm2 shielded silicone HV cable exiting HVSL800062A125 plug at z={z_plug_top:.0f} mm "
                                 f"with R={r_bend:.0f} mm bend into under-seat inverter bay"})
    for c in L.cables:
        c["length_mm"] = float(np.sum(np.linalg.norm(np.diff(c["pts"], axis=0), axis=1)))


def _mounts(L: Layout):
    p, y = L.p, L.info["y"]
    r = p["mount_rubber_d"] / 2
    z_rub1 = p["lug_z0"]
    z_rub0 = z_rub1 - p["mount_rubber_h"]
    yr = y["half"] + 0.5 + p["mount_rubber_d"] / 2
    for i, mx in enumerate(p["mount_x"]):
        for s in (1, -1):
            nm = f"mount{i}{'L' if s > 0 else 'R'}"
            lo_y, hi_y = sorted((s * y["half"], s * p["lug_y1"]))
            L.boxes.append(Box(f"{nm}_lug", (mx - p["lug_len"] / 2, lo_y, z_rub1), (mx + p["lug_len"] / 2, hi_y,
                                                                                  z_rub1 + p["lug_t"]),
                               "mount", "al5052", note="5052 4 mm lug TIG-welded to the tub side wall",
                               explode=(0, 0, -40)))
            L.boxes.append(Box(f"{nm}_rubber", (mx - r, s * yr - r, z_rub0), (mx + r, s * yr + r, z_rub1), "mount",
                               "rubber", note=K.RUBBER_MOUNT["name"], explode=(0, 0, -80)))
            b0, b1 = sorted((s * p["bracket_y"][0], s * p["bracket_y"][1]))
            L.boxes.append(Box(f"{nm}_bracket", (mx - 22.0, b0, z_rub0 - p["bracket_t"]), (mx + 22.0, b1, z_rub0),
                               "mount", "steel", note="frame-side L-bracket (SS400 4 mm, dropped from the rail underside; "
                                                      "part of the frame fab pack)", explode=(0, 0, -110)))
    rl = rails()
    L.info["mounts_mm"] = [[mx, s * rl["y"], rl["z"]] for mx in p["mount_x"] for s in (1, -1)]
    L.info["mount_pads_mm"] = [[mx, s * yr, z_rub1] for mx in p["mount_x"] for s in (1, -1)]


def envelope(L: Layout) -> dict:
    bs = [b for b in L.boxes if b.group not in ("mount",)]
    lo = np.min([b.lo for b in bs], axis=0)
    hi = np.max([b.hi for b in bs], axis=0)
    tub = next(b for b in L.boxes if b.name == "tub")
    sw_hi_z = max(b.hi[2] for b in L.boxes if b.group in ("enclosure", "switchgear", "bms", "holder"))
    return {"lo_mm": lo.round(2).tolist(), "hi_mm": hi.round(2).tolist(),
            "tub_lo_mm": list(tub.lo), "tub_hi_mm": list(tub.hi),
            "lid_top_z_mm": L.info["z"]["z_lid1"], "switchgear_top_z_mm": round(float(sw_hi_z), 2),
            "bottom_z_mm": L.info["floor_z"]}


# ------------------------------------------------------------------------------------------------ checks
def obstacles(frame_yaml=FRAME_YAML, step: float = 1.0):
    """Rev-6 frame tubes / gussets / swingarm (layout.frame_obstacles) + the swingarm cross's swept cylinder
    (a 60 x 60 tube on the pivot axis: its corners sweep r = 42.4 mm when the arm swings)."""
    from ..structure import frame as FR
    from . import layout as LY

    P_, r, names = LY.frame_obstacles(step, str(frame_yaml))
    spec = FR.load_spec(frame_yaml)
    pts, _ = FR._resolve_points(spec)
    a, b = pts["pivot_L"], pts["pivot_R"]
    n = int(np.linalg.norm(b - a) / step) + 1
    t = np.linspace(0, 1, n)[:, None]
    sec = spec["sections"].get("swingarm_cross", {"b": 60.0, "h": 60.0})
    rs = 0.5 * math.hypot(sec.get("b", 60.0), sec.get("h", 60.0))
    return (np.vstack([P_, a + t * (b - a)]), np.r_[r, np.full(n, rs)],
            tuple(names) + ("swingarm_cross (swept)",) * n)


def rounded_outline(x0, x1, hy, R, step=1.0) -> np.ndarray:
    """Plan outline (x, y) of a rectangle x0..x1, |y| <= hy with corner radius R."""
    pts = []
    for cx, cy, a0 in ((x1 - R, hy - R, 0), (x0 + R, hy - R, 90), (x0 + R, -hy + R, 180), (x1 - R, -hy + R, 270)):
        for a in np.radians(np.linspace(a0, a0 + 90, max(3, int(R * math.pi / 2 / step)))):
            pts.append((cx + R * math.cos(a), cy + R * math.sin(a)))
    return np.array(pts)


def rounded_prism(x0, x1, hy, z0, z1, R):
    from ..parts import occ

    return occ.prism([tuple(q) for q in rounded_outline(x0, x1, hy, R, 3.0)], z1 - z0, occ.ax2((0, 0, z0), (0, 0, 1),
                                                                                              (1, 0, 0)))


def rounded_clearance(x0, x1, hy, z0, z1, R, obs, step=1.5) -> tuple[float, str, list]:
    """Clearance of a plan-rounded prism: its side surface sampled, and its top / bottom faces as boxes inset by R
    (the faces' rounded margin is covered by the side samples to within step)."""
    from scipy.spatial import cKDTree

    from . import layout as LY

    P_, r, names = obs
    o = rounded_outline(x0, x1, hy, R, step)
    zz = np.arange(z0, z1 + 1e-9, step)
    S = np.array([(px, py, z_) for px, py in o for z_ in zz])
    tree = cKDTree(P_)
    d, i = tree.query(S, k=24)
    c = d - r[i]
    k = np.unravel_index(np.argmin(c), c.shape)
    best = (float(c[k]), names[i[k]], P_[i[k]].round(1).tolist())
    for lo, hi in (((x0 + R, -hy, z0), (x1 - R, hy, z1)), ((x0, -hy + R, z0), (x1, hy - R, z1))):
        b = LY.box_clearance(lo, hi, obs)
        if b[0] < best[0]:
            best = b
    return best


def clearance_report(L: Layout, mass_kg: float | None = None, frame_yaml=FRAME_YAML) -> dict:
    from . import layout as LY

    obs = obstacles(frame_yaml)
    m = mass_kg or L.p["pack_mass_for_travel"]
    travel = LY.mount_travel_mm(m, p=L.p) + 9.81 * m / (4 * L.p["mount_k"]) * 1e3
    need = L.p["clear_static"] + travel
    rows = []
    for b in L.boxes:
        if b.group == "mount":
            continue
        if b.name == "flange_lid":  # flange / gasket / lid have R 15 plan corners
            c, nm, pt = rounded_clearance(b.lo[0], b.hi[0], b.hi[1], b.lo[2], b.hi[2], L.p["flange_r"], obs)
        else:
            c, nm, pt = LY.box_clearance(b.lo, b.hi, obs)
        rows.append({"item": b.name, "group": b.group, "clearance_mm": round(c, 2), "nearest": nm, "at": pt,
                     "ok": c >= need})
    # external HV cable bends (mated HVSL800062A125 plug -> under-seat inverter bay)
    from scipy.spatial import cKDTree

    P_obs, r_obs, nm_obs = obs
    tree = cKDTree(P_obs)
    for c_ in L.cables:
        if c_["name"].startswith("hv_cable_bend_"):
            rc = float(c_.get("radius_mm", 5.75))
            d, idx = tree.query(c_["pts"], k=1)
            clr_arr = d - r_obs[idx] - rc
            k = int(np.argmin(clr_arr))
            c_val = float(clr_arr[k])
            rows.append({"item": c_["name"], "group": "cable", "clearance_mm": round(c_val, 2),
                         "nearest": nm_obs[idx[k]], "at": P_obs[idx[k]].round(1).tolist(), "ok": c_val >= need})
    # mount brackets / lugs: must not hit anything but the rail they hang from
    for b in L.boxes:
        if b.group == "mount" and b.material != "steel":
            c, nm, pt = LY.box_clearance(b.lo, b.hi, obs)
            rows.append({"item": b.name, "group": "mount", "clearance_mm": round(c, 2), "nearest": nm, "at": pt,
                         "ok": c >= 1.0, "note": "lug / pad to the rail it hangs under (>= 1 mm)"})
    y_in = rails()["inner_y"]
    return {"required_mm": round(need, 2), "static_mm": L.p["clear_static"], "mount_travel_mm": round(travel, 2),
            "rows": rows, "min_clearance_mm": min(r_["clearance_mm"] for r_ in rows if r_["group"] != "mount"),
            "all_ok": all(r_["ok"] for r_ in rows), "frame": Path(frame_yaml).name,
            "between_rails": bool(L.info["y"]["half"] + L.p["flange_w"] < y_in),
            "rail_inner_face_y_mm": y_in, "pack_half_width_mm": round(L.info["y"]["half"] + L.p["flange_w"], 2)}


def rails(frame_yaml=FRAME_YAML) -> dict:
    """Floor-rail geometry of the frame (y centre, centre z, OD) at the pack-mount nodes."""
    from ..structure import frame as FR

    spec = FR.load_spec(frame_yaml)
    pts, _ = FR._resolve_points(spec)
    od = float(spec["sections"]["floor_loop"]["od"])
    y, z = abs(float(pts["pmf_L"][1])), float(pts["pmf_L"][2])
    return {"y": y, "z": z, "od": od, "inner_y": y - od / 2, "bottom_z": z - od / 2, "top_z": z + od / 2,
            "floor_z": float(spec["geometry"].get("floor_z", z + od / 2))}


def sag_table() -> dict:
    """Static frame drop at the pack (mm) for kerb, kerb + rider, 2-up (ASSUMED loads: kerb 129 kg ~45 % front;
    rider 75 kg ~45 % front; pillion 75 kg 13 % front; unsprung 10 kg front / 21 kg rear. Front: fork 14 kN/m along
    the axis, 400 N preload, rake 26 deg; rear: model.shock.rear_shock() (progressive spring) at the frame's mean
    motion ratio, solo / 2-up preload settings of model.shock; tyres 110 / 125 (145 2-up) kN/m)."""
    from ..model import shock as SH

    sh = SH.rear_shock()
    try:
        from ..structure import run_phase1 as R1

        mr = float(R1.shock_summary(R1.load(FRAME_YAML))["mean_motion_ratio"])
    except Exception:  # noqa: BLE001
        mr = 1.0
    g = 9.81
    ce = math.cos(math.radians(26.0))
    out = {"_rear_shock": {"name": sh.get("name"), "basis": sh.get("basis"), "mean_mr": round(mr, 3),
                           "preload_solo_mm": sh.get("preload_solo_mm"), "preload_2up_mm": sh.get("preload_2up_mm")}}
    for tag, (mf, mr_, pre, kt_r) in {"kerb": (0.45 * 129, 0.55 * 129, sh["preload_solo_mm"], 125e3),
                                      "kerb_rider": (0.45 * 204, 0.55 * 204, sh["preload_solo_mm"], 125e3),
                                      "two_up": (0.45 * 204 + 0.13 * 75, 0.55 * 204 + 0.87 * 75,
                                                 sh["preload_2up_mm"], 145e3)}.items():
        Ff, Fr = mf * g, mr_ * g
        fork = max(0.0, ((Ff - 10 * g) / ce - 400.0) / 14000.0) * 1e3  # along the axis
        shock = SH.static_sag_mm(Fr - 21 * g, pre, mr, sh)            # shock coordinate
        zf = fork * ce + Ff / 110e3 * 1e3
        zr = shock / mr + Fr / kt_r * 1e3
        out[tag] = {"front_drop_mm": round(zf, 1), "rear_drop_mm": round(zr, 1), "shock_sag_mm": round(shock, 1)}
    return out


def ground_report(L: Layout) -> dict:
    """Pack lowest point vs the ground at the reference (topped-out) pose and at static sag; what else is low."""
    st = sag_table()
    x = L.info["x"]
    xm = 0.5 * (x["x0"] + x["x1"])
    fz = L.info["floor_z"]
    rows = {"reference_topped_out": {"pack_bottom_z_mm": round(fz, 1)}}
    for k, v in ((k, v) for k, v in st.items() if not k.startswith("_")):
        drop = v["rear_drop_mm"] + (v["front_drop_mm"] - v["rear_drop_mm"]) * xm / 1352.0
        # the lowest point of the tub is its front or rear edge, whichever drops more: take the worse end
        d_front = v["rear_drop_mm"] + (v["front_drop_mm"] - v["rear_drop_mm"]) * x["x1"] / 1352.0
        d_rear = v["rear_drop_mm"] + (v["front_drop_mm"] - v["rear_drop_mm"]) * x["x0"] / 1352.0
        low = fz - max(d_front, d_rear)
        rows[k] = {**v, "drop_at_pack_mm": round(drop, 1), "pack_bottom_z_mm": round(low, 1),
                   "margin_to_160_mm": round(low - L.p["ground_clearance_min"], 1)}
    rl = rails()
    brk = min(b.lo[2] for b in L.boxes if b.material == "steel")
    return {"rows": rows, "rear_shock": st["_rear_shock"], "sag_assumptions": sag_table.__doc__.split("(ASSUMED")[1].strip(" )\n"),
            "pack_is_lowest": True,
            "other_low_points_reference_mm": {"floor rails bottom": round(rl["bottom_z"], 2), "mount brackets bottom": round(brk, 2), "motor envelope bottom": 243.5,
                                              "gearbox case bottom (axle -140 mm floor step radius)": "~102 behind the"
                                              " axle at the wheel; inside the rear wheel's 242 mm radius"},
            "s1_ok": rows["kerb_rider"]["margin_to_160_mm"] >= 0.0,
            "note": "The pack floor (3.0 mm 5052, flat, no penetrations) is the lowest point of the chassis between "
                    "the wheels: it is the skid face. A ground strike loads the tub floor in bending between the four "
                    "rubber mounts; a 2 mm PP under-guard (body panels) is the sacrificial layer."}


def sheet_parts(L: Layout) -> list:
    """Flat patterns (JLCCNC: <= 800 mm, 0.5-6 mm)."""
    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    Lx, Wy = x["x1"] - x["x0"], 2 * y["half"]
    H = z["z_top_main"] - L.info["floor_z"]
    fw = p["flange_w"]
    cb = p["cbox_x"][1] - p["cbox_x"][0], 2 * p["cbox_y"], p["cbox_top"] - z["z_lid1"]
    parts = [
        {"part": "tub blank (floor + 4 walls, corner seams TIG-welded)", "t": p["floor_t"],
         "flat": (Lx + 2 * H, Wy + 2 * H), "process": "laser cut, 4 bends (box brake), TIG corner seams, PEM studs"},
        {"part": "flange frame (welded on the wall tops)", "t": p["flange_t"],
         "flat": (Lx + 2 * fw, Wy + 2 * fw), "process": "laser cut picture frame, TIG-welded to the wall tops"},
        {"part": "lid", "t": p["lid_t"], "flat": (Lx + 2 * fw, Wy + 2 * fw),
         "process": "laser cut, rivet-nut / bolt holes, recessed connector openings"},
        {"part": "mount lugs (x4)", "t": p["lug_t"], "flat": (p["lug_len"], p["lug_y1"] - y["half"] + 10.0),
         "process": "laser cut, TIG-welded to the side walls"},
    ]
    if cb[2] > 0:
        parts.insert(3, {"part": "HV box (hat, TIG-welded to the lid)", "t": p["cbox_t"],
                         "flat": (cb[0] + 2 * cb[2], cb[1] + 2 * cb[2]),
                         "process": "laser cut, 4 bends, TIG corners; connector cut-outs"})
    for q in parts:
        q["max_mm"] = round(max(q["flat"]), 1)
        q["ok"] = q["max_mm"] <= 800.0 and 0.5 <= q["t"] <= 6.0
        q["flat"] = [round(v, 1) for v in q["flat"]]
    return parts


def topology(L: Layout) -> dict:
    groups = {g: int((L.group == g).sum()) for g in range(1, N_SERIES + 1)}
    polarity_ok = all(len(set(L.plus_y[L.group == g])) == 1 for g in range(1, N_SERIES + 1))
    # series continuity: G1- alone, then each plate joins g+ / (g+1)- on the face where g is +
    nets = [pl["groups"] for pl in L.plates]
    chain_ok = all([g, g + 1] in nets for g in range(1, N_SERIES)) and [1] in nets and [N_SERIES] in nets
    hv = hv_inventory(L)
    return {"n_cells": len(L.cells), "groups": groups, "same_polarity_in_group": polarity_ok,
            "series_chain_ok": bool(chain_ok), "config": f"{N_SERIES}S{N_PARALLEL}P", "spares": len(L.spares["S"]),
            "layout": f"{L.p['rows']} rows x {L.p['n_across']} upright cells, one layer", "hv": hv}


def hv_inventory(L: Layout) -> dict:
    names = [b.name for b in L.boxes]
    cnames = [c["name"] for c in L.cables]
    return {"contactors": sum(1 for b in L.boxes if b.material == "contactor"),
            "maintenance_plugs": sum(1 for b in L.boxes if b.material == "msd"),
            "main_fuse": "main_fuse" in names, "precharge": "precharge_relay" in names and "precharge_resistor" in names,
            "bms": "bms_board" in names, "fs_segments": 0,
            "hv_connector": "HVSL800022A16I" if "HV_connector" in names else None,
            "hv_plug": "HVSL800062A125" if "HV_plug" in names else None,
            "hvil_to_bms": "hvil_jumper_BMS_J7" in cnames and any("hv_cable_bend_" in n for n in cnames)}


# ------------------------------------------------------------------------------------------------ CAD
def build_bodies(L: Layout, detail: bool = True) -> list:
    from ..parts import occ
    from .cad import Body, _resolve_density

    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    B = []
    rc = K.CELL["d_mm"] / 2
    cells = [occ.cyl_c(rc, K.CELL["h_mm"], tuple(c), (0, 0, 1)) for c in L.cells]
    B.append(Body("cells", occ.compound(cells), "cell", "cells", (0, 0, 110)))
    for b in L.boxes_in("holder"):
        sh = occ.box(b.lo, b.hi)
        if detail and b.material == "pc_fr":
            sh = occ.cut_many(sh, [occ.cyl_c(10.9, b.size[2] + 2, (cx, cy, 0.5 * (b.lo[2] + b.hi[2])), (0, 0, 1))
                                   for cx, cy, _ in L.cells])
        B.append(Body(b.name, sh, b.material, "holder", b.explode))
    # plates + tabs
    pit = p["pitch"]
    for pl in L.plates:
        top = pl["face_sign"] > 0
        z_tab0 = z["z_cell_top"] if top else z["z_cell_bot"] - p["tab_t"]
        z_pl0 = z_tab0 + p["tab_t"] if top else z_tab0 - p["plate_t"]
        idx = pl["cells"]
        XY = L.cells[idx][:, :2]
        if detail:
            R = (pit / 2 - 0.75) / math.cos(math.pi / 6)
            pieces = []
            for (cx, cy) in XY:
                pts = [(cx + R * math.cos(math.radians(60 * k)), cy + R * math.sin(math.radians(60 * k)))
                       for k in range(6)]
                pieces.append(occ.prism(pts, p["plate_t"], occ.ax2((0, 0, z_pl0), (0, 0, 1), (1, 0, 0))))
            plate = occ.fuse_many(pieces)
            plate = occ.cut_many(plate, [occ.cyl_c(5.0, 4 * p["plate_t"], (cx, cy, z_pl0 + p["plate_t"] / 2),
                                                   (0, 0, 1)) for cx, cy in XY])
        else:
            plate = occ.box((XY[:, 0].min() - 10, XY[:, 1].min() - 10, z_pl0),
                            (XY[:, 0].max() + 10, XY[:, 1].max() + 10, z_pl0 + p["plate_t"]))
        B.append(Body(f"plate {'top' if top else 'bottom'} {pl['net']}", plate, "copper_ni", "busbar",
                      (0, 0, 175 if top else 20)))
        tabs = [occ.box((cx - 4, cy - 4, z_tab0), (cx + 9, cy + 4, z_tab0 + p["tab_t"])) for cx, cy in XY]
        B.append(Body(f"fuse tabs {'top' if top else 'bottom'} {pl['net']}", occ.compound(tabs), "nickel", "busbar",
                      (0, 0, 175 if top else 20)))
    hy = y["half_in"]
    B.append(Body("floor gap pad", occ.box((x["bay_x1"] + 1.5, -hy, z["z_floor_top"]),
                                           (x["x1"] - p["wall_t"], hy, z["z_floor_top"] + p["pad"])),
                  "pad", "pad", (0, 0, 8)))
    B.append(Body("top insulation sheet", occ.box((x["bay_x1"] + 1.5, -hy, z["z_lid0"] - p["top_gap"] - p["insul_t"]),
                                                  (x["x1"] - p["wall_t"], hy, z["z_lid0"] - p["top_gap"])),
                  "pad", "pad", (0, 0, 200)))
    B += enclosure_bodies(L)
    for b in L.boxes:
        if b.group in ("switchgear", "bms", "connector", "mount") and b.material != "steel":  # brackets = frame
            c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
            if b.material == "contactor":
                sh = occ.fuse(occ.box(b.lo, (b.hi[0], b.hi[1], b.hi[2] - 10)),
                              *[occ.cyl(5.0, 10.0, (c[0], c[1] + dy, b.hi[2] - 10), (0, 0, 1)) for dy in (-12, 12)])
            elif b.material == "fuse":
                sh = occ.fuse(occ.cyl_c(min(b.size[0], b.size[2]) / 2, b.size[1] * 0.73, c, (0, 1, 0)),
                              occ.box((c[0] - 9, b.lo[1], b.lo[2]), (c[0] + 9, b.hi[1], b.lo[2] + 3)))
            elif b.name == "HV_connector":
                # 2-pole flange (51.4 x 72.4 x 4.0) + dual-shroud (36.0 x 56.0 x 31.7) + underside boss + 2 x 8mm posts
                zlid = z["z_lid1"]
                fl = occ.box((b.lo[0], b.lo[1], zlid), (b.hi[0], b.hi[1], zlid + 4.0))
                shr = occ.box((c[0] - 18.0, c[1] - 28.0, zlid + 4.0), (c[0] + 18.0, c[1] + 28.0, b.hi[2]))
                boss = occ.box((c[0] - 18.2, c[1] - 29.5, b.lo[2] + 6.0), (c[0] + 18.2, c[1] + 29.5, zlid))
                posts = [occ.cyl(6.0, 6.0, (c[0], c[1] + dy, b.lo[2]), (0, 0, 1)) for dy in (-11.5, 11.5)]
                sh = occ.fuse_many([fl, shr, boss, *posts])
            elif b.name == "HV_plug":
                # Mated 2-pole straight plug body + two M25 strain-relief cable glands (23 mm pole pitch)
                body = occ.box((b.lo[0], b.lo[1], b.lo[2]), (b.hi[0], b.hi[1], b.hi[2] - 20.0))
                glands = [occ.cyl(10.0, 20.0, (c[0], c[1] + dy, b.hi[2] - 20.0), (0, 0, 1)) for dy in (-11.5, 11.5)]
                sh = occ.fuse_many([body, *glands])
            elif b.material in ("rubber", "vent") or b.material == "connector":
                d = min(b.size[0], b.size[1])
                sh = occ.cyl(d / 2, b.size[2], (c[0], c[1], b.lo[2]), (0, 0, 1))
            elif b.material == "shunt":
                sh = occ.box(b.lo, (b.hi[0], b.hi[1], b.lo[2] + 2.0))
            else:
                sh = occ.box(b.lo, b.hi)
            B.append(Body(b.name, sh, b.material, b.group, b.explode))
    for c in L.cables:
        if c["name"].startswith("strip"):
            P_ = c["pts"]
            segs = [occ.box(np.minimum(a, b_) - [0.6, 0.6, 0], np.maximum(a, b_) + [0.6, 0.6, 20.0])
                    for a, b_ in zip(P_[:-1], P_[1:], strict=True)]
            B.append(Body(c["name"], occ.fuse_many(segs), "copper_ni", "cable", (0, -60, 20)))
        elif c["name"].startswith("hvil_"):
            P_ = c["pts"]
            segs = [occ.box(np.minimum(a, b_) - [1.2, 1.2, 1.2], np.maximum(a, b_) + [1.2, 1.2, 1.2])
                    for a, b_ in zip(P_[:-1], P_[1:], strict=True)]
            B.append(Body(c["name"], occ.fuse_many(segs), "copper_ni", "cable", (0, 0, 40)))
        else:
            B.append(Body(c["name"], occ.pipe(c["pts"], float(c.get("radius_mm", 5.25))), "cable", "cable", (-60, 0, 260)))
    _resolve_density(B)
    return B


def enclosure_bodies(L: Layout) -> list:
    from ..parts import occ
    from .cad import Body

    p, z, y, x = L.p, L.info["z"], L.info["y"], L.info["x"]
    h, w, fw = y["half"], p["wall_t"], p["flange_w"]
    x0, x1, fz = x["x0"], x["x1"], L.info["floor_z"]
    out = []
    tub = occ.cut(occ.box((x0, -h, fz), (x1, h, z["z_top_main"])),
                  occ.box((x0 + w, -h + w, fz + p["floor_t"]), (x1 - w, h - w, z["z_top_main"] + 1)))
    out.append(Body("tub (floor + walls, TIG seams)", tub, "al5052", "enclosure", (0, 0, 0)))
    ring_out = rounded_prism(x0 - fw, x1 + fw, h + fw, z["z_flange0"], z["z_top_main"], p["flange_r"])
    ring_in = occ.box((x0 + w, -h + w, z["z_flange0"] - 1), (x1 - w, h - w, z["z_top_main"] + 1))
    out.append(Body("flange frame (TIG-welded)", occ.cut(ring_out, ring_in), "al5052", "enclosure", (0, 0, 0)))
    g_out = rounded_prism(x0 - fw, x1 + fw, h + fw, z["z_top_main"], z["z_lid0"], p["flange_r"])
    g_in = occ.box((x0 + w, -h + w, z["z_top_main"] - 1), (x1 - w, h - w, z["z_lid0"] + 1))
    out.append(Body("lid gasket", occ.cut(g_out, g_in), "gasket", "enclosure", (0, 0, 230)))
    cx0, cx1 = p["cbox_x"]
    cy = p["cbox_y"]
    lid = rounded_prism(x0 - fw, x1 + fw, h + fw, z["z_lid0"], z["z_lid1"], p["flange_r"])
    if p.get("cbox_top", z["z_lid1"]) > z["z_lid1"]:
        lid = occ.cut(lid, occ.box((cx0 + 2.5, -cy + 2.5, z["z_lid0"] - 1), (cx1 - 2.5, cy - 2.5, z["z_lid1"] + 1)))
        hat = occ.cut(occ.box((cx0, -cy, z["z_lid1"]), (cx1, cy, p["cbox_top"])),
                      occ.box((cx0 + 2.5, -cy + 2.5, z["z_lid1"] - 1), (cx1 - 2.5, cy - 2.5, p["cbox_top"] - 2.5)))
        for b in L.boxes:
            if b.group == "connector" and not b.name.startswith("HV_plug"):
                c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
                hat = occ.cut(hat, occ.cyl(min(b.size[0], b.size[1]) / 2 - 2, 10.0, (c[0], c[1], p["cbox_top"] - 5),
                                           (0, 0, 1)))
        out.append(Body("lid + connector box", occ.fuse(lid, hat), "al5052", "enclosure", (0, 0, 260)))
    else:
        for b in L.boxes:
            if b.group == "connector" and not b.name.startswith("HV_plug"):
                c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
                if b.name == "HV_connector":
                    # 36.4 x 59.0 mm rectangular cut-out in the 2.5 mm lid for the HVSL800022A16I underside boss
                    lid = occ.cut(lid, occ.box((c[0] - 18.2, c[1] - 29.5, z["z_lid0"] - 2),
                                               (c[0] + 18.2, c[1] + 29.5, z["z_lid1"] + 2)))
                else:
                    lid = occ.cut(lid, occ.cyl(min(b.size[0], b.size[1]) / 2 - 2, 10.0, (c[0], c[1], z["z_lid0"] - 2),
                                               (0, 0, 1)))
        out.append(Body("lid", lid, "al5052", "enclosure", (0, 0, 260)))
    return out
