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
    t_front = (rp.scene["hump"]["x0"] - fx - 0.4) / v  # front tyre meets the hump
    t_out = (rp.scene["hump"]["x0"] + rp.scene["hump"]["chord"] + 1.2) / v  # rear tyre leaves it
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
    # D3: the whole figure eight
    c = preset("D3")
    c.stills = (5.0, 10.0, 16.0, 21.0, 26.0)
    J["d3_skidpad"] = ("d3_skidpad", c)
    # D7: 30 / 40 km/h, solo and 2-up
    for s in (30, 40):
        for tag in ("", "_2up"):
            n = f"d7_speed_breaker_{s}kmh{tag}"
            J[n] = (n, _d7(run_dir, n, s))
    # uncertainty: D3 entry across the tyre band (nominal solid; soft/low and stiff/high corners as ghosts)
    c = preset("D3")
    c.title = "D3 Skidpad entry across the tyre band"
    c.subtitle = "solid: nominal (mu 0.80)   ghosts: soft/low -20 % (mu 0.64), stiff/high +20 % (mu 0.96)   0.65 g"
    c.t_range = (0.0, 9.0)
    c.shots = [Shot("chase", t1=4.5, distance=6.5, height=2.6, azimuth_deg=-25, fov_deg=44),
               Shot("top", t0=4.5, height=8.0, fov_deg=48)]
    c.slowmo = [SlowMo(1.6, 3.2, 0.33, "worst corner loses the front")]
    c.ghosts = [Ghost(str(run_dir / "d3_skidpad_soft_low_dry" / "replay.h5"), "soft/low grip (mu 0.64)", "#d64541",
                      0.22),
                Ghost(str(run_dir / "d3_skidpad_stiff_high_dry" / "replay.h5"), "stiff/high grip (mu 0.96)",
                      "#2f80ed", 0.18)]
    c.telemetry.plots = [p for p in c.telemetry.plots if p.title != "Speed"] + [
        Plot("Friction use", [_c("front", "front_mu_use*100", "%", "#c0392b"),
                              _c("rear", "rear_mu_use*100", "%", "#1f5fa8")], hlines=[(100.0, "grip limit")])]
    c.explain = [{"t0": 1.6, "t1": 3.4, "text": "At 0.65 g the -20 % grip corner (mu 0.64) cannot hold the turn: "
                                                "front friction use passes 100 % and the scooter falls (red ghost). "
                                                "Nominal and stiff/high corners complete the skidpad; shaded bands "
                                                "in the plots span the corners."}]
    c.stills = (2.2, 2.75, 5.0)
    J["d3_uncertainty_ghosts"] = ("d3_skidpad", c)
    # Adams-style explanation: D7 40 km/h 2-up with force vectors, CoM, section view and captions
    n = "d7_speed_breaker_40kmh_2up"
    c = _d7(run_dir, n, 40)
    m = _metrics(run_dir, n)
    c.title = "Why 2-up at 40 km/h hits the rear bump stop"
    c.subtitle = "D7 IRC:99 hump, 2-up, dry mu 0.80  |  section view, tyre forces, whole-vehicle CoM, gravity"
    c.vehicle.section = True
    c.vehicle.body_panels = "section"
    c.overlays.com_marker = True
    c.overlays.gravity_vector = True
    c.overlays.slip_angle = False
    c.shots = [Shot("side", distance=6.2, height=0.95, fov_deg=30, azimuth_deg=-4)]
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
             "text": f"Rear: the shock reaches the bump stop ({m['rear_wheel_travel_max_mm']:.0f} mm), rear load "
                     f"peaks at {m['peak_rear_Fz_N'] / 1000:.1f} kN ({m['peak_rear_Fz_N'] / m['static_rear_Fz_N']:.1f}x"
                     f" static) and the seat sees {m['seat_az_peak_g']:.1f} g; the rear wheel then leaves the "
                     f"road for {1000 * m['rear_wheel_lift_s']:.0f} ms. No hard bottom-out: passes the 40 km/h rule."},
        ]
    J["d7_40kmh_2up_explained"] = (n, c)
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

        order = ["d1_acceleration", "d3_skidpad", "d7_speed_breaker_30kmh", "d7_speed_breaker_30kmh_2up",
                 "d7_speed_breaker_40kmh", "d7_speed_breaker_40kmh_2up", "d3_uncertainty_ghosts",
                 "d7_40kmh_2up_explained"]
        titles = {"d1_acceleration": ("D1 Acceleration", "0-40 km/h and 75 m, full throttle"),
                  "d3_skidpad": ("D3 Skidpad", "FS figure eight at 0.65 g, rider leaning in"),
                  "d7_speed_breaker_30kmh": ("D7 Speed breaker", "IRC:99 hump, 30 km/h, solo"),
                  "d7_speed_breaker_30kmh_2up": ("D7 Speed breaker", "IRC:99 hump, 30 km/h, 2-up"),
                  "d7_speed_breaker_40kmh": ("D7 Speed breaker", "IRC:99 hump, 40 km/h, solo"),
                  "d7_speed_breaker_40kmh_2up": ("D7 Speed breaker", "IRC:99 hump, 40 km/h, 2-up"),
                  "d3_uncertainty_ghosts": ("Tyre uncertainty band", "D3 entry: nominal vs +-20 % corners"),
                  "d7_40kmh_2up_explained": ("Explained", "D7 40 km/h 2-up: forces, CoM, section")}
        # excerpts (start s, duration s) so the montage stays short (~75 s)
        cuts = {"d1_acceleration": (0.0, 7.0), "d3_skidpad": (3.0, 8.0), "d7_speed_breaker_30kmh": (1.5, 5.5),
                "d7_speed_breaker_30kmh_2up": (1.5, 5.5), "d7_speed_breaker_40kmh": (1.5, 5.5),
                "d7_speed_breaker_40kmh_2up": (1.5, 5.5), "d3_uncertainty_ghosts": (1.0, 9.0),
                "d7_40kmh_2up_explained": (0.0, 9.0)}
        vids = [Path(a.run_dir) / "videos" / f"{n}.mp4" for n in order]
        vids = [v for v in vids if v.exists()]
        out = montage([(v, *cuts[v.stem]) for v in vids], Path(a.run_dir) / "videos" / "phase1_montage.mp4",
                      titles=[titles[v.stem] for v in vids])
        print(out)


if __name__ == "__main__":
    main()
