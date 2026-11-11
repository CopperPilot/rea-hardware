"""OCP geometry of the pack (rea_hardware.vehicle.parts.occ), mass properties from the solids, STEP / GLB / STL.

Bodies are modelled in vehicle coordinates (mm) at the installed position. Bought parts are envelopes with an
"equivalent density" so the solid's mass equals the datasheet (or estimated) mass; custom parts use real material
densities. Not modelled in CAD (added as listed items): fasteners / rivet nuts / sealant, sense harness and
thermistors.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..parts import occ
from . import components as K
from . import layout as LY

# density g/cm3, base colour (linear RGB 0-1), metallic, roughness
MATERIALS = {
    "al5052":    (2.68, (0.62, 0.64, 0.67), 0.85, 0.38, "5052-H32 sheet, clear anodised (JLCCNC sheet metal)"),
    "al6061":    (2.70, (0.70, 0.71, 0.73), 0.9, 0.3, "6061-T6 spacer"),
    "cell":      (None, (0.06, 0.20, 0.38), 0.1, 0.45, "P45B cell (density set so the cell is 67.5 g)"),
    "pc_fr":     (1.20, (0.10, 0.10, 0.11), 0.0, 0.6, "cell holder, UL 94 V-0 PC (or MJF PA12-FR for prototypes)"),
    "fr4":       (1.85, (0.55, 0.60, 0.22), 0.0, 0.5, "FR-4 segment wall / HV barrier"),
    "copper_ni": (8.90, (0.80, 0.78, 0.74), 1.0, 0.3, "nickel-plated C11000 copper plate 0.5 mm"),
    "nickel":    (8.89, (0.72, 0.72, 0.70), 1.0, 0.35, "Ni201 fuse tab 0.2 mm"),
    "pad":       (2.8, (0.85, 0.45, 0.20), 0.0, 0.8, "silicone gap pad / insulating thermal pad (density estimate)"),
    "gasket":    (0.45, (0.15, 0.15, 0.15), 0.0, 0.9, "closed-cell silicone sponge gasket"),
    "rubber":    (1.20, (0.05, 0.05, 0.05), 0.0, 0.9, "NR / CR mount"),
    "steel":     (7.85, (0.16, 0.16, 0.17), 0.2, 0.45, "SS400 frame-side mount bracket (frame fab pack)"),
    "pcb":       (None, (0.05, 0.35, 0.15), 0.0, 0.5, "BMS board"),
    "contactor": (None, (0.12, 0.12, 0.13), 0.2, 0.5, "LEV100"),
    "fuse":      (None, (0.85, 0.80, 0.70), 0.3, 0.4, "FWX-150A"),
    "relay":     (None, (0.15, 0.15, 0.25), 0.1, 0.5, "precharge relay"),
    "resistor":  (None, (0.75, 0.75, 0.78), 0.9, 0.3, "precharge resistor"),
    "shunt":     (None, (0.78, 0.55, 0.30), 1.0, 0.3, "shunt"),
    "msd":       (None, (0.95, 0.45, 0.05), 0.0, 0.5, "maintenance plug (orange)"),
    "connector": (None, (0.95, 0.45, 0.05), 0.0, 0.5, "HV / LV connectors (orange HV)"),
    "vent":      (None, (0.85, 0.85, 0.85), 0.0, 0.6, "GORE vent"),
    "cable":     (3.35, (0.95, 0.45, 0.05), 0.0, 0.6, "25 mm2 silicone cable (0.29 kg/m equivalent)"),
}
EQUIV_MASS = {  # bought-part envelopes: mass the solid must carry (kg)
    "contactor": K.AIR["mass_kg"], "fuse": K.FUSE["mass_kg"], "relay": K.PRECHARGE_RELAY["mass_kg"],
    "resistor": K.PRECHARGE_RESISTOR["mass_kg"], "shunt": K.SHUNT["mass_kg"], "msd": K.MSD["mass_kg"],
    "connector": K.HV_CONNECTOR["mass_kg"], "vent": K.VENT["mass_kg"], "pcb": K.BMS["mass_kg"],
}


@dataclass
class Body:
    name: str
    shape: object
    material: str
    group: str
    explode: tuple = (0.0, 0.0, 0.0)
    density: float | None = None  # g/cm3, resolved


def _box(b: LY.Box):
    return occ.box(b.lo, b.hi)


def _hex(cx, cz, inr, y0, t):
    """Pointy-top hexagon (Voronoi cell of the row-along-x hex lattice) in the x-z plane, extruded y0..y0+t."""
    R = inr / math.cos(math.pi / 6)
    pts = [(cx + R * math.cos(math.radians(90 + 60 * k)), -(cz + R * math.sin(math.radians(90 + 60 * k))))
           for k in range(6)]
    return occ.prism(pts, t, occ.ax2((0, y0, 0), (0, 1, 0), (1, 0, 0)))


def build_bodies(L: LY.Layout, detail: bool = True) -> list[Body]:
    p, zs, ys, xs = L.p, L.info["z"], L.info["y"], L.info["x"]
    B: list[Body] = []
    r_cell = K.CELL["d_mm"] / 2
    h_cell = K.CELL["h_mm"]
    # ---------------------------------------------------------------- cells
    for s in LY.SLAB_ORDER:
        cells = [occ.cyl_c(r_cell, h_cell, tuple(c), (0, 1, 0)) for c in L.cells[L.slab == s]]
        B.append(Body(f"cells {s}", occ.compound(cells), "cell", "cells", (0, 0, 0)))
    # ---------------------------------------------------------------- holders (pockets through the plate)
    for b in L.boxes_in("holder"):
        sh = _box(b)
        if b.material == "pc_fr":
            lo, hi = np.asarray(b.lo), np.asarray(b.hi)
            tools = []
            for (x, yc, z) in L.cells:
                if lo[0] - r_cell < x < hi[0] + r_cell and lo[2] - r_cell < z < hi[2] + r_cell and \
                        lo[1] - 40 < yc < hi[1] + 40:
                    tools.append(occ.cyl_c(10.9, hi[1] - lo[1] + 2, (x, 0.5 * (lo[1] + hi[1]), z), (0, 1, 0)))
            sh = occ.cut_many(sh, tools) if detail and tools else sh
        B.append(Body(b.name, sh, b.material, "holder", (0, 0, 0)))
    # ---------------------------------------------------------------- tabs and plates
    t_pl, t_tab = p["plate_t"], p["tab_t"]
    tabs = {s: [] for s in LY.SLAB_ORDER}
    for pl in L.plates:
        sgn = pl["face_sign"]
        y_tab = pl["y"] + (0 if sgn > 0 else -t_tab)
        y_pl = pl["y"] + (t_tab if sgn > 0 else -t_tab - t_pl)
        idx = pl["cells"]
        pieces = []
        P2 = L.cells[idx][:, [0, 2]]
        for k, i in enumerate(idx):
            x, _, z = L.cells[i]
            tabs[pl["slab"]].append(occ.box((x - 4, y_tab, z - 4), (x + 4, y_tab + t_tab, z + 9)))
            if detail:
                pieces.append(_hex(x, z, p["pitch"] / 2 - 0.75, y_pl, t_pl))
                d = np.linalg.norm(P2 - P2[k], axis=1)
                for m_ in np.where((d > 1) & (d < 1.1 * p["pitch"]))[0]:
                    if m_ > k:
                        mid = 0.5 * (P2[k] + P2[m_])
                        u = (P2[m_] - P2[k]) / d[m_]
                        ang = math.degrees(math.atan2(u[1], u[0]))
                        bar = occ.box((-3.0, y_pl, -5.0), (3.0, y_pl + t_pl, 5.0))
                        R = occ.rot((0, 1, 0), -ang)
                        bar = occ.transform(occ.translate(bar, (0, 0, 0)), R, (0, 0, 0))
                        pieces.append(occ.translate(bar, (mid[0], 0, mid[1])))
        if detail:
            plate = occ.fuse_many(pieces)
            holes = [occ.cyl_c(5.0, 4 * t_pl, (L.cells[i][0], y_pl + t_pl / 2, L.cells[i][2]), (0, 1, 0)) for i in idx]
            plate = occ.cut_many(plate, holes)
        else:
            zz, xx = L.cells[idx, 2], L.cells[idx, 0]
            plate = occ.box((xx.min() - 10, y_pl, zz.min() - 10), (xx.max() + 10, y_pl + t_pl, zz.max() + 10))
        B.append(Body(f"plate {pl['slab']}{'+' if sgn > 0 else '-'}y {pl['net']}", plate, "copper_ni", "busbar",
                      (0, 0, 0)))
    for s in LY.SLAB_ORDER:
        B.append(Body(f"fuse tabs {s}", occ.compound(tabs[s]), "nickel", "busbar", (0, 0, 0)))
    # ---------------------------------------------------------------- pads
    x0c, x1c = xs["cell_x0"] - p["holder_border"], xs["cell_x1"] + p["holder_border"]
    zf = p["floor_z"] + p["floor_t"]
    B.append(Body("floor gap pad", occ.box((x0c, -ys["half"] + p["wall_t"], zf), (x1c, ys["half"] - p["wall_t"],
                                                                                   zf + p["pad"])),
                  "pad", "pad", (0, 0, 0)))
    for sgn in (1, -1):
        y_in = sgn * (ys["half"] - p["wall_t"])
        y_pad = (y_in - sgn * p["side_pad"], y_in)
        for k, (lo, hi) in enumerate(LY._notch_split((x0c, min(y_pad), zf), (x1c, max(y_pad), zs["z_top_main"]), p)):
            B.append(Body(f"side pad {'+' if sgn > 0 else '-'}y {k}", occ.box(lo, hi), "pad", "pad", (0, 0, 0)))
    # ---------------------------------------------------------------- enclosure
    B += enclosure_bodies(L)
    # ---------------------------------------------------------------- switchgear, BMS, connectors, mounts
    for b in L.boxes:
        if b.group in ("switchgear", "bms", "connector", "mount"):
            if b.material in ("contactor",):
                c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
                body = occ.box(b.lo, (b.hi[0], b.hi[1], b.hi[2] - 10))
                for dy in (-12, 12):
                    body = occ.fuse(body, occ.cyl(5.0, 10.0, (c[0], c[1] + dy, b.hi[2] - 10), (0, 0, 1)))
                sh = body
            elif b.material == "fuse":
                c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
                sh = occ.cyl_c(15.5, 58.0, c, (0, 1, 0))
                sh = occ.fuse(sh, occ.box((c[0] - 9, b.lo[1], c[2] - 1.5), (c[0] + 9, b.hi[1], c[2] + 1.5)))
            elif b.material in ("rubber", "al6061", "msd", "vent"):
                c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
                d = min(b.size[0], b.size[1])
                sh = occ.cyl(d / 2, b.size[2], (c[0], c[1], b.lo[2]), (0, 0, 1))
            elif b.material == "connector" and b.name.startswith("HV"):
                c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
                sh = occ.fuse(occ.box((b.hi[0] - 8, b.lo[1], b.lo[2]), b.hi),
                              occ.cyl(12.0, b.size[0] - 8, (b.lo[0], c[1], c[2]), (1, 0, 0)))
            elif b.material == "shunt":
                sh = occ.box(b.lo, (b.hi[0], b.hi[1], b.lo[2] + 2.0))
            else:
                sh = _box(b)
            B.append(Body(b.name, sh, b.material, b.group, b.explode))
    for c in L.cables:
        B.append(Body(c["name"], occ.pipe(c["pts"], 5.25), "cable", "cable", (0, 0, 0)))
    _resolve_density(B)
    return B


def _notch_voids(L: LY.Layout, grow: float = 0.0, ztop: float = 600.0) -> list:
    p, ys = L.p, L.info["y"]
    n0, n1 = p["notch_x"]
    out = []
    for sgn in (1, -1):
        ya, yb = sgn * (p["notch_y"] - grow), sgn * (ys["half"] + p["flange_w"] + 5)
        out.append(occ.box((n0 - grow, min(ya, yb), p["notch_z"] - grow), (n1 + grow, max(ya, yb), ztop)))
    return out


def enclosure_bodies(L: LY.Layout) -> list[Body]:
    p, zs, ys, xs = L.p, L.info["z"], L.info["y"], L.info["x"]
    h, w, fw = ys["half"], p["wall_t"], p["flange_w"]
    x0, x1 = xs["x0"], xs["x1"]
    zb, zt = p["floor_z"], zs["z_top_main"]
    out = []
    # tub: outer minus inner minus notch; HV pass-through opening in the rear wall
    outer = occ.cut_many(occ.box((x0, -h, zb), (x1, h, zt)), _notch_voids(L))
    inner = occ.cut_many(occ.box((x0 + w, -h + w, zb + p["floor_t"]), (x1 - w, h - w, zt + 5)), _notch_voids(L, w))
    tub = occ.cut(outer, inner)
    tub = occ.cut(tub, occ.box((x0 - 1, -p["hv_y"] + 12, p["hv_floor_z"] + 12), (x0 + w + 1, p["hv_y"] - 12, zt - 14)))
    out.append(Body("tub (floor + walls)", tub, "al5052", "enclosure", (0, 0, 0)))
    # outward lid flange (on the tub) and the gasket ring
    foot = occ.cut_many(occ.box((x0, -h - fw, zs["z_flange0"]), (x1, h + fw, zt)), _notch_voids(L))
    opening = occ.cut_many(occ.box((x0 + w, -h + w, zs["z_flange0"] - 1), (x1 - w, h - w, zt + 1)), _notch_voids(L, w))
    flange = occ.cut(foot, opening)
    out.append(Body("tub lid flange", flange, "al5052", "enclosure", (0, 0, 0)))
    g_foot = occ.cut_many(occ.box((x0, -h - fw, zt), (x1, h + fw, zs["z_lid0"])), _notch_voids(L))
    g_open = occ.cut_many(occ.box((x0 + w, -h + w, zt - 1), (x1 - w, h - w, zs["z_lid0"] + 1)), _notch_voids(L, w))
    out.append(Body("lid gasket", occ.cut(g_foot, g_open), "gasket", "enclosure", (0, 0, 120)))
    # lid with the hump hat
    hx0, hx1 = p["hump_x"]
    lid = occ.cut_many(occ.box((x0, -h - fw, zs["z_lid0"]), (x1, h + fw, zs["z_lid1"])), _notch_voids(L))
    lid = occ.cut(lid, occ.box((hx0 + w, -h + w, zs["z_lid0"] - 1), (hx1 - w, h - w, zs["z_lid1"] + 1)))
    hat = occ.cut(occ.box((hx0, -h, zs["z_lid0"]), (hx1, h, zs["z_hump_top"])),
                  occ.box((hx0 + w, -h + w, zs["z_lid0"] - 1), (hx1 - w, h - w, zs["z_hump_in"])))
    lid = occ.fuse(lid, hat)
    out.append(Body("lid + hump", lid, "al5052", "enclosure", (0, 0, 180)))
    # HV bay box (open toward the tub) and its tower lid
    hy, hz0, tx1, ttop = p["hv_y"], p["hv_floor_z"], p["hv_tower_x1"], p["hv_tower_top"]
    hx = p["hv_x0"]
    hv_out = occ.fuse(occ.box((hx, -hy, hz0), (x0, hy, zs["z_lid1"])), occ.box((hx, -hy, hz0), (tx1, hy, ttop - 2.5)))
    hv_in = occ.fuse(occ.box((hx + w, -hy + w, hz0 + p["floor_t"]), (x0 + 1, hy - w, zs["z_lid1"] - w)),
                     occ.box((hx + w, -hy + w, hz0 + p["floor_t"]), (tx1 - w, hy - w, ttop)))
    hv = occ.cut(hv_out, hv_in)
    for b in L.boxes:  # connector cut-outs in the tower rear wall
        if b.name.startswith(("HV_TS", "LV_")):
            c = 0.5 * (np.asarray(b.lo) + np.asarray(b.hi))
            hv = occ.cut(hv, occ.cyl(10.0, 10.0, (hx - 2, c[1], c[2]), (1, 0, 0)))
    out.append(Body("HV bay box", hv, "al5052", "enclosure", (-120, 0, 0)))
    tl = occ.box((hx, -hy, ttop - 2.5), (tx1, hy, ttop))
    out.append(Body("HV bay tower lid", tl, "al5052", "enclosure", (-120, 0, 200)))
    return out


def _resolve_density(B: list[Body]):
    """Real density for custom materials; for bought envelopes the density that gives the catalogue mass; the cell
    density so one cell is 67.5 g."""
    vol_by_mat: dict[str, float] = {}
    for b in B:
        vol_by_mat.setdefault(b.material, 0.0)
        vol_by_mat[b.material] += occ.volume(b.shape)
    v_cell = math.pi * (K.CELL["d_mm"] / 2) ** 2 * K.CELL["h_mm"]
    for b in B:
        rho = MATERIALS[b.material][0]
        if b.material == "cell":
            rho = K.CELL["mass_kg"] * 1e3 / (v_cell * 1e-3)
        elif rho is None:
            rho = EQUIV_MASS[b.material] * 1e3 / (occ.volume(b.shape) * 1e-3)
        b.density = rho


def mass_properties(B: list[Body]) -> dict:
    """Mass (kg), CoM (mm, vehicle), inertia about the CoM (kg m^2, vehicle axes), per body masses."""
    rows = []
    for b in B:
        v, c, j = occ.props_arrays(occ.volume_props(b.shape))
        rho = b.density * 1e-6  # kg/mm3
        rows.append((b, v * rho, c, j * rho))
    m = sum(r[1] for r in rows)
    com = sum(r[1] * r[2] for r in rows) / m
    J = np.zeros((3, 3))
    for _, mi, ci, ji in rows:
        d = ci - com
        J += ji + mi * (float(d @ d) * np.eye(3) - np.outer(d, d))
    return {"mass_kg": m, "com_mm": com, "inertia_kgm2": J * 1e-6,
            "bodies": [{"name": b.name, "material": b.material, "group": b.group, "kg": mi} for b, mi, _, _ in rows]}


def export(B: list[Body], out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    paths["step"] = str(occ.write_step_coloured([(b.name, b.shape, MATERIALS[b.material][1]) for b in B],
                                                out / "battery_pack.step", name="mushak_battery_16S14P"))
    paths["glb"] = str(write_glb(B, out / "battery_pack.glb"))
    closed = [b for b in B if b.group in ("enclosure", "mount", "connector") and "gasket" not in b.name]
    occ.write_stl([b.shape for b in closed], out / "assembly_vehicle.stl", tol=0.3)
    paths["assembly_vehicle_stl"] = str(out / "assembly_vehicle.stl")
    occ.write_stl([b.shape for b in B], out / "battery_pack_full.stl", tol=0.3)
    paths["full_stl"] = str(out / "battery_pack_full.stl")
    (out / "battery_pack_bodies.json").write_text(json.dumps(
        [{"name": b.name, "material": b.material, "group": b.group, "explode_mm": list(b.explode),
          "density_g_cm3": round(b.density, 4), "note": MATERIALS[b.material][4]} for b in B], indent=1))
    return paths


def write_glb(B: list[Body], path: Path, tol: float = 0.3) -> Path:
    """glTF binary in metres, y-up (x_gl = x, y_gl = z, z_gl = -y), PBR per body."""
    import trimesh
    from trimesh.visual.material import PBRMaterial

    scene = trimesh.Scene()
    R = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
    for b in B:
        v, f = occ.triangles(b.shape, tol)
        if len(f) == 0:
            continue
        _, col, met, rough, _ = MATERIALS[b.material]
        mesh = trimesh.Trimesh(vertices=(v @ R.T) * 1e-3, faces=f, process=True)
        mesh.visual = trimesh.visual.TextureVisuals(material=PBRMaterial(
            name=b.material, baseColorFactor=[*col, 1.0], metallicFactor=met, roughnessFactor=rough))
        scene.add_geometry(mesh, node_name=b.name, geom_name=b.name)
    scene.metadata["extras"] = {"axes": "glTF y-up; vehicle x forward, y left, z up mapped x->x, z->y, y->-z",
                                "units": "m"}
    path.write_bytes(scene.export(file_type="glb"))
    return path
