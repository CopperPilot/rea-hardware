"""Mass-budget film: the assembled scooter (phase-1 frame export, catalogue parts, subsystem CAD where it exists,
stand-ins otherwise, translucent body panels) with one CoM marker per subsystem (sphere volume ~ mass, colour =
its bar) appearing as its bar grows, then the kerb CoM (crash-test quadrant marker, drop line to the ground), the
dynamics model's assumed CoM as a grey ghost, and the kerb + rider CoM.

Left: pyvista off-screen 3D (1200 x 1080). Right: matplotlib bars (720 x 1080). Composited and written with
imageio-ffmpeg at 30 fps.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import numpy as np

W3, H = 1200, 1080
WB = 720
FPS = 30
BG = "#f4f1ea"
RUNS = Path("/media/NG/rea-hardware/runs/mushak-phase1")

PALETTE = ["#2c5d8a", "#9b2d20", "#6a7f3a", "#c27c0e", "#5b4a8a", "#2a8a86", "#a0526d", "#7a6a55", "#3f6fb5",
           "#b5562f", "#4f8a3f", "#8a7a2a", "#6d6d6d", "#9a4fa0", "#2f7f5f", "#b08a3a", "#5d7d9a", "#8a3f3f"]


def _pv():
    import pyvista as pv

    pv.OFF_SCREEN = True
    if not os.environ.get("DISPLAY") and os.name == "posix":
        try:
            pv.start_xvfb()
        except Exception:  # noqa: BLE001
            pass
    return pv


def _scene_parts(log=print):
    """[(mesh in metres, colour, opacity, name)] of the assembled scooter."""
    pv = _pv()
    from ..model import load
    from ..render import assets
    from ..render.vehicle_geom import build

    vm = load("rough_scooter")
    hp = dict(vm.hardpoints)
    # put the axles / pivot where the phase-1 frame has them (budget coordinates)
    hp["pivot"] = np.array([0.400, 0.0, 0.250])
    g = build(vm.raw, hp, run_dir=RUNS / "dynamics" / "d1_acceleration")
    swaps = {}
    for key, folder, roles in (("pack", "battery", ("pack",)), ("gearbox", "gearbox", ("gearbox",)),
                               ("motor", "gearbox", ("motor",))):
        fn = "motor_envelope_vehicle.stl" if key == "motor" else "assembly_vehicle.stl"
        p = RUNS / folder / fn
        if p.exists():
            try:
                swaps[roles] = pv.read(str(p)).scale(1e-3, inplace=False)
                log(f"mass video: {key} from {p}")
            except Exception as e:  # noqa: BLE001
                log(f"mass video: could not read {p}: {e}")
    out = []
    replaced = {r for roles in swaps for r in roles}
    for part in g.parts:
        if part.role in replaced:
            continue
        m = assets.material(part.material) if part.material in assets.MATERIALS else {"color": "#888888"}
        col = part.color or m["color"]
        op = 0.18 if part.group == "panel" else (0.35 if part.role == "floor" else 1.0)
        out.append((part.mesh, col, op, part.name))
    for roles, mesh in swaps.items():
        col = {"pack": "#2c5d8a", "gearbox": "#b8bcc2", "motor": "#3a3d42"}[roles[0]]
        out.append((mesh, col, 1.0, roles[0]))
    # shock as a static coil-over between its eyes (reference pose)
    sh = g.shock
    try:
        top, bot = np.asarray(sh["top"]), np.asarray(sh["bottom_ref"])
        out.append((pv.Cylinder(center=(top + bot) / 2, direction=top - bot, radius=0.02,
                                height=float(np.linalg.norm(top - bot))), "#c9a227", 1.0, "shock"))
    except Exception:  # noqa: BLE001
        pass
    return out, g


def _bars_png(rows, k_show, grow, total, target, s2, rng, title_extra=""):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(WB / 100, H / 100), dpi=100)
    fig.patch.set_facecolor(BG)
    ax = fig.add_axes([0.40, 0.17, 0.55, 0.70])
    ax.set_facecolor(BG)
    n = len(rows)
    ys = np.arange(n)[::-1]
    for i, r in enumerate(rows):
        if i > k_show:
            continue
        f = 1.0 if i < k_show else grow
        ax.barh(ys[i], r["kg"] * f, color=r["color"], height=0.72)
        lo, hi = r["range_kg"]
        if f >= 1.0:
            ax.plot([lo, hi], [ys[i], ys[i]], color="#222222", lw=1.2)
            ax.plot([lo, lo], [ys[i] - 0.18, ys[i] + 0.18], color="#222222", lw=1.2)
            ax.plot([hi, hi], [ys[i] - 0.18, ys[i] + 0.18], color="#222222", lw=1.2)
            ax.text(max(hi, r["kg"]) + 0.4, ys[i], f"{r['kg']:.1f}", va="center", fontsize=10, color="#222222")
    ax.set_yticks(ys)
    ax.set_yticklabels([r["subsystem"] for r in rows], fontsize=10.5)
    ax.set_xlabel("kg (bar = nominal, whisker = range)", fontsize=10)
    ax.set_xlim(0, max(r["range_kg"][1] for r in rows) * 1.22)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    shown = sum(r["kg"] for i, r in enumerate(rows) if i < k_show) + (rows[k_show]["kg"] * grow if k_show < n else 0)
    fig.text(0.05, 0.955, "Kerb mass budget (phase 1)", fontsize=17, weight="bold", color="#222222")
    fig.text(0.05, 0.925, f"running total {shown:6.1f} kg", fontsize=13, color="#222222", family="monospace")
    # total gauge
    gx = fig.add_axes([0.08, 0.06, 0.86, 0.035])
    gx.set_facecolor("#e5e0d4")
    gx.barh(0, shown, color="#2c5d8a" if shown <= target else "#b5562f", height=1)
    gx.axvline(target, color="#222222", lw=2)
    gx.axvline(s2, color="#9b2d20", lw=2, ls="--")
    gx.set_xlim(0, max(rng[1], s2) * 1.03)
    gx.set_yticks([])
    gx.tick_params(labelsize=9)
    gx.text(target, 1.25, f"target {target:.0f}", ha="right", fontsize=9, transform=gx.get_xaxis_transform())
    gx.text(s2, 1.25, f" S2 {s2:.0f}", ha="left", fontsize=9, color="#9b2d20", transform=gx.get_xaxis_transform())
    if title_extra:
        fig.text(0.05, 0.895, title_extra, fontsize=10.5, color="#333333")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100, facecolor=BG)
    plt.close(fig)
    from PIL import Image

    buf.seek(0)
    return np.asarray(Image.open(buf).convert("RGB").resize((WB, H)))


def _quadrant(pv, c, r):
    """Crash-test CoM marker: sphere in 4 alternating black / yellow quadrants (two meshes)."""
    s = pv.Sphere(radius=r, center=c, theta_resolution=48, phi_resolution=48)
    d = s.points - np.asarray(c)
    q = (np.sign(d[:, 0] + 1e-12) * np.sign(d[:, 2] + 1e-12)) > 0
    s["q"] = q.astype(float)
    return s


def render_budget_video(items, res, mp4: Path, stills_dir: Path, seconds: float = 18.0, log=print) -> Path:
    import imageio.v2 as imageio

    pv = _pv()
    stills_dir.mkdir(parents=True, exist_ok=True)
    bud = res["budget"]
    rows = [dict(r) for r in bud["subsystems"]]
    for i, r in enumerate(rows):
        r["color"] = PALETTE[i % len(PALETTE)]
    parts, _g = _scene_parts(log)
    pl = pv.Plotter(off_screen=True, window_size=(W3, H))
    pl.set_background(BG)
    pl.enable_anti_aliasing("ssaa")
    ground = pv.Plane(center=(0.6, 0, 0), direction=(0, 0, 1), i_size=2.6, j_size=1.3, i_resolution=26,
                      j_resolution=13)
    pl.add_mesh(ground, color="#d9d4c7", style="wireframe", opacity=0.5)
    for mesh, col, op, _n in parts:
        pl.add_mesh(mesh, color=col, opacity=op, smooth_shading=True, specular=0.25, ambient=0.18)
    # subsystem markers
    mtot = bud["kerb_kg"]
    markers = []
    for r in rows:
        c = np.asarray(r["com_mm"]) * 1e-3
        rad = 0.022 + 0.05 * (r["kg"] / mtot) ** (1 / 3)
        markers.append((pv.Sphere(radius=rad, center=c, theta_resolution=32, phi_resolution=32), r["color"], c))
    kc = np.asarray(bud["com_mm"]) * 1e-3
    dyn_c = np.asarray(res["dynamics_assumes"]["kerb_com_mm"]) * 1e-3
    rid_c = np.asarray(res["kerb_plus_rider"]["com_mm"]) * 1e-3
    n = int(seconds * FPS)
    t_bars = 0.62 * seconds
    k_per = t_bars / len(rows)
    focus = np.array([0.58, 0.0, 0.56])
    writer = imageio.get_writer(str(mp4), fps=FPS, codec="libx264", quality=8, macro_block_size=8,
                                ffmpeg_log_level="error")
    added = set()
    final_added = False
    title = pl.add_text(" ", position=(20, H - 60), font_size=15, color="#222222")
    sub = pl.add_text(" ", position=(20, 20), font_size=11, color="#333333")
    still_at = {int(0.35 * n): "mass_budget_build.png", n - 5: "mass_budget_final.png"}
    rng = bud["range_kg"]
    extra = (f"kerb {bud['kerb_kg']:.1f} kg (range {rng[0]:.0f}-{rng[1]:.0f}, 1-sigma +-{bud['sigma_kg']:.1f}); "
             f"target {res['target_kg']:.0f} kg")
    for f in range(n):
        t = f / FPS
        k_show = min(int(t / k_per), len(rows))
        grow = 0.0 if k_show >= len(rows) else min(1.0, (t - k_show * k_per) / (0.6 * k_per))
        for i in range(min(k_show + 1, len(rows))):
            if i not in added and (i < k_show or grow > 0.05):
                sph, col, _c = markers[i]
                pl.add_mesh(sph, color=col, smooth_shading=True, specular=0.4, name=f"m{i}")
                added.add(i)
        if k_show < len(rows) and not final_added:
            r = rows[k_show]
            title.input = (f"{r['subsystem']}: {r['kg']:.1f} kg  (CoM x {r['com_mm'][0]:.0f}, "
                             f"z {r['com_mm'][2]:.0f} mm)")
        if t >= t_bars and not final_added:
            for i in range(len(markers)):
                pl.remove_actor(f"m{i}")
                sph, col, _c = markers[i]
                pl.add_mesh(sph, color=col, opacity=0.3, smooth_shading=True, name=f"m{i}")
            q = _quadrant(pv, kc, 0.055)
            pl.add_mesh(q, scalars="q", cmap=["#111111", "#f2c200"], show_scalar_bar=False, smooth_shading=True,
                        name="kerb_com")
            pl.add_mesh(pv.Line(kc, [kc[0], kc[1], 0.0]), color="#111111", line_width=3, name="drop")
            pl.add_mesh(pv.Sphere(radius=0.035, center=dyn_c), color="#8a8a8a", opacity=0.45, name="dyn_com")
            pl.add_mesh(pv.Line(dyn_c, [dyn_c[0], dyn_c[1], 0.0]), color="#8a8a8a", line_width=2, name="drop2")
            qr = _quadrant(pv, rid_c, 0.03)
            pl.add_mesh(qr, scalars="q", cmap=["#111111", "#ffffff"], show_scalar_bar=False, name="rider_com")
            pl.add_point_labels(np.array([kc + [0, 0, 0.09], dyn_c + [0, 0, -0.07], rid_c + [0, 0, 0.07]]),
                                [f"kerb CoM {bud['com_mm'][0]:.0f} / {bud['com_mm'][2]:.0f} mm",
                                 f"dynamics assumes {dyn_c[0] * 1e3:.0f} / {dyn_c[2] * 1e3:.0f}",
                                 f"+ 75 kg rider {rid_c[0] * 1e3:.0f} / {rid_c[2] * 1e3:.0f}"],
                                font_size=16, text_color="#111111", shape_color="#ffffff", shape_opacity=0.75,
                                point_size=1, show_points=False, always_visible=True, name="labels")
            title.input = (f"Kerb {bud['kerb_kg']:.1f} kg  ({res['over_target_kg']:+.1f} kg vs "
                             f"{res['target_kg']:.0f} kg target)   front {100 * bud['front_fraction']:.1f} %")
            final_added = True
        sub.input = ("spheres: subsystem CoM (volume ~ mass, colour = bar)\nyellow/black: kerb CoM   white/black: "
                     "kerb + 75 kg rider   grey: rough_scooter.yaml\nbody panels translucent stand-ins; CoM x / z in mm "
                     "from the rear contact patch")
        a = np.radians(-150 + 60 * min(1.0, t / (0.75 * seconds)))
        e = np.radians(6 + 14 * (1 - min(1.0, t / (0.75 * seconds))))
        dist = 3.6
        pl.camera.position = focus + dist * np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
        pl.camera.focal_point = focus
        pl.camera.up = (0, 0, 1)
        pl.render()
        img3 = pl.screenshot(return_img=True)[:, :, :3]
        bars = _bars_png(rows, k_show, grow, bud["kerb_kg"], res["target_kg"], res["s2_max_kg"], rng, extra)
        frame = np.concatenate([img3, bars], axis=1)
        writer.append_data(frame)
        if f in still_at:
            imageio.imwrite(stills_dir / still_at[f], frame)
    writer.close()
    pl.close()
    log(f"mass video: {mp4}")
    return mp4
