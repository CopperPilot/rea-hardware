"""Render the event videos.

    python -m rea_hardware.vehicle.render [RUN_DIR] [--only name,...] [--config overrides.yaml] [--workers 4]

Writes <RUN_DIR>/videos/<name>.mp4 + stills + <name>.quality.{json,md} (the visual quality gate) and a montage.
The job list is ``jobs(run_dir)``: D1, D3, D7 30/40 km/h solo and 2-up, one tyre-band ghost video (D3 entry with
the soft/low-grip and stiff/high-grip corners as ghosts) and one Adams-style explanatory video (D7 40 km/h 2-up:
force vectors, CoM, section view, captions from metrics.json).
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..events.common import DEFAULT_OUT
from .config import Ghost, Plot, RenderConfig, Shot, SlowMo, preset


def _metrics(run_dir, name):
    p = Path(run_dir) / name / "metrics.json"
    return json.loads(p.read_text()) if p.exists() else {}


def _d7(run_dir, name, speed):
    from .replay import Replay

    rp = Replay(Path(run_dir) / name / "replay.h5")
    v = speed / 3.6
    fx = rp.hp["front_axle"][0]
    f = rp.scene.get("hump") or {"x0": rp.scene["potholes"][0]["x0"], "chord": rp.scene["potholes"][0]["width"]}
    t_front = (f["x0"] - fx - 0.4) / v  # front tyre meets the hump / pothole
    t_out = (f["x0"] + f["chord"] + 1.2) / v  # rear tyre leaves it
    cfg = preset("D7")
    cfg.t_range = (max(0.0, t_front - 1.0), min(rp.t[-1], t_out + 0.9))
    cfg.slowmo = [SlowMo(t_front - 0.05, t_out + 0.25, 0.25, "over the hump")]
    cfg.stills = (t_front + 0.10, (t_front + t_out) / 2, t_out - 0.05)
    return cfg


def jobs(run_dir=DEFAULT_OUT):
    run_dir = Path(run_dir)
    J = {}
    # D1: launch in slow motion, then real time to the 75 m line
    c = preset("D1")
    c.slowmo = [SlowMo(0.0, 1.0, 0.5, "launch")]
    c.stills = (0.6, 3.0, 6.5)
    J["d1_acceleration"] = ("d1_acceleration", c)
    # D2: 60-0 km/h CBS braking
    if (run_dir / "d2_braking" / "replay.h5").exists():
        c = preset("D2")
        c.shots = [Shot("side", t1=1.8, distance=5.8, height=1.0, fov_deg=34, azimuth_deg=-15),
                   Shot("chase", t0=1.8, distance=5.2, height=1.6, azimuth_deg=-30, fov_deg=38)]
        c.stills = (0.8, 1.8, 3.2)
        J["d2_braking"] = ("d2_braking", c)
    # D3: the whole figure eight
    c = preset("D3")
    c.stills = (5.0, 10.0, 16.0, 21.0, 26.0)
    J["d3_skidpad"] = ("d3_skidpad", c)
    # D4: autocross opening section (first 24 s through the turns and S-bend)
    if (run_dir / "d4_autocross" / "replay.h5").exists():
        c = preset("D4")
        c.t_range = (0.0, 24.0)
        c.shots = [Shot("chase", t1=12.0, distance=5.4, height=2.1, azimuth_deg=-25, fov_deg=42),
                   Shot("top", t0=12.0, height=8.5, fov_deg=48)]
        c.stills = (4.0, 9.0, 16.0)
        J["d4_autocross"] = ("d4_autocross", c)
    # D9: ISO 8608 Class B road at 40 km/h
    if (run_dir / "d9_ride_classB_40kmh" / "replay.h5").exists():
        c = preset("D9")
        c.t_range = (0.5, 6.5)
        c.stills = (1.5, 3.5, 5.5)
        J["d9_ride_classB_40kmh"] = ("d9_ride_classB_40kmh", c)
    # D7: 30 / 40 km/h, solo and 2-up
    for s in (30, 40):
        for tag in ("", "_2up"):
            n = f"d7_speed_breaker_{s}kmh{tag}"
            J[n] = (n, _d7(run_dir, n, s))
    # pothole (D8 profile, 100 x 500 mm) at 30 km/h solo: uses the pothole scene
    n = "d8_pothole_30kmh"
    if (run_dir / n / "replay.h5").exists():
        c = _d7(run_dir, n, 30)
        c.slowmo[0].label = "through the pothole"
        J[n] = (n, c)
    # uncertainty: D3 entry across the tyre band (nominal solid; soft/low and stiff/high corners as ghosts)
    c = preset("D3")
    c.title = "D3 Skidpad entry across the tyre band"
    c.subtitle = "solid: nominal   ghosts: soft/low and stiff/high band corners   0.65 g"
    c.t_range = (0.0, 9.0)
    c.shots = [Shot("chase", t1=4.5, distance=5.6, height=2.1, azimuth_deg=-30, fov_deg=44),
               Shot("top", t0=4.5, height=8.0, fov_deg=48)]
    c.slowmo = [SlowMo(1.6, 3.2, 0.33, "tyre-band corners at the turn-in")]
    ms, mh = _metrics(run_dir, "d3_skidpad_soft_low_dry"), _metrics(run_dir, "d3_skidpad_stiff_high_dry")

    def _corner(m, mu0):  # labels from the run's own variant (the band is +-10 % on grip since DESIGN.md s11)
        v = m.get("variant") or {}
        t = v.get("tyre") or {}
        return (float(v.get("mu", mu0)), t.get("Ky", "-"), t.get("Kg", "-"),
                1000 * t["sigma_a"] if "sigma_a" in t else float("nan"))

    lo, hi = _corner(ms, 0.72), _corner(mh, 0.88)
    c.ghosts = [Ghost(str(run_dir / "d3_skidpad_soft_low_dry" / "replay.h5"), f"soft/low corner (mu {lo[0]:.2f})",
                      "#d64541", 0.30),
                Ghost(str(run_dir / "d3_skidpad_stiff_high_dry" / "replay.h5"), f"stiff/high corner (mu {hi[0]:.2f})",
                      "#2f80ed", 0.30)]
    c.telemetry.plots = [p for p in c.telemetry.plots if p.title != "Speed"] + [
        Plot("Friction use", [_c("front", "front_mu_use*100", "%", "#c0392b"),
                              _c("rear", "rear_mu_use*100", "%", "#1f5fa8")], hlines=[(100.0, "grip limit")])]
    fell = ms.get("lean_max_deg", 0) > 45 or ms.get("status") == "fell"
    c.explain = [{"t0": 1.6, "t1": 3.4, "text": (
        f"At 0.65 g the soft/low corner (mu {lo[0]:.2f}) cannot hold the turn: front friction use passes 100 % and the "
        "scooter falls (red ghost). " if fell else
        f"All three tyre-band corners hold the 0.65 g turn (soft/low: mu {lo[0]:.2f}). ") +
        f"Corners: soft/low = mu {lo[0]:.2f}, Ky {lo[1]}, Kg {lo[2]} /rad, relaxation {lo[3]:.0f} mm; stiff/high = "
        f"mu {hi[0]:.2f}, Ky {hi[1]}, Kg {hi[2]}, {hi[3]:.0f} mm. Shaded bands in the plots span the corners."}]
    c.stills = (2.2, 2.75, 5.0)
    J["d3_uncertainty_ghosts"] = ("d3_skidpad", c)
    # Adams-style explanation: D7 40 km/h 2-up with force vectors, CoM, section view and captions
    n = "d7_speed_breaker_40kmh_2up"
    c = _d7(run_dir, n, 40)
    m = _metrics(run_dir, n)
    c.title = "2-up at 40 km/h over the hump: rear suspension and loads"
    c.subtitle = "D7 IRC:99 hump, 2-up, dry mu 0.80  |  right side, glass panels, tyre forces, whole-vehicle CoM, gravity"
    # rev 6: the shock is on the right, so the view is the right side with see-through panels (a mid-plane
    # section would cut either the shock or the pack away)
    c.vehicle.section = False
    c.vehicle.body_panels = "glass"
    c.overlays.com_marker = True
    c.overlays.gravity_vector = True
    c.overlays.slip_angle = False
    c.shots = [Shot("side", distance=6.2, height=0.95, fov_deg=30, azimuth_deg=-4)]  # right: the rear shock
    t0, t1 = c.slowmo[0].t0, c.slowmo[0].t1
    span = t1 - t0
    if m:
        c.explain = [
            {"t0": c.t_range[0], "t1": t0 + 0.02 * span,
             "text": f"2-up static sag already uses {m['rear_wheel_travel_static_mm']:.0f} of "
                     f"{m['rear_wheel_travel_available_mm']:.0f} mm rear travel (bump stop in the last 12 mm)."},
            {"t0": t0 + 0.02 * span, "t1": t0 + 0.45 * span,
             "text": f"Front tyre climbs the hump: fork to {m['fork_travel_max_mm']:.0f} mm, front wheel airborne "
                     f"{1000 * m['front_wheel_lift_s']:.0f} ms over the crest."},
            {"t0": t0 + 0.45 * span, "t1": t1,
             "text": f"Rear: wheel to {m['rear_wheel_travel_max_mm']:.0f} mm (shock {m['shock_stroke_max_mm']:.0f} of "
                     f"{m['shock_stroke_available_mm']:.0f} mm{', on the bump stop' if m['rear_bumpstop_engaged'] else ''}),"
                     f" rear load peaks at {m['peak_rear_Fz_N'] / 1000:.1f} kN "
                     f"({m['peak_rear_Fz_N'] / m['static_rear_Fz_N']:.1f}x static), seat {m['seat_az_peak_g']:.1f} g; "
                     f"rear wheel airborne {1000 * m['rear_wheel_lift_s']:.0f} ms. "
                     + ("No hard bottom-out: passes the 40 km/h rule." if m.get("pass_40kmh_rule") else
                        "Bottoms out: FAILS the 40 km/h rule.")},
        ]
    J["d7_40kmh_2up_explained"] = (n, c)
    # D10 wobble / weave: steer-torque pulse, compliant frame solid, rigid frame as the ghost
    for s in (60, 70):
        n = f"d10_steer_pulse_{s}kmh"
        if not (run_dir / n / "replay.h5").exists():
            continue
        m, mr = _metrics(run_dir, n), _metrics(run_dir, n + "_rigidframe")
        c = preset("D10")
        p = m.get("pulse", {"t0_s": 1.0, "torque_Nm": 25, "width_s": 0.05})
        c.title = f"D10 steer kick, {s} km/h"
        c.subtitle = (f"{p['torque_Nm']:.0f} N m x {1000 * p['width_s']:.0f} ms at the bars | solid: compliant frame "
                      f"(FEM hinges) | ghost: rigid")
        c.t_range = (p["t0_s"] - 0.4, p["t0_s"] + 1.6)
        c.slowmo = [SlowMo(p["t0_s"] - 0.05, p["t0_s"] + 0.9, 0.2, "pulse and wobble decay")]
        c.stills = (p["t0_s"] + 0.03, p["t0_s"] + 0.12, p["t0_s"] + 0.5)
        if mr:
            c.ghosts = [Ghost(str(run_dir / (n + "_rigidframe") / "replay.h5"), "rigid frame", "#2f80ed", 0.30)]
            c.band_from_ghosts = True

        def _lin(d):
            w = (d or {}).get("wobble_linear") or {}
            return f"{w['f_Hz']:.1f} Hz, zeta {w['zeta']:.2f}" if w.get("f_Hz") else "-"

        c.explain = [{"t0": p["t0_s"], "t1": p["t0_s"] + 1.6,
                      "text": f"Wobble (linearized): compliant {_lin(m)}, rigid {_lin(mr)}. So well damped that the "
                              f"steer kick dies out in about one cycle; peak frame twist "
                              f"{m.get('frame_twist_peak_deg', 0):.3f} deg, bend {m.get('frame_bend_peak_deg', 0):.3f} deg."}]
        J[n] = (n, c)
    n = "d8_pothole_30kmh_2up"
    if (run_dir / n / "replay.h5").exists():
        c = _d7(run_dir, n, 30)
        c.slowmo[0].label = "through the pothole, 2-up"
        J[n] = (n, c)
    # D10 below the hands-off range: rider-model slalom (events.low_speed)
    for s in (15, 25):
        n = f"d10_slalom_{s}kmh"
        if not (run_dir / n / "replay.h5").exists():
            continue
        from .replay import Replay

        rp = Replay(run_dir / n / "replay.h5")
        m = _metrics(run_dir, n)
        c = preset("D3")
        c.title = f"D10 low-speed slalom, {s} km/h (rider model)"
        c.subtitle = "below 30 km/h the rider must hold the line with normal steer effort (DESIGN.md s11)"
        T = float(rp.t[-1])
        c.t_range = (0.0, T)
        c.shots = [Shot("chase", t1=0.55 * T, distance=5.6, height=2.1, azimuth_deg=-25, fov_deg=44),
                   Shot("top", t0=0.55 * T, height=9.0, fov_deg=50)]
        c.stills = (0.3 * T, 0.5 * T, 0.75 * T)
        if m:
            c.explain = [{"t0": 0.0, "t1": T, "text": (
                f"Peak steer torque {m.get('steer_torque_peak_Nm', 0):.1f} N m (rms "
                f"{m.get('steer_torque_rms_Nm', 0):.1f}), path deviation {m.get('path_deviation_max_m', 0):.2f} m, "
                f"lean {m.get('roll_max_deg', 0):.0f} deg: {'PASS' if m.get('pass') else 'FAIL'}.")}]
        J[n] = (n, c)
    return J


def _c(label, expr, unit, color):
    from .config import Channel

    return Channel(label, expr, unit, color)


def _run(run_dir, out_name, replay_name, cfg: RenderConfig):
    from .engine import render_replay

    out = Path(run_dir) / "videos" / f"{out_name}.mp4"
    mp4, stills, rep = render_replay(Path(run_dir) / replay_name / "replay.h5", out, cfg)
    cfg.to_yaml(out.with_suffix(".render.yaml"))
    return str(mp4), stills, rep.get("machine_pass")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", nargs="?", default=str(DEFAULT_OUT))
    ap.add_argument("--only", default="")
    ap.add_argument("--config", default="", help="YAML merged into every job's render config")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-montage", action="store_true")
    a = ap.parse_args()
    J = jobs(a.run_dir)
    names = [n for n in J if not a.only or n in a.only.split(",")]
    import yaml

    over = yaml.safe_load(Path(a.config).read_text()) if a.config else None
    res = {}
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = {}
        for n in names:
            rep_name, cfg = J[n]
            if over:
                cfg = cfg.update(over)
            futs[n] = ex.submit(_run, a.run_dir, n, rep_name, cfg)
        for n in names:
            res[n] = futs[n].result()
            print(n, res[n][0], "quality machine pass:", res[n][2])
    if not a.no_montage and not a.only:
        from .engine import montage
        print(build_montage(a.run_dir, montage))


MONTAGE = [  # (video, title, subtitle, excerpt start s, duration s): keeps the montage short (~75 s)
    ("d1_acceleration", "D1 Acceleration", "0-40 km/h and 75 m, full throttle", 0.0, 7.0),
    ("d3_skidpad", "D3 Skidpad", "FS figure eight at 0.65 g, rider leaning in", 3.0, 8.0),
    ("d7_speed_breaker_30kmh", "D7 Speed breaker", "IRC:99 hump, 30 km/h, solo", 1.5, 5.5),
    ("d7_speed_breaker_30kmh_2up", "D7 Speed breaker", "IRC:99 hump, 30 km/h, 2-up", 1.5, 5.5),
    ("d7_speed_breaker_40kmh", "D7 Speed breaker", "IRC:99 hump, 40 km/h, solo", 1.5, 5.5),
    ("d7_speed_breaker_40kmh_2up", "D7 Speed breaker", "IRC:99 hump, 40 km/h, 2-up", 1.5, 5.5),
    ("d8_pothole_30kmh", "D8 Pothole", "100 mm deep x 500 mm, 30 km/h, solo", 1.0, 5.0),
    ("d3_uncertainty_ghosts", "Tyre uncertainty band", "D3 entry: nominal vs band corners", 1.0, 9.0),
    ("d10_steer_pulse_60kmh", "D10 Wobble", "steer-torque pulse, 60 km/h, compliant vs rigid frame", 0.0, 6.0),
    ("d10_steer_pulse_70kmh", "D10 Wobble", "steer-torque pulse, 70 km/h, compliant vs rigid frame", 0.0, 6.0),
    ("d7_40kmh_2up_explained", "Explained", "D7 40 km/h 2-up: forces, CoM, section", 0.0, 9.0),
]


def build_montage(run_dir, montage=None):
    if montage is None:
        from .engine import montage
    v = Path(run_dir) / "videos"
    rows = [r for r in MONTAGE if (v / f"{r[0]}.mp4").exists()]
    return montage([(v / f"{r[0]}.mp4", r[3], r[4]) for r in rows], v / "phase1_montage.mp4",
                   titles=[(r[1], r[2]) for r in rows])


if __name__ == "__main__":
    main()
