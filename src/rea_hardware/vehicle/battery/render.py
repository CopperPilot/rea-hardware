"""Pack videos (pyvista off-screen, MP4 via imageio-ffmpeg): exploded view in the frame bay, and a thermal map of
every cell for the four thermal runs."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

from . import cad as CAD
from . import layout as LY

W, H = 1920, 1080
FPS = 30
BG = "#f4f1ea"


def _pv():
    import pyvista as pv

    pv.OFF_SCREEN = True
    if not os.environ.get("DISPLAY") and os.name == "posix":
        try:
            pv.start_xvfb()
        except Exception:  # noqa: BLE001
            pass
    return pv


def _hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(*tuple(int(255 * min(max(c, 0.0), 1.0) ** (1 / 2.2)) for c in rgb))


def _poly(shape, tol=0.4):
    pv = _pv()
    from ..parts import occ

    v, f = occ.triangles(shape, tol)
    if len(f) == 0:
        return None
    return pv.PolyData(v, np.c_[np.full(len(f), 3), f].ravel())


def explode_vector(b: CAD.Body) -> np.ndarray:
    """Where each body goes in the exploded view (mm)."""
    n = b.name
    slab_off = {"A": (0, 190, 120), "B": (0, 0, 120), "C": (0, -190, 120)}
    for s, off in slab_off.items():
        if n in (f"cells {s}", f"fuse tabs {s}") or n.startswith(f"holder_{s}") or n.startswith(f"plate {s}"):
            return np.array(off, float)
    if n.startswith("segment_wall_AB"):
        return np.array((0, 95, 120.0))
    if n.startswith("segment_wall_BC"):
        return np.array((0, -95, 120.0))
    if n.startswith("side pad +y"):
        return np.array((0, 250, 120.0))
    if n.startswith("side pad -y"):
        return np.array((0, -250, 120.0))
    if n == "floor gap pad":
        return np.array((0, 0, 45.0))
    if n == "lid + hump":
        return np.array((0, 0, 330.0))
    if n == "lid gasket":
        return np.array((0, 0, 250.0))
    if b.group == "cable":
        return np.array((0, 0, 210.0))
    if b.group == "mount":
        return np.array((0, 0, -90.0))
    if n == "hv_barrier_fr4":
        return np.array((-120, 0, 0.0))
    if b.group in ("switchgear", "bms") or n in ("HV bay box", "HV bay tower lid") or b.group == "connector":
        base = np.array((-260, 0, 0.0))
        extra = {"HV bay tower lid": (0, 0, 160), "MSD1": (0, 0, 230), "MSD2": (0, 0, 230), "vent": (0, 0, 200),
                 "HV bay box": (-120, 0, 0), "HV_TS+": (-200, 0, 60), "HV_TS-": (-200, 0, 60),
                 "LV_connector": (-200, 0, 60), "main_fuse": (0, 0, 70), "precharge_relay": (0, 0, 110),
                 "precharge_resistor": (0, 0, 110), "bms_board": (60, 0, 40)}
        return base + np.array(extra.get(n, (0, 0, 0)), float)
    return np.zeros(3)


def frame_ghost(mm=True, upright=False):
    """Frame mesh cropped to the floor bay, in mm: the rev-6 export (phase 1b) for the slab, else the rev-4 export.
    If the rev-6 export is absent the mesh is built from frame_p1_rev6.yaml (structure.export.frame_meshes)."""
    pv = _pv()
    from ..paths import RUNS, RUNS_P1

    p = (RUNS if upright else RUNS_P1) / "structure" / "export" / "frame.stl"
    if p.exists():
        m = pv.read(str(p))
        m.points = m.points * (1000.0 if mm else 1.0)
    elif upright:
        from ..structure import export as EX
        from ..structure import fab as FB
        from ..structure import frame as FR
        from ..structure import run_phase1 as R1
        from .slab import FRAME_YAML

        veh = FR.build_vehicle(R1.load(FRAME_YAML), occupants=(), running_gear=False)
        parts = []
        for _, V, F, _ in EX.frame_meshes(veh, FB.gusset_plates(veh)):
            parts.append(pv.PolyData(np.asarray(V) * (1000.0 if mm else 1.0), np.c_[np.full(len(F), 3), F].ravel()))
        m = pv.merge(parts)
    else:
        return None
    return m.clip_box((250, 1150, -280, 280, 120, 760), invert=False)


def explode_vector_upright(b) -> np.ndarray:
    """Slab bodies carry their own explode offsets (battery/slab.py)."""
    return np.asarray(b.explode, float)


def _camera(pl, focus, az, el, dist):
    a, e = np.radians(az), np.radians(el)
    pos = np.asarray(focus) + dist * np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    pl.camera.position = pos
    pl.camera.focal_point = focus
    pl.camera.up = (0, 0, 1)


def exploded_video(L: LY.Layout, bodies: list, out_mp4: Path, stills_dir: Path, summary: str,
                   seconds: float = 16.0) -> list:
    pv = _pv()
    upright = L.info.get("orientation") == "upright"
    meshes = []
    for b in bodies:
        m = _poly(b.shape, 0.5 if b.group != "cells" else 0.8)
        if m is None:
            continue
        col = _hex(CAD.MATERIALS[b.material][1])
        meshes.append((b, m, col, explode_vector_upright(b) if upright else explode_vector(b)))
    ghost = frame_ghost(upright=upright)
    focus0 = np.array([650.0, 0.0, 270.0])
    pl = pv.Plotter(off_screen=True, window_size=(W, H), lighting="three lights")
    pl.set_background(BG)
    pl.enable_anti_aliasing("ssaa")
    pl.open_movie(str(out_mp4), framerate=FPS, quality=8)
    pl.enable_depth_peeling(12)
    if ghost is not None:
        pl.add_mesh(ghost, color="#2e2e30", opacity=0.18, smooth_shading=False, name="frame")
    actors = []
    for b, m, col, vec in meshes:
        op = 1.0
        if b.name in ("lid + hump", "tub lid flange"):
            op = 1.0
        a = pl.add_mesh(m, color=col, smooth_shading=b.group in ("cells", "cable", "mount"), opacity=op,
                        specular=0.4 if CAD.MATERIALS[b.material][2] > 0.5 else 0.1, specular_power=20)
        actors.append((a, vec, b))
    title = ("mushak-e-scooter traction pack: 16S14P Molicel P45B (224 cells), flat slab between the rev-6 floor rails"
             if upright else
             "mushak-e-scooter traction pack: 16S14P Molicel P45B (224 cells), exploded view in the phase-1 floor bay")
    pl.add_text(title, position="upper_left", font_size=14, color="#202020")
    pl.add_text(summary, position="lower_left", font_size=10, color="#303030")
    legend = [("cells (one upright layer)", CAD.MATERIALS["cell"][1]),
              ("FR polymer holders, FR-4 barrier", CAD.MATERIALS["pc_fr"][1]),
              ("Ni-plated Cu group plates", CAD.MATERIALS["copper_ni"][1]),
              ("gap / insulating pads", CAD.MATERIALS["pad"][1]),
              ("5052 welded tub, lid, HV box", CAD.MATERIALS["al5052"][1]),
              ("1 main contactor", CAD.MATERIALS["contactor"][1]), ("BMS (BQ76952)", CAD.MATERIALS["pcb"][1]),
              ("HV connectors, leads", CAD.MATERIALS["connector"][1]), ("rubber mounts", (0.25, 0.25, 0.25)),
              ("frame tubes (ghost)", (0.23, 0.23, 0.24))] if upright else [
              ("cells (3 slabs = FS segments A/B/C)", CAD.MATERIALS["cell"][1]),
              ("FR polymer holders", CAD.MATERIALS["pc_fr"][1]), ("Ni-plated Cu group plates", CAD.MATERIALS["copper_ni"][1]),
              ("FR-4 segment walls", CAD.MATERIALS["fr4"][1]), ("gap / insulating pads", CAD.MATERIALS["pad"][1]),
              ("5052 enclosure + HV bay", CAD.MATERIALS["al5052"][1]), ("AIRs", CAD.MATERIALS["contactor"][1]),
              ("BMS (BQ76952)", CAD.MATERIALS["pcb"][1]), ("HV: MSDs, connectors, cables", CAD.MATERIALS["msd"][1]),
              ("frame tubes (ghost)", (0.23, 0.23, 0.24))]
    def _legend_col(c):  # legend text uses the entry colour: keep it readable on the light panel
        c = np.asarray(c, float)
        lum = float(c @ [0.3, 0.59, 0.11])
        c = c * (0.16 / lum) if lum > 0.16 else c + (0.06 - lum if lum < 0.06 else 0.0)
        return _hex(np.clip(c, 0, 1))

    pl.add_legend([[t, _legend_col(c)] for t, c in legend], bcolor="#ebe7de", border=True, size=(0.22, 0.28),
                  loc="upper right", face="rectangle")
    n = int(seconds * FPS)
    stills = []
    shots = {int(0.10 * n): "assembled", int(0.55 * n): "exploded", int(0.72 * n): "exploded_side"}
    for k in range(n):
        t = k / n
        if t < 0.15:
            s = 0.0
        elif t < 0.40:
            s = 0.5 - 0.5 * np.cos(np.pi * (t - 0.15) / 0.25)
        elif t < 0.82:
            s = 1.0
        else:
            s = 0.5 + 0.5 * np.cos(np.pi * (t - 0.82) / 0.18)
        for a, vec, _ in actors:
            a.position = tuple(vec * s)
        az = -125 + 95 * t
        el = 28 + 10 * np.sin(np.pi * t)
        dist = 1900 + 700 * s
        _camera(pl, focus0 + np.array([-60, 0, 80]) * s, az, el, dist)
        pl.write_frame()
        if k in shots:
            pth = stills_dir / f"pack_exploded_{shots[k]}.png"
            pl.screenshot(str(pth))
            stills.append(str(pth))
    if upright:  # extra stills (not in the film): assembled, from the side and from the front-left, low
        for a, _, _ in actors:
            a.position = (0.0, 0.0, 0.0)
        for tag, az, el, d in (("assembled_side", -90.0, 4.0, 1500.0), ("assembled_low_3q", -140.0, 12.0, 1300.0)):
            _camera(pl, focus0, az, el, d)
            pl.render()
            pth = stills_dir / f"pack_exploded_{tag}.png"
            pl.screenshot(str(pth))
            stills.append(str(pth))
    pl.close()
    return stills


def thermal_video(L: LY.Layout, runs: list, out_mp4: Path, stills_dir: Path, clim=(38.0, 52.0),
                  seconds: float = 18.0) -> list:
    """runs: list of dict(title, t (s), T_cells (n_t, 224), soc, i, limit_note). Four panels (2 x 2); in each the
    three slabs are stacked (A top, C bottom) and seen from their -y end so every cell is visible."""
    if L.info.get("orientation") == "upright":
        return _thermal_video_upright(L, runs, out_mp4, stills_dir, clim, seconds)
    pv = _pv()
    r = L.info["z"]["r"]
    # stacked layout: slab k moved to y = 0, z offset
    zoff = {"A": 320.0, "B": 160.0, "C": 0.0}
    cyls, ids = [], []
    for i, (x, _y, z) in enumerate(L.cells):
        s = L.slab[i]
        y0, y1 = L.slab_y[s]
        c = pv.Cylinder(center=(x, 0.0, z - 230 + zoff[s]), direction=(0, 1, 0), radius=r - 0.6,
                        height=(y1 - y0) * 0.6, resolution=18)
        c["T"] = np.zeros(c.n_points)
        cyls.append(c)
        ids.append(np.full(c.n_points, i))
    merged = pv.merge(cyls, merge_points=False)
    cell_id = np.concatenate(ids)
    pl = pv.Plotter(off_screen=True, window_size=(W, H), shape=(2, 2), border=False)
    pl.open_movie(str(out_mp4), framerate=FPS, quality=8)
    meshes, texts = [], []
    focus = np.array([640.0, 0.0, 205.0])
    for j, run in enumerate(runs[:4]):
        pl.subplot(j // 2, j % 2)
        pl.set_background(BG)
        m = merged.copy()
        m["T"] = np.full(m.n_points, run["T_cells"][0][0])
        sargs = dict(title="cell T [degC]" + " " * j, color="#202020", fmt="%.0f", n_labels=6, vertical=True,
                     position_x=0.88, position_y=0.10, height=0.70, width=0.04, title_font_size=12,
                     label_font_size=11)
        pl.add_mesh(m, scalars="T", cmap="inferno", clim=clim, scalar_bar_args=sargs, show_scalar_bar=True,
                    smooth_shading=True)
        for s, zz in zoff.items():
            gs = LY.SEGMENTS[s]
            pl.add_point_labels([[600.0, -60.0, zz + 128.0]], [f"segment {s}: G{gs[0]}-{gs[-1]}"], font_size=11,
                                text_color="#202020", shape_opacity=0.0, show_points=False, always_visible=True)
        pl.add_point_labels([[920.0, -60.0, -30.0]], ["front ->"], font_size=11, text_color="#555555",
                            shape_opacity=0.0, show_points=False, always_visible=True)
        pl.add_text(run["title"], position="upper_left", font_size=12, color="#202020")
        texts.append(pl.add_text("", position=(12, 150), font_size=9, color="#202020"))
        meshes.append(m)
        pl.camera.focal_point = focus
        pl.camera.position = focus + np.array([-80.0, -1050.0, 160.0])
        pl.camera.up = (0, 0, 1)
    n = int(seconds * FPS)
    stills = []
    for k in range(n):
        f = min(1.0, k / (n - 1) / 0.92)
        for j, run in enumerate(runs[:4]):
            t = run["t"]
            idx = min(int(round(f * (len(t) - 1))), len(t) - 1)
            T = run["T_cells"][idx]
            meshes[j]["T"] = T[cell_id]
            hh, mm_ = divmod(t[idx] / 60.0, 60)
            texts[j].SetInput(f"t = {int(hh)} h {mm_:04.1f} min\nSoC {100 * run['soc'][idx]:.0f} %   "
                              f"I = {run['i'][idx]:+.0f} A\nhottest {T.max():.1f} degC\nmean {T.mean():.1f}  "
                              f"coolest {T.min():.1f}\nambient {run['t_amb']:.0f} degC\n\n{run['limit_note']}")
        pl.write_frame()
        if k in (int(0.5 * n), n - 1):
            pth = stills_dir / f"pack_thermal_{'mid' if k < n - 1 else 'end'}.png"
            pl.screenshot(str(pth))
            stills.append(str(pth))
    pl.close()
    return stills


def _thermal_video_upright(L, runs, out_mp4, stills_dir, clim, seconds):
    """Four panels (2 x 2), each the single upright layer seen from above (front to the right, left side up)."""
    pv = _pv()
    r = L.info["z"]["r"]
    cyls, ids = [], []
    for i, (x, y, z) in enumerate(L.cells):
        c = pv.Cylinder(center=(x, y, z), direction=(0, 0, 1), radius=r - 0.6, height=40.0, resolution=20)
        cyls.append(c)
        ids.append(np.full(c.n_points, i))
    merged = pv.merge(cyls, merge_points=False)
    cell_id = np.concatenate(ids)
    xs = L.info["x"]
    focus = np.array([0.5 * (xs["cell_x0"] + xs["cell_x1"]), 0.0, L.cells[0, 2]])
    pl = pv.Plotter(off_screen=True, window_size=(W, H), shape=(2, 2), border=False)
    pl.open_movie(str(out_mp4), framerate=FPS, quality=8)
    meshes, texts = [], []
    for j, run in enumerate(runs[:4]):
        pl.subplot(j // 2, j % 2)
        pl.set_background(BG)
        m = merged.copy()
        m["T"] = np.full(m.n_points, run["T_cells"][0][0])
        sargs = dict(title="cell T [degC]" + " " * j, color="#202020", fmt="%.0f", n_labels=6, vertical=True,
                     position_x=0.88, position_y=0.10, height=0.70, width=0.04, title_font_size=12,
                     label_font_size=11)
        pl.add_mesh(m, scalars="T", cmap="inferno", clim=clim, scalar_bar_args=sargs, show_scalar_bar=True,
                    smooth_shading=True)
        for g in (1, 8, 16):
            c = L.cells[L.group == g].mean(0)
            pl.add_point_labels([[c[0], c[1], c[2] + 30]], [f"G{g}"], font_size=10, text_color="#e8f4ff",
                                shape_opacity=0.0, show_points=False, always_visible=True)
        pl.add_point_labels([[xs["cell_x1"] + 25, 0.0, L.cells[0, 2]]], ["front ->"], font_size=11,
                            text_color="#555555", shape_opacity=0.0, show_points=False, always_visible=True)
        pl.add_point_labels([[xs["cell_x0"] - 10, 150.0, L.cells[0, 2]]], ["HV box / BMS (rear)"], font_size=10,
                            text_color="#555555", shape_opacity=0.0, show_points=False, always_visible=True)
        pl.add_text(run["title"], position="upper_left", font_size=12, color="#202020")
        texts.append(pl.add_text("", position=(12, 150), font_size=9, color="#202020"))
        meshes.append(m)
        pl.camera.focal_point = focus - np.array([45.0, 0.0, 0.0])  # cells between the text block and the bar
        pl.camera.position = focus + np.array([-45.0, 0.0, 900.0])
        pl.camera.up = (0, 1, 0)
        pl.camera.zoom(0.98)
    n = int(seconds * FPS)
    stills = []
    for k in range(n):
        f = min(1.0, k / (n - 1) / 0.92)
        for j, run in enumerate(runs[:4]):
            t = run["t"]
            idx = min(int(round(f * (len(t) - 1))), len(t) - 1)
            T = run["T_cells"][idx]
            meshes[j]["T"] = T[cell_id]
            hh, mm_ = divmod(t[idx] / 60.0, 60)
            texts[j].SetInput(f"t = {int(hh)} h {mm_:04.1f} min\nSoC {100 * run['soc'][idx]:.0f} %   "
                              f"I = {run['i'][idx]:+.0f} A\nhottest {T.max():.1f} degC\nmean {T.mean():.1f}  "
                              f"coolest {T.min():.1f}\nambient {run['t_amb']:.0f} degC\n\n{run['limit_note']}")
        pl.write_frame()
        if k in (int(0.5 * n), n - 1):
            pth = stills_dir / f"pack_thermal_{'mid' if k < n - 1 else 'end'}.png"
            pl.screenshot(str(pth))
            stills.append(str(pth))
    pl.close()
    return stills
