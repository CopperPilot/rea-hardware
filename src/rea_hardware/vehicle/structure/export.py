"""Exports of the frame for other subsystems: hardpoints, tube / gusset geometry (GLB + STL) for the renderer,
frame stiffnesses and the first elastic modes (for a reduced flexible-body frame in dynamics).

Units / axes everywhere: metres (geometry) or mm (hardpoint tables, labelled), vehicle axes x forward from the rear
contact patch, y left, z up, ground z = 0. The GLB keeps these axes (it is NOT rotated to glTF's y-up): consumers
read `extras.axes` / frame_geometry.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import frame as FR
from . import loadcases as LC

MATERIAL_TAG = "powder_coated_steel"


# ----------------------------------------------------------------------------------------------- hardpoints
def hardpoints(veh: FR.Vehicle) -> dict:
    p = {k: (v * 1e3).round(2).tolist() for k, v in veh.points.items()}
    g = veh.spec["geometry"]
    d = veh.derived
    pick = lambda *ks: {k: p[k] for k in ks if k in p}  # noqa: E731
    sn = FR.shock_names(veh.spec)
    ex = veh.spec.get("export")
    if ex:  # frame-specific point groups (rev 6+): named in the frame YAML's `export` block
        groups = {k: pick(*v) for k, v in ex.items()}
    else:  # rev 4 / phase 0 names
        groups = {
            "footboard_mounts": pick("fu_L", "fu_R", "uf_L", "uf_R", "u3_L", "u3_R"),
            "seat_boot_mounts": pick("ht_L", "ht_R", "rs_L", "rs_R", "rseat_L", "rseat_R", "rmid_L", "rmid_R"),
            "pillion_pegs": pick("peg_tip_L", "peg_tip_R"),
            "tail": pick("tl_L", "tl_R", "tc_L", "tc_R"),
            "leg_shield_headlamp_mounts": pick("dtm_L", "dtm_R", "ht_gusset"),
            "nodes": pick(*[k for k in p if any(k.startswith(s) for s in ("fl", "fu", "l2", "u3", "pv", "st_",
                                                                             "ht_"))]),
        }
    top, low = np.array(p[sn["top"]]), np.array(p[sn["lower"]])
    return {
        "frame": {"name": veh.spec.get("name"), "revision": veh.spec.get("revision")},
        "units": "mm, vehicle axes (x fwd from rear contact patch, y left, z up, ground z = 0)",
        "steering_axis": {"ground_point": d["steer_axis_ground_mm"], "direction_up": np.round(d["axis"], 5).tolist(),
                          "rake_deg": g["rake_deg"], "trail_mm": round(d["trail_mm"], 1),
                          "fork_offset_mm": g["fork_offset"], "head_tube_bottom": p["ht_bot"],
                          "head_tube_top": p["ht_top"], "bearing_centres": [p["ht_bot"], p["ht_top"]],
                          "head_tube_od_id_mm": [54.0, 46.0]},
        "swingarm_pivot": {"left": p["pivot_L"], "right": p["pivot_R"], "axis": [0, 1, 0],
                           "bolt": "M12 through both lugs (lug faces at the points, bushes inboard)"},
        "shock": {"top_eye": p[sn["top"]], "lower_eye_on_swingarm": p[sn["lower"]],
                  "side": sn.get("side", "R"), "arm": sn["arm"],
                  "length_mm": round(float(np.linalg.norm(top - low)), 1),
                  "lean_from_vertical_deg": round(float(np.degrees(np.arctan2(top[0] - low[0], top[2] - low[2]))), 2)},
        "floor_z_mm": veh.spec["geometry"].get("floor_z"),
        "pack_mounts": [m for m in veh.spec["masses"]["pack"]["mounts"]],
        "pack_mount_stiffness_N_per_m": veh.spec["masses"]["pack"].get("bush_k"),
        **groups,
    }


# ----------------------------------------------------------------------------------------------- geometry
def _tube_mesh(points, r, n=20):
    import pyvista as pv

    poly = pv.lines_from_points(np.asarray(points))
    return poly.tube(radius=r, n_sides=n, capping=True).triangulate()


def _plate_mesh(outline, normal, t):
    """Extruded convex-ish polygon (fan triangulated) of thickness t (m) centred on its plane."""
    P = np.asarray(outline, float)
    nrm = np.asarray(normal, float) * t / 2
    top, bot = P + nrm, P - nrm
    n = len(P)
    V = np.vstack([top, bot])
    F = []
    for k in range(1, n - 1):
        F.append([0, k, k + 1])
        F.append([n, n + k + 1, n + k])
    for k in range(n):
        a, b = k, (k + 1) % n
        F.append([a, n + a, b])
        F.append([b, n + a, n + b])
    return V, np.array(F)


def frame_meshes(veh: FR.Vehicle, plates: list | None = None):
    """[(name, vertices (m), faces, kind)] for every welded tube, lug and gusset plate."""
    from .render import member_chains

    m = veh.model
    frame_members = [k for k, v in veh.member_meta.items() if v["frame"]]
    out = []
    for name, (chain, eids) in member_chains(veh, frame_members).items():
        sec = m.elements[eids[0]].sec
        X = m.nodes[chain]
        if sec.kind == "rect_solid":
            b, h = sec.dims
            R, _ = m._elem_data(m.elements[eids[0]])
            a = X[0]
            L = np.linalg.norm(X[-1] - X[0]) + 0.025
            ex, ey, ez = R
            corners = [a + sx * L * ex + sy * b / 2 * ey + sz * h / 2 * ez for sx in (0, 1) for sy in (-1, 1)
                       for sz in (-1, 1)]
            V = np.array(corners)
            F = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],
                          [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
            out.append((name, V, F, "lug"))
        else:
            mesh = _tube_mesh(X, sec.outer_radius)
            out.append((name, np.asarray(mesh.points), mesh.faces.reshape(-1, 4)[:, 1:], "tube"))
    for p in plates or []:
        V, F = _plate_mesh(np.asarray(p["outline_mm"]) * 1e-3, p["normal"], p["t_mm"] * 1e-3)
        out.append((p["id"], V, F, "gusset"))
    return out


def write_geometry(veh: FR.Vehicle, out_dir: Path, plates: list | None = None) -> dict:
    import trimesh

    out_dir.mkdir(parents=True, exist_ok=True)
    mat = trimesh.visual.material.PBRMaterial(name=MATERIAL_TAG, baseColorFactor=[38, 38, 40, 255],
                                              metallicFactor=0.2, roughnessFactor=0.45)
    scene = trimesh.Scene()
    allm = []
    index = []
    for name, V, F, kind in frame_meshes(veh, plates):
        tm = trimesh.Trimesh(vertices=V, faces=F, process=False)
        tm.visual = trimesh.visual.TextureVisuals(material=mat)
        tm.metadata["extras"] = {"material": MATERIAL_TAG, "kind": kind}
        scene.add_geometry(tm, node_name=name, geom_name=name)
        allm.append(trimesh.Trimesh(vertices=V, faces=F, process=False))
        index.append({"name": name, "kind": kind, "material": MATERIAL_TAG})
    scene.metadata["extras"] = {"material": MATERIAL_TAG, "axes": "x forward, y left, z up (vehicle), metres",
                                "units": "m"}
    glb = out_dir / "frame.glb"
    glb.write_bytes(scene.export(file_type="glb"))
    stl = out_dir / "frame.stl"
    trimesh.util.concatenate(allm).export(stl)
    meta = {"glb": str(glb), "stl": str(stl), "units": "m", "axes": "x forward, y left, z up (vehicle axes; "
            "not glTF y-up)", "material": {"tag": MATERIAL_TAG, "description": "e-coat + satin black polyester "
            "powder coat on steel", "baseColor_srgb": [0.15, 0.15, 0.16], "metallic": 0.2, "roughness": 0.45},
            "parts": index}
    (out_dir / "frame_geometry.json").write_text(json.dumps(meta, indent=1))
    return meta


# ----------------------------------------------------------------------------------------------- stiffness
def stiffnesses(veh: FR.Vehicle) -> dict:
    """Bare frame (with frame-mounted masses, statics only).
    - head tube vs swingarm pivots: pivot lug ends clamped; lateral force (y) and roll moment (about x) and a moment
      about the steering axis at the head tube (split over its two bearing nodes);
    - swingarm pivot vs head tube: head-tube bearing nodes clamped; forces at both pivot points together (x, y, z)
      and the pivot-axis twist (opposite vertical forces left / right)."""
    m = veh.model
    K, M = m.assemble()
    nid = veh.nid
    ht = [nid["ht_bot"], nid["ht_top"]]
    pv = [nid["pivot_L"], nid["pivot_R"]]
    a = veh.derived["axis"]
    out = {}

    def solve(F, fixed):
        return m.solve_static(F, fixed=fixed, K=K, M=M)["u"]

    fix_p = np.concatenate([6 * n + np.arange(6) for n in pv])
    F = np.zeros(m.ndof)
    for n in ht:
        F[6 * n + 1] = 500.0
    u = solve(F, fix_p)
    dy = np.mean([u[6 * n + 1] for n in ht])
    out["head_lateral_N_per_mm"] = float(1000.0 / (dy * 1e3))
    F = np.zeros(m.ndof)
    for n in ht:
        F[6 * n + 3] = 500.0
    u = solve(F, fix_p)
    rx = np.mean([u[6 * n + 3] for n in ht])
    out["head_torsion_roll_kNm_per_deg"] = float(1.0 / np.degrees(rx))
    F = np.zeros(m.ndof)
    for n in ht:
        F[6 * n + 3:6 * n + 6] = 500.0 * a
    u = solve(F, fix_p)
    rs = np.mean([u[6 * n + 3:6 * n + 6] @ a for n in ht])
    out["head_twist_about_steer_axis_kNm_per_deg"] = float(1.0 / np.degrees(rs))
    fix_h = np.concatenate([6 * n + np.arange(6) for n in ht])
    for k, lab in enumerate("xyz"):
        F = np.zeros(m.ndof)
        for n in pv:
            F[6 * n + k] = 500.0
        u = solve(F, fix_h)
        d = np.mean([u[6 * n + k] for n in pv])
        out[f"pivot_{lab}_N_per_mm"] = float(1000.0 / (d * 1e3))
    F = np.zeros(m.ndof)
    F[6 * pv[0] + 2], F[6 * pv[1] + 2] = 500.0, -500.0
    u = solve(F, fix_h)
    span = np.linalg.norm(m.nodes[pv[0]] - m.nodes[pv[1]])
    th = (u[6 * pv[0] + 2] - u[6 * pv[1] + 2]) / span
    out["pivot_axis_roll_Nm_per_deg"] = float(500.0 * span / np.degrees(th))
    F = np.zeros(m.ndof)
    F[6 * pv[0]], F[6 * pv[1]] = 500.0, -500.0
    u = solve(F, fix_h)
    th = (u[6 * pv[0]] - u[6 * pv[1]]) / span
    out["pivot_axis_yaw_Nm_per_deg"] = float(500.0 * span / np.degrees(th))
    out["note"] = ("bare welded frame with frame-mounted masses; head-tube values relative to clamped swingarm "
                   "pivots, pivot values relative to the clamped head tube (wobble / weave inputs)")
    return out


# ----------------------------------------------------------------------------------------------- modes
def write_modes(veh: FR.Vehicle, path: Path, n: int = 10) -> list:
    """First n elastic free-free modes of the bare frame + mounted masses (mass-normalised), with shapes at all
    frame nodes and at the named hardpoints, for a reduced flexible-body model."""
    import h5py

    f, phi, rows = LC.modal(veh, n=n)
    m = veh.model
    fn = veh.frame_nodes()
    named = {k: v for k, v in veh.nid.items() if v in set(fn.tolist()) or k.startswith(("pivot", "shock_top"))}
    with h5py.File(path, "w") as h:
        h.attrs["units"] = "SI (m, kg); vehicle axes x fwd, y left, z up; mass-normalised shapes"
        h.attrs["model"] = "bare welded frame + frame-mounted masses (pack on its mounts), free-free"
        h["frame_nodes_xyz"] = m.nodes[fn]
        h["frame_node_ids"] = fn
        h["f_Hz"] = np.array([r["f_Hz"] for r in rows])
        h["description"] = np.array([r["description"] for r in rows], dtype="S")
        h["phi_frame_nodes"] = np.stack([phi[:, r["index"]].reshape(-1, 6)[fn] for r in rows])  # (n, nodes, 6)
        g = h.create_group("hardpoints")
        for k, nd in named.items():
            g[k] = np.stack([phi[:, r["index"]].reshape(-1, 6)[nd] for r in rows])
            g[k].attrs["xyz_m"] = m.nodes[nd]
    return rows
