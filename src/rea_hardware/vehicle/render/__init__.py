"""HDF5 replay -> MP4: pyvista off-screen engineering view + matplotlib telemetry panel, piped to ffmpeg.

    python -m rea_hardware.vehicle.render REPLAY.h5 OUT.mp4 [--slowmo 0.5] [--still t1,t2,...]

Geometry is drawn in chassis coordinates at the reference configuration for each rigid body and moved with the
body's recorded pose: X_world = r_b + R_b (X_ref - com_ref_b).
"""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

import numpy as np

W3D, H = 1280, 720
WPANEL = 520


# ------------------------------------------------------------------------------------------- geometry
def _tube(p0, p1, r, n=20):
    import pyvista as pv

    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    return pv.Cylinder(center=(p0 + p1) / 2, direction=d, radius=r, height=float(np.linalg.norm(d)), resolution=n)


def _box(lo, hi):
    import pyvista as pv

    return pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))


def _wheel(centre, R, rho, rim_r, spokes=5):
    """Tyre (torus about y), rim disc and spokes, centred on the axle."""
    import pyvista as pv

    tor = pv.ParametricTorus(ringradius=R - rho, crosssectionradius=rho, u_res=60, v_res=18, w_res=2)
    tor.rotate_x(90, inplace=True)  # torus axis z -> y
    tor.translate(centre, inplace=True)
    rim = pv.Cylinder(center=centre, direction=(0, 1, 0), radius=rim_r, height=0.05, resolution=40)
    hub = pv.Cylinder(center=centre, direction=(0, 1, 0), radius=0.05, height=0.12, resolution=20)
    sp = []
    for k in range(spokes):
        a = 2 * math.pi * k / spokes
        e = np.array([math.cos(a), 0, math.sin(a)])
        sp.append(_tube(np.asarray(centre) + 0.04 * e + [0, 0.028, 0], np.asarray(centre) + (rim_r - 0.01) * e + [0, 0.028, 0], 0.012, 8))
    return tor, rim.merge(hub), pv.merge(sp)


def build_scene_parts(attrs):
    """Return {body: [(mesh, color, opacity)]} in reference chassis coordinates."""
    import pyvista as pv

    model = __import__("yaml").safe_load(attrs["model_yaml"])
    hp = {k: np.array(v) for k, v in json.loads(attrs["hardpoints"]).items()}
    wf, wr = model["wheels"]["front"], model["wheels"]["rear"]
    fa, ra, A, es, piv, rot = hp["front_axle"], hp["rear_axle"], hp["steer_point"], hp["steer_dir"], hp["pivot"], hp["rotor"]
    top = hp["head_top"]
    parts = {b: [] for b in json.loads(attrs["body_names"])}
    parts["rider"] = []
    tyre_c, rim_c = "#1b1b1b", "#c9ccd1"
    for body, c, w in (("fwheel", fa, wf), ("rwheel", ra, wr)):
        tor, rim, sp = _wheel(c, w["radius"], w["crown_radius"], w["radius"] - 0.85 * 2 * w["crown_radius"] - 0.01)
        parts[body] += [(tor, tyre_c, 1.0), (rim, rim_c, 1.0), (sp, "#e0a020", 1.0)]
    # steered assembly: stanchions, stem, handlebar, headlamp
    low = fa + 0.20 * es
    for y in (-0.075, 0.075):
        off = np.array([0, y, 0])
        parts["steer"].append((_tube(low + off, top - 0.05 * es + off, 0.017), "#d8d8d8", 1.0))
        parts["forklow"].append((_tube(fa + off - 0.03 * es, fa + off + 0.24 * es, 0.026), "#3a3f47", 1.0))
    parts["forklow"].append((_tube(fa + [0, -0.11, 0], fa + [0, 0.11, 0], 0.012), "#888888", 1.0))
    parts["steer"].append((_tube(top - 0.05 * es, top + 0.10 * es, 0.022), "#3a3f47", 1.0))
    hb = top + 0.10 * es + np.array([-0.05, 0, 0])
    parts["steer"].append((_tube(hb + [0, -0.36, 0], hb + [0, 0.36, 0], 0.012), "#222222", 1.0))
    for y in (-0.36, 0.36):
        parts["steer"].append((_tube(hb + [0, y * 0.78, 0], hb + [0, y, 0], 0.018), "#111111", 1.0))
    hl = top - 0.08 * es + np.array([0.07, 0, 0])
    parts["steer"].append((_box(hl + [-0.03, -0.09, -0.05], hl + [0.06, 0.09, 0.05]), "#f5f2c8", 1.0))
    # front shield panel moves with the chassis
    # swingarm (unit swing: motor + gearbox case on the left)
    y_sa = 0.115
    parts["swingarm"].append((_tube(piv + [0, y_sa, 0], ra + [0, y_sa, 0], 0.035), "#5b6470", 1.0))
    parts["swingarm"].append((_tube(piv + [0, -y_sa, 0], ra + [0, -y_sa, 0], 0.018), "#5b6470", 1.0))
    parts["swingarm"].append((_tube(piv + [0, -0.13, 0], piv + [0, 0.13, 0], 0.025), "#5b6470", 1.0))
    parts["swingarm"].append((pv.Cylinder(center=rot + [0, 0.17, 0], direction=(0, 1, 0), radius=0.075, height=0.13,
                                          resolution=30), "#2e6fb5", 1.0))
    gb_lo = np.array([ra[0] + 0.02, y_sa + 0.02, ra[2] - 0.07])
    gb_hi = np.array([rot[0] - 0.05, y_sa + 0.09, rot[2] + 0.06])
    parts["swingarm"].append((_box(np.minimum(gb_lo, gb_hi), np.maximum(gb_lo, gb_hi)), "#7a8794", 1.0))
    # shock: drawn on the chassis as a fixed-length marker is misleading; omit (travel is in the panel)
    # chassis: spine tube, floor, pack, seat, tail, front shield
    spine = [A + 0.62 * es, A + 0.15 * es + [-0.05, 0, 0], np.array([1.0, 0, 0.30]), np.array([0.58, 0, 0.30]),
             np.array([0.45, 0, 0.55]), np.array([0.05, 0, 0.62])]
    for y in (-0.06, 0.06):
        for p0, p1 in zip(spine[:-1], spine[1:], strict=False):
            parts["chassis"].append((_tube(np.array(p0) + [0, y, 0], np.array(p1) + [0, y, 0], 0.016), "#b23a2e", 1.0))
    parts["chassis"].append((_tube(A + 0.1 * es, A + 0.68 * es, 0.03), "#b23a2e", 1.0))
    parts["chassis"].append((_box([0.56, -0.19, 0.31], [1.02, 0.19, 0.34]), "#30343a", 1.0))  # floorboard
    parts["chassis"].append((_box([0.50, -0.15, 0.18], [1.00, 0.15, 0.30]), "#2f8f5b", 1.0))  # pack
    parts["chassis"].append((_box([0.22, -0.15, 0.74], [0.80, 0.15, 0.81]), "#141414", 1.0))  # seat
    parts["chassis"].append((_box([-0.05, -0.16, 0.46], [0.82, 0.16, 0.74]), "#e9eef3", 0.55))  # rear body
    parts["chassis"].append((_box([1.02, -0.20, 0.32], [1.10, 0.20, 0.88]), "#e9eef3", 0.55))  # leg shield
    # rider (rigid with the chassis in phase 0)
    seat = hp["seat"]
    hip = seat + np.array([-0.02, 0, 0.08])
    sh = hip + np.array([0.08, 0, 0.50])
    for y in (-0.10, 0.10):
        knee = np.array([hip[0] + 0.40, y, hip[2] + 0.02])
        foot = np.array([knee[0] + 0.06, y, 0.38])
        parts["rider"] += [(_tube(hip + [0, y, 0], knee, 0.07), "#2b3a67", 1.0), (_tube(knee, foot, 0.055), "#2b3a67", 1.0),
                           (_box(foot + [-0.05, -0.05, -0.04], foot + [0.15, 0.05, 0.03]), "#111111", 1.0)]
        grip = hb + [0, 2.9 * y, 0]
        elbow = (sh + [0, 1.9 * y, 0] + grip) / 2 + np.array([0, 0, -0.08])
        parts["rider"] += [(_tube(sh + [0, 1.9 * y, 0], elbow, 0.045), "#c0392b", 1.0), (_tube(elbow, grip, 0.04), "#c0392b", 1.0)]
    parts["rider"].append((_tube(hip, sh, 0.17), "#c0392b", 1.0))
    head = sh + np.array([0.04, 0, 0.22])
    parts["rider"].append((pv.Sphere(radius=0.13, center=head), "#f0f0f0", 1.0))  # helmet
    return parts, model, hp


def _pose_matrix(r, q, com):
    from ..events.common import quat_to_R

    R = quat_to_R(q)
    M = np.eye(4)
    M[:3, :3] = R
    M[:3, 3] = r - R @ com
    return M


# ------------------------------------------------------------------------------------------- telemetry
class Panel:
    def __init__(self, t, ch, title, slowmo, event=""):
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        self.plt = plt
        self.t = t
        dpi = 100
        self.fig, axs = plt.subplots(5, 1, figsize=(WPANEL / dpi, H / dpi), dpi=dpi, sharex=True)
        self.fig.patch.set_facecolor("#101418")
        self.fig.subplots_adjust(left=0.16, right=0.97, top=0.90, bottom=0.07, hspace=0.32)
        self.fig.suptitle(title + (f"  ({slowmo:g}x)" if slowmo != 1 else ""), color="w", fontsize=10, x=0.04,
                          ha="left")
        fg = "#d0d6dc"
        series = [
            ("speed [km/h]", [(ch["speed"] * 3.6, "#4fc3f7", "speed")]),
            ("angle [deg]", [(np.degrees(ch["roll"]), "#ffb74d", "lean (+right)"),
                             (np.degrees(ch["steer"]) * 3, "#81c784", "steer x3 (+left)")]),
            ("travel [mm]", [(ch["fork_travel"] * 1000, "#ba68c8", "fork"),
                             (ch["rear_travel"] * 1000, "#4db6ac", "rear wheel")]),
            ("tyre load [kN]", [(ch["front_Fz"] / 1000, "#e57373", "front Fz"),
                                (ch["rear_Fz"] / 1000, "#64b5f6", "rear Fz")]),
            {"D1": ("rear slip [%]", [(ch["rear_kappa"] * 100, "#fff176", "rear slip")]),
             "D3": ("steer torque [N m]", [(ch["in_steer_torque"], "#fff176", "rider steer torque")])}.get(
                event, ("seat a_z [g]", [(ch["seat_az"] / 9.81, "#fff176", "seat vertical")])),
        ]
        self.cursors, self.texts = [], []
        self.series = series
        for ax, (lab, ss) in zip(axs, series, strict=False):
            ax.set_facecolor("#161b21")
            for sp in ax.spines.values():
                sp.set_color("#40464d")
            ax.tick_params(colors=fg, labelsize=7)
            ax.set_ylabel(lab, color=fg, fontsize=8)
            ax.grid(color="#2a3036", lw=0.5)
            for y, c, name in ss:
                ax.plot(t, y, color=c, lw=1.0, label=name)
            if len(ss) > 1:
                ax.legend(loc="upper left", fontsize=6.5, facecolor="#161b21", edgecolor="#40464d", labelcolor=fg,
                          ncol=len(ss))
            self.cursors.append(ax.axvline(t[0], color="w", lw=0.8))
            self.texts.append(ax.text(0.99, 0.92, "", transform=ax.transAxes, ha="right", va="top", color="w",
                                      fontsize=8, family="monospace"))
        axs[-1].set_xlabel("time [s]", color=fg, fontsize=8)
        axs[-1].set_xlim(t[0], t[-1])
        self.fig.canvas.draw()

    def frame(self, tt):
        i = int(np.clip(np.searchsorted(self.t, tt), 0, len(self.t) - 1))
        for cur, txt, (_, ss) in zip(self.cursors, self.texts, self.series, strict=False):
            cur.set_xdata([tt, tt])
            txt.set_text("  ".join(f"{y[i]:7.1f}" if abs(y[i]) >= 1 else f"{y[i]:7.2f}" for y, _, _ in ss))
        self.fig.canvas.draw()
        buf = np.asarray(self.fig.canvas.buffer_rgba())[:, :, :3]
        return buf.copy()


# ------------------------------------------------------------------------------------------- render
def render_replay(h5path, mp4path, fps=30, slowmo=1.0, stills=(), camera=None, t_range=None):
    import h5py
    import pyvista as pv

    pv.OFF_SCREEN = True
    f = h5py.File(h5path, "r")
    attrs = dict(f.attrs)
    event = attrs["event"]
    scene = json.loads(attrs["scene"])
    com_ref = {k: np.array(v) for k, v in json.loads(attrs["com_ref"]).items()}
    t = f["time"][:]
    ch = {k: f["channels"][k][:] for k in f["channels"]}
    pos = {b: f["bodies"][b]["pos"][:] for b in f["bodies"]}
    quat = {b: f["bodies"][b]["quat"][:] for b in f["bodies"]}
    parts, model, hp = build_scene_parts(attrs)

    pl = pv.Plotter(off_screen=True, window_size=(W3D, H), lighting="three lights")
    pl.set_background("#c7d3df", top="#6f8fb0")
    actors = {}
    for body, items in parts.items():
        for mesh, color, op in items:
            a = pl.add_mesh(mesh, color=color, opacity=op, smooth_shading=True, specular=0.3)
            actors.setdefault(body, []).append(a)
    # ground and scene props
    path = np.array(scene.get("path", [[0, 0]]))
    x0, x1 = path[:, 0].min() - 30, path[:, 0].max() + 30
    y0, y1 = path[:, 1].min() - 20, path[:, 1].max() + 20
    ground = pv.Plane(center=((x0 + x1) / 2, (y0 + y1) / 2, -0.002), direction=(0, 0, 1), i_size=x1 - x0,
                      j_size=y1 - y0, i_resolution=int((x1 - x0) / 2), j_resolution=int((y1 - y0) / 2))
    pl.add_mesh(ground, color="#7d8085", show_edges=True, edge_color="#8d9095", line_width=1)
    kind = scene.get("kind")
    if kind in ("straight", "hump"):
        gaps = [(-1e9, 1e9)]
        if kind == "hump":
            h0 = scene["hump"]["x0"]
            gaps = [(-1e9, h0 - 0.05), (h0 + scene["hump"]["chord"] + 0.05, 1e9)]

        def strip(xa, xb, y, w):
            for g0, g1 in gaps:
                a, b = max(xa, g0), min(xb, g1)
                if b > a:
                    pl.add_mesh(pv.Box(bounds=(a, b, y - w, y + w, 0, 0.003)), color="#f2f2f2")

        for y in (-1.75, 1.75):
            strip(x0, x1, y, 0.06)
        for k in np.arange(x0, x1, 6.0):
            strip(k, k + 3, 0.0, 0.05)
    if kind == "straight":
        for xl, c in ((scene["start_x"] + hp["front_axle"][0], "#2ecc71"), (scene["finish_x"] + hp["front_axle"][0], "#e74c3c")):
            pl.add_mesh(pv.Box(bounds=(xl - 0.15, xl + 0.15, -2.5, 2.5, 0, 0.004)), color=c)
            for y in (-2.6, 2.6):
                pl.add_mesh(pv.Cylinder(center=(xl, y, 0.6), direction=(0, 0, 1), radius=0.05, height=1.2), color=c)
    if kind == "hump":
        hx, hz = np.array(scene["profile"][0]), np.array(scene["profile"][1])
        keep = hz > 1e-6
        hx = np.concatenate([[hx[keep][0] - 1e-3], hx[keep], [hx[keep][-1] + 1e-3]])
        hz = np.concatenate([[0.0], hz[keep], [0.0]])
        yw = 2.4
        pts = np.column_stack([hx, np.full_like(hx, -yw), hz])
        hump = pv.lines_from_points(pts).extrude((0, 2 * yw, 0), capping=False)
        pl.add_mesh(hump, color="#d9b44a", smooth_shading=True)
        # painted chevrons on the hump surface and a dark side face so the profile reads from the side camera
        for k in range(0, len(hx) - 1, 12):
            if (k // 12) % 2 == 0:
                seg = pv.lines_from_points(np.column_stack([hx[k:k + 7], np.full(len(hx[k:k + 7]), -yw), hz[k:k + 7] + 0.002]))
                pl.add_mesh(seg.extrude((0, 2 * yw, 0), capping=False), color="#202020")
        n = len(hx)
        side = pv.PolyData(np.column_stack([hx, np.full(n, -yw), hz]), faces=np.concatenate([[n], np.arange(n)]))
        pl.add_mesh(side, color="#8a6d1e")
        pl.add_mesh(pv.lines_from_points(np.column_stack([hx, np.full(n, -yw - 0.002), hz])), color="#111111", line_width=3)
    if kind == "skidpad":
        for c in scene["cones"]:
            cone = pv.Cone(center=(c[0], c[1], 0.17), direction=(0, 0, 1), height=0.34, radius=0.11, resolution=16)
            pl.add_mesh(cone, color="#ff7f0e")
        pth = np.column_stack([path, np.full(len(path), 0.004)])
        pl.add_mesh(pv.lines_from_points(pth), color="#f2f2f2", line_width=2)
    # trail of the rear contact
    pl.enable_anti_aliasing("msaa")

    title = {"D1": "D1 acceleration 75 m", "D3": "D3 skidpad (figure eight)", "D7": "D7 speed breaker"}.get(event, event)
    if event == "D7":
        title += f"  {ch['speed'][0] * 3.6:.0f} km/h"
    panel = Panel(t, ch, "mushak-e-scooter phase 0 - " + title, slowmo, event)
    cam = camera or {"D1": "chase34", "D3": "high_chase", "D7": "side"}.get(event, "chase34")

    t_a, t_b = (t[0], t[-1]) if t_range is None else t_range
    n_frames = int((t_b - t_a) / slowmo * fps) + 1
    times = t_a + np.arange(n_frames) * slowmo / fps
    mp4path = Path(mp4path)
    mp4path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                             f"{W3D + WPANEL}x{H}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                             "-crf", "20", "-preset", "medium", str(mp4path)], stdin=subprocess.PIPE)
    yaw_s = None
    stills_out = []
    stills = sorted(stills)
    text = pl.add_text("", position="upper_left", font_size=11, color="black")
    for tt in times:
        i = int(np.clip(np.searchsorted(t, tt), 0, len(t) - 1))
        for body, acts in actors.items():
            src = "chassis" if body == "rider" else body
            M = _pose_matrix(pos[src][i], quat[src][i], com_ref[src])
            for a in acts:
                a.user_matrix = M
        c = pos["chassis"][i]
        yaw = ch["yaw"][i]
        yaw_s = yaw if yaw_s is None else yaw_s + 0.08 * (yaw - yaw_s)
        fwd = np.array([math.cos(yaw_s), math.sin(yaw_s), 0.0])
        left = np.array([-fwd[1], fwd[0], 0.0])
        focus = np.array([c[0], c[1], 0.55]) + 0.25 * fwd
        if cam == "side":
            pl.camera.position = tuple(focus + np.array([0.3, -4.6, -0.15]))
            pl.camera.focal_point = tuple(focus + np.array([0.0, 0.0, -0.05]))
            pl.camera.view_angle = 40
        elif cam == "high_chase":
            pl.camera.position = tuple(focus - 4.8 * fwd - 1.8 * left + np.array([0, 0, 2.4]))
            pl.camera.focal_point = tuple(focus + 2.0 * fwd)
            pl.camera.view_angle = 45
        else:
            pl.camera.position = tuple(focus - 3.6 * fwd - 3.2 * left + np.array([0, 0, 1.2]))
            pl.camera.focal_point = tuple(focus + 0.3 * fwd)
            pl.camera.view_angle = 40
        pl.camera.up = (0, 0, 1)
        text.SetText(2, f"t = {t[i]:5.2f} s   v = {ch['speed'][i] * 3.6:5.1f} km/h   lean = {math.degrees(ch['roll'][i]):+5.1f} deg")
        pl.render()
        img = pl.screenshot(return_img=True)
        if img.shape[0] != H or img.shape[1] != W3D:
            img = np.ascontiguousarray(img[:H, :W3D])
        pan = panel.frame(t[i])
        frame = np.concatenate([img[:, :, :3], pan[:H, :WPANEL]], axis=1)
        proc.stdin.write(np.ascontiguousarray(frame, dtype=np.uint8).tobytes())
        while stills and tt >= stills[0]:
            from PIL import Image

            sp = mp4path.with_name(mp4path.stem + f"_t{stills[0]:05.2f}.png")
            Image.fromarray(frame).save(sp)
            stills_out.append(str(sp))
            stills.pop(0)
    proc.stdin.close()
    proc.wait()
    pl.close()
    return mp4path, stills_out


def montage(videos, out):
    """Concatenate same-size MP4s."""
    out = Path(out)
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{Path(v).resolve()}'\n" for v in videos))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                    str(out)], check=True)
    lst.unlink()
    return out
