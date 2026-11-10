"""Engineering-view MP4s of the beam FEM results (pyvista, off-screen).

- load-case films: the frame drawn as real tubes, deformed (exaggerated, scale printed on screen) and coloured
  by von Mises stress with a colour bar; running gear, wheels and pack drawn as light ghosts; applied contact
  forces as arrows. The deformation breathes 0 -> full -> 0 while the camera orbits.
- mode films: mode shape oscillating, coloured by relative modal displacement.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

from . import frame as FR

W, H = 1280, 720
BG = "#f4f1ea"
FPS = 30


def _pv():
    import pyvista as pv

    pv.OFF_SCREEN = True
    if not os.environ.get("DISPLAY") and os.name == "posix":
        try:
            pv.start_xvfb()
        except Exception:  # noqa: BLE001
            pass
    return pv


def member_chains(veh: FR.Vehicle, members=None):
    """Ordered node chains per member (members are meshed as consecutive elements)."""
    m = veh.model
    out = {}
    for name, eids in veh.member_elems.items():
        if members is not None and name not in members:
            continue
        chain = [m.elements[eids[0]].i]
        for e in eids:
            el = m.elements[e]
            if el.i != chain[-1]:  # new segment that does not continue the chain (should not happen)
                chain.append(el.i)
            chain.append(el.j)
        out[name] = (np.array(chain), eids)
    return out


def tubes_polydata(veh: FR.Vehicle, chains, disp: np.ndarray | None, scale: float, node_scalar=None,
                   elem_scalar=None, n_sides=18):
    """One tube mesh for many members. disp: (n_nodes, 3) m; scalars carried as point data 's'."""
    pv = _pv()
    m = veh.model
    pts, lines, rad, sca = [], [], [], []
    off = 0
    for chain, eids in chains.values():
        X = m.nodes[chain] + (scale * disp[chain] if disp is not None else 0.0)
        r = m.elements[eids[0]].sec.outer_radius
        pts.append(X)
        lines.append(np.r_[len(chain), off + np.arange(len(chain))])
        rad.append(np.full(len(chain), r))
        if elem_scalar is not None:
            # node value = max of the adjacent element-end values along the chain
            s = np.zeros(len(chain))
            for k, e in enumerate(eids):
                s[k] = max(s[k], elem_scalar[e, 0])
                s[k + 1] = max(s[k + 1], elem_scalar[e, 1])
            sca.append(s)
        elif node_scalar is not None:
            sca.append(node_scalar[chain])
        else:
            sca.append(np.zeros(len(chain)))
        off += len(chain)
    poly = pv.PolyData(np.vstack(pts), lines=np.concatenate(lines))
    poly["radius"] = np.concatenate(rad)
    poly["s"] = np.concatenate(sca)
    tube = poly.tube(scalars="radius", absolute=True, n_sides=n_sides, capping=True)
    return tube


def _wheel_ghosts(veh: FR.Vehicle):
    pv = _pv()
    g = veh.spec["geometry"]
    out = []
    for wc, R in (("fwc", g["front_tyre_radius"]), ("rwc", g["rear_tyre_radius"])):
        c = veh.points[wc]
        R = R * 1e-3
        tor = pv.ParametricTorus(ringradius=R - 0.045, crosssectionradius=0.045).rotate_x(90, inplace=False)
        out.append(tor.translate(c, inplace=False))
    return out


def _pack_ghost(veh: FR.Vehicle, disp=None, scale=0.0):
    pv = _pv()
    pk = veh.spec["masses"]["pack"]
    c = np.asarray(pk["at"], float) * 1e-3
    if disp is not None and "pack_cg" in veh.nid:
        c = c + scale * disp[veh.nid["pack_cg"]]
    b = np.asarray(pk["box"], float) * 1e-3
    return pv.Box(bounds=(c[0] - b[0] / 2, c[0] + b[0] / 2, c[1] - b[1] / 2, c[1] + b[1] / 2, c[2] - b[2] / 2,
                          c[2] + b[2] / 2))


def _setup(pl, focus):
    pl.set_background(BG)
    pl.enable_anti_aliasing("ssaa")
    pl.camera.focal_point = focus
    pl.camera.up = (0, 0, 1)


def _orbit(pl, focus, az_deg, el_deg=22.0, dist=3.0):
    a, e = np.radians(az_deg), np.radians(el_deg)
    pos = np.asarray(focus) + dist * np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    pl.camera.position = pos
    pl.camera.focal_point = focus
    pl.camera.up = (0, 0, 1)


def nice_scale(max_disp_m: float, target_m: float = 0.06) -> float:
    if max_disp_m <= 0:
        return 1.0
    raw = target_m / max_disp_m
    for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000):
        if s >= raw * 0.75:
            return float(s)
    return float(round(raw))


def render_case(veh: FR.Vehicle, res, elastic_U: np.ndarray, out_path: Path, title: str, subtitle: str,
                clim=(0.0, 215.0), seconds=6.0, frame_png: Path | None = None, arrows=None, az0=-125.0):
    """Deformed frame coloured by von Mises (MPa). elastic_U: (n, 3) m, rigid motion removed."""
    pv = _pv()
    frame_members = [k for k, v in veh.member_meta.items() if v["frame"]]
    gear_members = [k for k, v in veh.member_meta.items() if not v["frame"]]
    chains_f = member_chains(veh, frame_members)
    chains_g = member_chains(veh, gear_members)
    fn = veh.frame_nodes()
    maxd = np.linalg.norm(elastic_U[fn], axis=1).max()
    scale = nice_scale(maxd)
    vm = res.stress["vm"] / 1e6
    ghost_frame = tubes_polydata(veh, chains_f, None, 0.0)
    ghost_gear = tubes_polydata(veh, chains_g, None, 0.0)
    wheels = _wheel_ghosts(veh)
    pack = _pack_ghost(veh)
    ground = pv.Plane(center=(0.55, 0, 0), direction=(0, 0, 1), i_size=2.6, j_size=1.4, i_resolution=26,
                      j_resolution=14)
    focus = np.array([0.6, 0.0, 0.40])
    pl = pv.Plotter(off_screen=True, window_size=(W, H))
    _setup(pl, focus)
    pl.open_movie(str(out_path), framerate=FPS, quality=8)
    pl.add_mesh(ground, color="#d9d4c7", style="wireframe", line_width=1, opacity=0.6)
    pl.add_mesh(ghost_gear, color="#9a9a9a", opacity=0.35, smooth_shading=True)
    for w in wheels:
        pl.add_mesh(w, color="#4a4a4a", opacity=0.18, smooth_shading=True)
    pl.add_mesh(pack, color="#3a6ea5", opacity=0.15)
    pl.add_mesh(ghost_frame, color="#555555", opacity=0.12)
    if arrows:
        for start, vec, _label in arrows:
            L = np.linalg.norm(vec)
            if L < 1e-9:
                continue
            pl.add_mesh(pv.Arrow(start=start, direction=vec, scale=float(L), tip_length=0.25, tip_radius=0.08,
                                 shaft_radius=0.03), color="#c0392b")
    pl.add_text(title, position="upper_left", font_size=13, color="#222222")
    pl.add_text(subtitle, position="lower_left", font_size=10, color="#333333")
    pl.add_text(f"frame deformation x{scale:g} (rigid motion removed; max {maxd * 1e3:.1f} mm)\n"
                "ghosts: undeformed frame, fork, swingarm, wheels, pack.  arrows: applied forces (100 mm per kN)",
                position=(12, H - 80), font_size=10, color="#444444")
    n = int(seconds * FPS)
    sargs = dict(title="von Mises [MPa]", color="#222222", fmt="%.0f", n_labels=6, vertical=True,
                 position_x=0.88, position_y=0.2, height=0.6, width=0.05, title_font_size=14, label_font_size=12)
    for k in range(n):
        t = k / n
        amp = 0.5 * (1 - np.cos(2 * np.pi * 1.5 * t)) if t < 2 / 3 else 1.0
        tube = tubes_polydata(veh, chains_f, elastic_U, scale * amp, elem_scalar=vm)
        pl.add_mesh(tube, scalars="s", cmap="turbo", clim=clim, name="frame", smooth_shading=True,
                    scalar_bar_args=sargs, show_scalar_bar=(k == 0))
        _orbit(pl, focus, az_deg=az0 + np.sign(-az0) * 70 * t, el_deg=20 + 8 * np.sin(np.pi * t))
        pl.write_frame()
        if frame_png is not None and k == int(0.8 * n):
            pl.screenshot(str(frame_png))
    pl.close()
    return scale


def render_mode(veh: FR.Vehicle, phi: np.ndarray, f_hz: float, out_path: Path, title: str, subtitle: str,
                seconds=6.0, frame_png: Path | None = None, target_mm=60.0):
    pv = _pv()
    U = np.column_stack([phi[k::6] for k in range(3)])
    frame_members = [k for k, v in veh.member_meta.items() if v["frame"]]
    chains = member_chains(veh, frame_members)
    other = [k for k in veh.member_meta if k not in frame_members]
    chains_o = member_chains(veh, other) if other else {}
    allnodes = np.unique(np.concatenate([c for c, _ in chains.values()]))
    maxd = np.linalg.norm(U[allnodes], axis=1).max()
    U = U / maxd  # unit max displacement on the drawn structure
    mag = np.linalg.norm(U, axis=1)
    ghost = tubes_polydata(veh, chains, None, 0.0)
    focus = np.array([0.6, 0.0, 0.45])
    pl = pv.Plotter(off_screen=True, window_size=(W, H))
    _setup(pl, focus)
    pl.open_movie(str(out_path), framerate=FPS, quality=8)
    ground = pv.Plane(center=(0.55, 0, 0), direction=(0, 0, 1), i_size=2.6, j_size=1.4, i_resolution=26,
                      j_resolution=14)
    pl.add_mesh(ground, color="#d9d4c7", style="wireframe", line_width=1, opacity=0.6)
    pl.add_mesh(ghost, color="#555555", opacity=0.12)
    pl.add_text(title, position="upper_left", font_size=13, color="#222222")
    pl.add_text(subtitle, position="lower_left", font_size=10, color="#333333")
    pl.add_text(f"amplitude exaggerated to {target_mm:.0f} mm peak; blue box: pack (rigid body on bushings)",
                position=(12, H - 60), font_size=10, color="#444444")
    sargs = dict(title="|modal displacement| (norm.)", color="#222222", fmt="%.1f", n_labels=6, vertical=True,
                 position_x=0.88, position_y=0.2, height=0.6, width=0.05, title_font_size=14, label_font_size=12)
    n = int(seconds * FPS)
    cycles = 3
    amp_m = target_mm * 1e-3
    for k in range(n):
        t = k / n
        s = np.sin(2 * np.pi * cycles * t)
        tube = tubes_polydata(veh, chains, U, amp_m * s, node_scalar=mag)
        pl.add_mesh(tube, scalars="s", cmap="viridis", clim=(0, 1), name="frame", smooth_shading=True,
                    scalar_bar_args=sargs, show_scalar_bar=(k == 0))
        if chains_o:
            tg = tubes_polydata(veh, chains_o, U, amp_m * s)
            pl.add_mesh(tg, color="#9a9a9a", opacity=0.5, name="gear")
        if "pack_cg" in veh.nid:
            pl.add_mesh(_pack_ghost(veh, U, amp_m * s), color="#3a6ea5", opacity=0.25, name="pack")
        _orbit(pl, focus, az_deg=-125 + 70 * t, el_deg=22)
        pl.write_frame()
        if frame_png is not None and k == int(n * 0.25 / cycles):  # first positive peak
            pl.screenshot(str(frame_png))
    pl.close()


def _plates_polydata(plates):
    import pyvista as pv

    from .export import _plate_mesh

    meshes = []
    for p in plates or []:
        V, F = _plate_mesh(np.asarray(p["outline_mm"]) * 1e-3, p["normal"], p["t_mm"] * 1e-3)
        meshes.append(pv.PolyData(V, np.c_[np.full(len(F), 3), F].ravel()))
    return meshes


def render_fatigue_map(veh: FR.Vehicle, welds: list, out_png: Path, title: str, subtitle: str,
                       out_mp4: Path | None = None, plates=None,
                       views=((-125.0, 22.0), (125.0, 22.0), (-90.0, 5.0), (-160.0, 60.0)), seconds=8.0):
    """Frame coloured by log10(weld life, km) at the worst corner of the tyre band (nodes away from welds show the
    1e7 km cap). ``welds``: rows with xyz_mm, life_worst_km, weld_id. 2 x 2 still + optional orbit MP4."""
    pv = _pv()
    import matplotlib

    m = veh.model
    frame_members = [k for k, v in veh.member_meta.items() if v["frame"]]
    chains = member_chains(veh, frame_members)
    cap = 7.0
    s = np.full(len(m.nodes), cap)
    P = np.array([w["xyz_mm"] for w in welds]) * 1e-3
    lv = np.log10(np.clip([w["life_worst_km"] for w in welds], 1.0, 10**cap))
    for nd in veh.frame_nodes():
        d = np.linalg.norm(P - m.nodes[nd], axis=1)
        near = d < 0.07
        if near.any():
            wgt = np.clip(1 - d[near] / 0.07, 0, 1)
            s[nd] = min(cap, np.min(lv[near] + (cap - lv[near]) * (1 - wgt)))
    tube = tubes_polydata(veh, chains, None, 0.0, node_scalar=s)
    cmap = matplotlib.colormaps["RdYlGn"]
    clim = (4.0, 7.0)
    sargs = dict(title="weld life log10(km)", color="#222222", fmt="%.1f", n_labels=4, vertical=True,
                 position_x=0.88, position_y=0.2, height=0.6, width=0.05, title_font_size=14, label_font_size=12)
    worst = sorted(welds, key=lambda w: w["life_worst_km"])[:5]
    focus = np.array([0.55, 0.0, 0.45])
    plates_pd = _plates_polydata(plates)

    def scene(pl, az, el, bar=True):
        _setup(pl, focus)
        ground = pv.Plane(center=(0.55, 0, 0), direction=(0, 0, 1), i_size=2.6, j_size=1.4, i_resolution=26,
                          j_resolution=14)
        pl.add_mesh(ground, color="#d9d4c7", style="wireframe", line_width=1, opacity=0.6)
        pl.add_mesh(tube, scalars="s", cmap=cmap, clim=clim, smooth_shading=True, show_scalar_bar=bar,
                    scalar_bar_args=sargs)
        for pd in plates_pd:
            pl.add_mesh(pd, color="#6f6f6f", opacity=0.9)
        for w in _wheel_ghosts(veh):
            pl.add_mesh(w, color="#4a4a4a", opacity=0.12)
        pts = np.array([w["xyz_mm"] for w in worst]) * 1e-3
        labels = [f"{w['weld_id']} {w['life_worst_km'] / 1e3:,.0f}k km" for w in worst]
        pl.add_point_labels(pts, labels, font_size=11, point_size=8, point_color="#c0392b", text_color="#111111",
                            shape_opacity=0.6, always_visible=True)
        _orbit(pl, focus, az_deg=az, el_deg=el, dist=2.6)

    pl = pv.Plotter(off_screen=True, window_size=(W * 2, H * 2), shape=(2, 2))
    for k, (az, el) in enumerate(views[:4]):
        pl.subplot(k // 2, k % 2)
        scene(pl, az, el, bar=(k == 0))
        if k == 0:
            pl.add_text(title, position="upper_left", font_size=12, color="#222222")
            pl.add_text(subtitle, position="lower_left", font_size=9, color="#333333")
    pl.screenshot(str(out_png))
    pl.close()
    if out_mp4 is not None:
        pl = pv.Plotter(off_screen=True, window_size=(W, H))
        pl.open_movie(str(out_mp4), framerate=FPS, quality=8)
        scene(pl, -125, 22)
        pl.add_text(title, position="upper_left", font_size=12, color="#222222")
        pl.add_text(subtitle, position="lower_left", font_size=9, color="#333333")
        n = int(seconds * FPS)
        for k in range(n):
            _orbit(pl, focus, az_deg=-125 + 250 * k / n, el_deg=22 + 10 * np.sin(2 * np.pi * k / n), dist=2.6)
            pl.write_frame()
        pl.close()
