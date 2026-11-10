"""Gearbox films (pyvista off-screen + ffmpeg): exploded assembly on the rear wheel, and the stage-2 mesh with
contact lines on the plane of action coloured by Hertzian pressure."""

from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path

import numpy as np

from . import design as D
from . import iso6336 as I
from .geometry import gear_mesh_arrays

W, H = 1920, 1080
FPS = 30
BG = "#f4f1ea"
PARTS_EXPORT = Path("/media/NG/rea-hardware/runs/mushak-phase1/parts")


def _pv():
    import pyvista as pv

    pv.OFF_SCREEN = True
    if not os.environ.get("DISPLAY") and os.name == "posix":
        try:
            pv.start_xvfb()
        except Exception:  # noqa: BLE001
            pass
    return pv


class Writer:
    """Raw RGB frames -> H.264 MP4 through ffmpeg."""

    def __init__(self, path: Path, w=W, h=H, fps=FPS):
        self.p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                                   f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                   "-crf", "20", str(path)], stdin=subprocess.PIPE)
        self.w, self.h = w, h

    def write(self, img: np.ndarray):
        img = np.ascontiguousarray(img[: self.h, : self.w, :3])
        self.p.stdin.write(img.astype(np.uint8).tobytes())

    def close(self):
        self.p.stdin.close()
        self.p.wait()


def _load_meshes(out: Path):
    pv = _pv()
    meta = json.loads((out / "meshes.json").read_text())["bodies"]
    z = np.load(out / "meshes.npz")
    res = []
    for b in meta:
        V, F = z[f"{b['name']}__V"], z[f"{b['name']}__F"]
        m = pv.PolyData(V, np.c_[np.full(len(F), 3), F].ravel()).compute_normals(split_vertices=True, feature_angle=35)
        res.append((b, m))
    return res


def _wheel_context():
    """Rear tyre + wheel from the parts export (wheel frame at the axle -> vehicle mm)."""
    pv = _pv()
    out = []
    for key, col, op in (("rear_tyre", "#2a2a2c", 0.22), ("rear_wheel", "#3c3c40", 0.35)):
        js = PARTS_EXPORT / f"{key}.json"
        if not js.exists():
            continue
        info = json.loads(js.read_text())
        for b in info["bodies"]:
            p = PARTS_EXPORT / b["stl"]
            if p.exists():
                m = pv.read(str(p)).translate((0.0, 0.0, 242.0), inplace=False)
                out.append((m, col, op))
    return out


def _orbit(pl, focus, az, el, dist):
    a, e = math.radians(az), math.radians(el)
    pl.camera.position = tuple(np.asarray(focus) + dist * np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a),
                                                                     math.sin(e)]))
    pl.camera.focal_point = tuple(focus)
    pl.camera.up = (0, 0, 1)


def _ease(t):
    return 0.5 - 0.5 * math.cos(math.pi * min(max(t, 0.0), 1.0))


def exploded_video(out: Path, results: dict, seconds: float = 14.0) -> dict:
    pv = _pv()
    meshes = _load_meshes(out)
    ctx = _wheel_context()
    stills = out / "stills"
    stills.mkdir(exist_ok=True)
    pl = pv.Plotter(off_screen=True, window_size=(W, H), lighting="three lights")
    pl.set_background(BG)
    pl.enable_anti_aliasing("ssaa")
    actors = []
    for b, m in meshes:
        col = tuple(b["rgb"])
        op = 0.55 if b["group"] == "motor" else 1.0
        a = pl.add_mesh(m, color=col, metallic=b["metallic"], roughness=b["roughness"], pbr=True, opacity=op,
                        smooth_shading=True)
        actors.append((b, a))
    for m, col, op in ctx:
        pl.add_mesh(m, color=col, opacity=op, smooth_shading=True)
    pl.add_mesh(pv.Plane(center=(60, 80, 0), direction=(0, 0, 1), i_size=900, j_size=700), color="#dcd6c8")
    t_ = results["ratings"]
    lf = results["life"]
    mp = results["mass_properties"]
    st = D.cfg()["stages"]
    title = (f"mushak 10:1 two-stage helical gearbox  |  {st[0]['pinion']}/{st[0]['wheel']} + {st[1]['pinion']}/"
             f"{st[1]['wheel']}  (pinions: integral shafts with KHG tooth data; wheels KHK KHG; ground, IH)")
    sub = (f"a = {D.pairs()[0].aw:.0f} + {D.pairs()[1].aw:.0f} mm  |  S12 at 22.5 N m: S_H {t_['S12']['S_H_min']:.2f} "
           f"(>= 1.1)  S_F {t_['S12']['S_F_min']:.2f} (>= 1.4)  |  pitting life {lf['nominal_16Nm_km'] / 1000:.0f}k km "
           f"(16 N m), {lf['nominal_22p5_scaled_km'] / 1000:.0f}k km (22.5 N m)  |  gearbox {mp['mass_kg']:.1f} kg (ex motor)  |  CNC 6061-T6 case")
    pl.add_text(title, position="upper_left", font_size=13, color="#1d1d1d")
    pl.add_text(sub, position="lower_left", font_size=10, color="#333333")
    label = pl.add_text("", position=(20, H - 110), font_size=11, color="#444444")
    focus = np.array([60.0, 110.0, 290.0])
    w = Writer(out / "gearbox_exploded.mp4")
    n = int(seconds * FPS)
    shots = {}
    for k in range(n):
        t = k / n
        # 0-0.15 assembled, 0.15-0.45 explode, 0.45-0.75 hold, 0.75-0.95 collapse
        if t < 0.15:
            f = 0.0
        elif t < 0.45:
            f = _ease((t - 0.15) / 0.30)
        elif t < 0.75:
            f = 1.0
        else:
            f = 1.0 - _ease((t - 0.75) / 0.20)
        for b, a in actors:
            lift = {"cover": 2.2, "motor": 3.2}.get(b["group"], 0.0)
            a.position = (0.0, f * b["explode_mm"] * (1.6 if b["group"] in ("cover", "motor") else 1.0),
                          f * lift * 120.0)
        phase = ("Assembled on the rear wheel (TVS Jupiter 125 hub on the splined output shaft)" if f < 0.05 else
                 "Exploded: case = drum brake panel (black), stage 2 (integral pinion shaft + KHG2.5-60), stage 1 (integral pinion shaft + KHG2-60),\n"
                 "6203 / 6205 / 6206 bearings, FKM lip seals, cover (lifted), motor envelope (blue, not in the mass)")
        label.SetInput(phase)
        _orbit(pl, focus + np.array([0, 110 * f, 90 * f]), az=25 + 60 * t, el=20 + 10 * math.sin(math.pi * t),
               dist=950 + 450 * f)
        pl.render()
        img = pl.screenshot(return_img=True)
        w.write(img)
        for name, tt in (("assembled", 0.08), ("exploded", 0.6)):
            if abs(t - tt) < 0.5 / n:
                import imageio.v2 as iio

                iio.imwrite(stills / f"exploded_{name}.png", img)
                shots[name] = str(stills / f"exploded_{name}.png")
    w.close()
    pl.close()
    return {"mp4": str(out / "gearbox_exploded.mp4"), "stills": shots}


# ---------------------------------------------------------------------------------------------- contact film
def contact_geometry(p: I.Pair, T1: float):
    """Plane-of-action quantities for the Hertz map."""
    rb1, rb2 = p.db(0) / 2, p.db(1) / 2
    ra1, ra2 = p.da(0) / 2, p.da(1) / 2
    T1T2 = p.aw * math.sin(p.alpha_wt)
    s_A = T1T2 - math.sqrt(ra2 ** 2 - rb2 ** 2)  # rho_1 at the start of active contact
    s_E = math.sqrt(ra1 ** 2 - rb1 ** 2)
    g = s_E - s_A
    Ft = 2000 * T1 / p.dw(0)
    Fbn = Ft / (math.cos(p.alpha_n) * math.cos(p.beta))
    Eeff = p.g1.E / (2 * (1 - p.g1.nu ** 2))
    return {"T1T2": T1T2, "sA": s_A, "sE": s_E, "g": g, "pbt": p.pbt, "Fbn": Fbn, "Eeff": Eeff,
            "tbb": math.tan(p.beta_b), "b": p.b, "cbb": math.cos(p.beta_b)}


def contact_lines(cg: dict, phase: float, n_pts: int = 40):
    """Contact lines at a mesh phase (base pitches): list of (s array, y array) inside the plane of action, and the
    Hertz pressure (MPa) along them for a uniform load per unit contact length."""
    lines = []
    for k in range(-4, 6):
        s0 = cg["sA"] + (phase + k) * cg["pbt"]
        y = np.linspace(0, cg["b"], n_pts)
        s = s0 - y * cg["tbb"]
        sel = (s >= cg["sA"]) & (s <= cg["sE"])
        if sel.sum() >= 2:
            lines.append((s[sel], y[sel]))
    L = sum(np.sum(np.hypot(np.diff(s), np.diff(y))) for s, y in lines)
    w = cg["Fbn"] / max(L, 1e-6)
    out = []
    for s, y in lines:
        r1 = s
        r2 = cg["T1T2"] - s
        R = r1 * r2 / (r1 + r2) / cg["cbb"]
        pH = np.sqrt(w * cg["Eeff"] / (math.pi * R))
        out.append((s, y, pH))
    return out, L, w


def contact_video(out: Path, results: dict, stage: int = 1, T_motor: float = 16.0, seconds: float = 12.0) -> dict:
    pv = _pv()
    import matplotlib

    matplotlib.use("Agg")
    import imageio.v2 as iio
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection

    p = D.pairs()[stage]
    st = D.cfg()["stages"][stage]
    lay = D.layout()
    S = lay["shafts"]
    c1 = S["intermediate"] if stage == 1 else S["input"]
    c2 = S["output"] if stage == 1 else S["intermediate"]
    y0 = lay["y"]["stage2_face" if stage == 1 else "stage1_face"][0]
    T1 = T_motor * (D.pairs()[0].u * 0.99 if stage == 1 else 1.0)
    cg = contact_geometry(p, T1)
    kc = D.cfg()["khg_common"]
    g1, g2 = D.gear_data(st["pinion"]), D.gear_data(st["wheel"])
    V1, F1 = gear_mesh_arrays(g1["z"], g1["mt"], kc["alpha_t_deg"], g1["da"], kc["beta_deg"], g1["b"], g1["hand"], 22.0)
    V2, F2 = gear_mesh_arrays(g2["z"], g2["mt"], kc["alpha_t_deg"], g2["da"], kc["beta_deg"], g2["b"], g2["hand"], 32.0)
    e = (c2 - c1) / np.linalg.norm(c2 - c1)

    def ang_local(vxz):  # direction angle in the gear-local (u, v) = (x, -z) plane
        return math.atan2(-vxz[1], vxz[0])

    from .geometry import twist_angle

    a10 = ang_local(e) - twist_angle(g1["b"] / 2, g1["d"], kc["beta_deg"], g1["hand"])
    a20 = ang_local(-e) + math.pi / g2["z"] - twist_angle(g2["b"] / 2, g2["d"], kc["beta_deg"], g2["hand"])

    def place(V, c, ang):
        ca, sa = math.cos(ang), math.sin(ang)
        u = V[:, 0] * ca - V[:, 1] * sa
        v = V[:, 0] * sa + V[:, 1] * ca
        return np.c_[c[0] + u, y0 + V[:, 2], c[1] - v]

    def poly(V, F):
        return pv.PolyData(V, np.c_[np.full(len(F), 3), F].ravel())

    # plane of action (transverse): line tangent to both base circles
    pperp = np.array([-e[1], e[0]])
    t_dir = math.cos(p.alpha_wt) * pperp + math.sin(p.alpha_wt) * e
    P = c1 + p.dw(0) / 2 * e
    T1p = P + ((c1 - P) @ t_dir) * t_dir
    sgn = 1.0 if ((P - T1p) @ t_dir) > 0 else -1.0
    tdir = sgn * t_dir

    def poa(s, y):  # plane-of-action point -> vehicle 3D (mm)
        q = T1p[None, :] + s[:, None] * tdir[None, :]
        return np.c_[q[:, 0], y0 + y, q[:, 1]]

    stills = out / "stills"
    stills.mkdir(exist_ok=True)
    pl = pv.Plotter(off_screen=True, window_size=(W // 2 + 160, H), lighting="three lights")
    pl.set_background(BG)
    pl.enable_anti_aliasing("ssaa")
    m1 = poly(place(V1, c1, a10), F1)
    m2 = poly(place(V2, c2, a20), F2)
    pl.add_mesh(m1, color="#c9ccd2", metallic=0.8, roughness=0.35, pbr=True, opacity=0.45, smooth_shading=False)
    pl.add_mesh(m2, color="#8d929a", metallic=0.8, roughness=0.35, pbr=True, opacity=0.45, smooth_shading=False)
    rect_s = np.array([cg["sA"], cg["sE"], cg["sE"], cg["sA"]])
    rect_y = np.array([0, 0, cg["b"], cg["b"]])
    R3 = poa(rect_s, rect_y)
    pl.add_mesh(pv.PolyData(R3, faces=[4, 0, 1, 2, 3]), color="#e8b04a", opacity=0.45)
    focus = np.r_[0.7 * P[0] + 0.3 * c1[0], y0 + cg["b"] / 2, 0.7 * P[1] + 0.3 * c1[1]]
    nt = np.array([-tdir[1], tdir[0]])
    if nt @ (c1 - P) < 0:  # look from the pinion side of the plane of action
        nt = -nt
    nplane = np.r_[nt[0], 0.0, nt[1]]
    pl.add_text(f"Stage {stage + 1} mesh, {T_motor:.0f} N m at the motor: contact lines on the plane of action "
                f"(amber), coloured by Hertz p0", position="upper_left", font_size=11, color="#1d1d1d")
    ISO = I.rate(p, I.LoadCase(T1=T1, n1=3000 / (D.pairs()[0].u if stage == 1 else 1), KA=1.0, nu40=D.nu40(),
                                **D._shaft_support(stage)))
    sH_iso = max(g["sigma_H"] for g in ISO["gears"])
    sH0_iso = ISO["sigma_H0"]
    pmax_all = []
    for ph in np.linspace(0, 1, 60):
        cl, _, _ = contact_lines(cg, ph)
        pmax_all.append(max(float(x[2].max()) for x in cl))
    clim = (0.0, max(pmax_all) * 1.05)
    w = Writer(out / f"gearbox_mesh_contact_stage{stage + 1}.mp4")
    n = int(seconds * FPS)
    phases, pmax_hist, L_hist = [], [], []
    shots = {}
    for k in range(n):
        tt = k / n
        phase = 3.0 * tt  # three base pitches over the film
        th1 = phase * cg["pbt"] / (p.db(0) / 2)
        th2 = -th1 / p.u
        rot = -1.0  # pinion turns so the contact moves from A to E
        m1.points = place(V1, c1, a10 + rot * th1)
        m2.points = place(V2, c2, a20 + rot * th2)
        cl, L, wl = contact_lines(cg, phase % 1.0)
        pl.remove_actor("cl")
        segs = []
        for s, y, pH in cl:
            pts = poa(s, y) + np.r_[0, 0, 0]
            line = pv.lines_from_points(pts)
            line["p"] = pH
            segs.append(line.tube(radius=1.1))
        mb = segs[0].merge(segs[1:]) if len(segs) > 1 else segs[0]
        pl.add_mesh(mb, scalars="p", cmap="turbo", clim=clim, name="cl", show_scalar_bar=False)
        vdir = 0.85 * nplane + np.array([0.0, 0.55, 0.0]) + 0.15 * math.sin(2 * math.pi * tt) * np.r_[tdir[0], 0,
                                                                                                            tdir[1]]
        vdir /= np.linalg.norm(vdir)
        pl.camera.position = tuple(focus + 230.0 * vdir)
        pl.camera.focal_point = tuple(focus)
        pl.camera.up = (0, 0, 1)
        pl.render()
        img3d = pl.screenshot(return_img=True)
        pm = max(float(x[2].max()) for x in cl)
        phases.append(phase)
        pmax_hist.append(pm)
        L_hist.append(L)
        # right panel
        fig = plt.figure(figsize=((W - img3d.shape[1]) / 100, H / 100), dpi=100, facecolor=BG)
        ax1 = fig.add_axes([0.13, 0.55, 0.8, 0.36])
        ax1.set_facecolor("#fbf9f4")
        ax1.add_patch(plt.Rectangle((cg["sA"], 0), cg["g"], cg["b"], fc="#f3dfb2", ec="#a07a2a"))
        segs2 = []
        cols = []
        for s, y, pH in cl:
            for j in range(len(s) - 1):
                segs2.append([(s[j], y[j]), (s[j + 1], y[j + 1])])
                cols.append(0.5 * (pH[j] + pH[j + 1]))
        lc = LineCollection(segs2, cmap="turbo", linewidths=6)
        lc.set_array(np.array(cols))
        lc.set_clim(*clim)
        ax1.add_collection(lc)
        ax1.set_xlim(cg["sA"] - 1, cg["sE"] + 1)
        ax1.set_ylim(-1, cg["b"] + 1)
        ax1.set_xlabel("path of contact  rho_1 (mm from T1)")
        ax1.set_ylabel("face width (mm)")
        ax1.set_title(f"plane of action: contact lines at beta_b = {math.degrees(p.beta_b):.1f} deg, "
                      f"total length {L:.1f} mm", fontsize=11)
        cb = fig.colorbar(lc, ax=ax1, fraction=0.04, pad=0.02)
        cb.set_label("Hertz p0 (MPa)")
        ax2 = fig.add_axes([0.13, 0.1, 0.8, 0.32])
        ax2.set_facecolor("#fbf9f4")
        ax2.plot(phases, pmax_hist, color="#c0392b", lw=2, label="max p0 on the contact lines (this film)")
        ax2.axhline(sH0_iso, color="#2c3e50", ls="--", lw=1.2, label=f"ISO 6336 nominal sigma_H0 {sH0_iso:.0f} MPa")
        ax2.axhline(sH_iso, color="#16a085", ls="-.", lw=1.2,
                    label=f"ISO 6336 sigma_H with K factors {sH_iso:.0f} MPa")
        ax2.set_xlim(0, 3)
        ax2.set_ylim(0, clim[1] * 1.25)
        ax2.set_xlabel("mesh phase (base pitches)")
        ax2.set_ylabel("MPa")
        ax2.legend(loc="lower right", fontsize=9)
        ax2.grid(alpha=0.3)
        fig.text(0.04, 0.965, f"Stage {stage + 1}: {st['pinion']} / {st['wheel']}, pinion {T1:.1f} N m, "
                 f"F_bn {cg['Fbn']:.0f} N", fontsize=12)
        fig.text(0.04, 0.94, "load shared uniformly along the instantaneous contact length (no tip relief, rigid "
                 "teeth); ISO sigma_H uses the pitch-point curvature", fontsize=8.5, color="#555555")
        fig.canvas.draw()
        right = np.asarray(fig.canvas.buffer_rgba())[:, :, :3]
        plt.close(fig)
        frame = np.zeros((H, W, 3), np.uint8)
        frame[:, : img3d.shape[1]] = img3d[:H, :, :3]
        frame[:, img3d.shape[1]:] = right[:H, : W - img3d.shape[1]]
        w.write(frame)
        if k in (int(0.4 * n), int(0.9 * n)):
            fn = stills / f"mesh_contact_stage{stage + 1}_{k}.png"
            iio.imwrite(fn, frame)
            shots[str(k)] = str(fn)
    w.close()
    pl.close()
    return {"mp4": str(out / f"gearbox_mesh_contact_stage{stage + 1}.mp4"), "stills": shots,
            "p0_max_MPa": float(max(pmax_hist)), "p0_min_MPa": float(min(pmax_hist)),
            "iso_sigma_H0": sH0_iso, "iso_sigma_H": sH_iso, "T_motor": T_motor}
