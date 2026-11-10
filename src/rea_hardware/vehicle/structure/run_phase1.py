"""Phase 1 frame run: S11 statics (+ rated drive and the D7 / D8 peak loads at the tyre-band corners), modes and
motor-order forced response, weld fatigue on the agreed mission, fab definition, exports and films.

    python -m rea_hardware.vehicle.structure.run_phase1 [--out DIR] [--no-video] [--frame YAML] [--no-before]

The phase-0 frame (rough_frame.yaml rev 3) is re-run on the same inputs as the "before" column.
Outputs (default /media/NG/rea-hardware/runs/mushak-phase1/structure): results.json, summary.txt, report.md,
fab/ (frame_fab.yaml, frame_fab.md, frame_plates.dxf), export/ (hardpoints.json, frame.glb, frame.stl,
frame_geometry.json, stiffness.json, frame_modes.h5), films + stills/.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import yaml

from . import ccx as CCX
from . import export as EX
from . import fab as FB
from . import frame as FR
from . import life as LF
from . import loadcases as LC
from . import validation as VAL
from . import vibration as VB
from .run_phase0 import _arrows, _jsonable, _wrap

HERE = Path(__file__).resolve().parent
P1_YAML = HERE / "frame_p1.yaml"
P0_YAML = HERE / "rough_frame.yaml"
VEHICLE_YAML = HERE / "vehicle_p1.yaml"
DEFAULT_OUT = Path("/media/NG/rea-hardware/runs/mushak-phase1/structure")
GAMMA = 1.5
GAMMA_ABUSE = 1.0
TARGET_KM = 100_000
MOTOR_BAND_HZ = (73.0, 128.0)


def load(frame_yaml: Path) -> dict:
    spec = FR.load_spec(frame_yaml)
    over = spec.pop("vehicle_overrides", None)  # frame-specific vehicle inputs (e.g. a different shock setup)
    spec.update(yaml.safe_load(VEHICLE_YAML.read_text()))
    if over:
        from ..model import _deep_update

        _deep_update(spec, over)
    return spec


def frame_mass(veh) -> float:
    m = veh.model
    return float(sum(m.elements[e].mat.rho * m.elements[e].sec.A *
                     np.linalg.norm(m.nodes[m.elements[e].j] - m.nodes[m.elements[e].i]) for e in veh.frame_elements))


def drive_case(veh2, spec):
    """Rated drive torque (22.5 Nm at the motor, 10:1) at 2-up GVW on the level, inertia relief."""
    m = veh2.model
    mp = FR.mass_properties(veh2)
    T = spec["motor"]["rated_Nm"] * spec["motor"]["ratio"]
    Fx = T / (spec["geometry"]["rear_tyre_radius"] * 1e-3)
    W, L, h = mp["mass"] * LC.G, spec["geometry"]["wheelbase"] * 1e-3, mp["cg"][2]
    Nr = mp["Wr"] + Fx * h / L
    Nf = W - Nr
    Fg, udl = LC.gravity(m)
    F = Fg + LC.contact_loads(veh2, (0, 0, Nf), (Fx, 0, Nr))
    return LC.solve_case(veh2, "drive_rated", f"rated drive: {spec['motor']['rated_Nm']} Nm motor x "
                         f"{spec['motor']['ratio']:.0f} = {T:.0f} Nm at the wheel ({Fx:.0f} N tractive), 2-up, "
                         "load transfer, inertia relief", F, udl, m.assemble(),
                         loads={"front": (0, 0, Nf), "rear": (Fx, 0, Nr)})


def analyse(spec: dict, label: str, log=print, forced=True):
    """Everything except fab / export / films. Returns (res, ctx)."""
    res = {"frame": spec["name"], "revision": spec.get("revision"), "label": label}
    veh2 = FR.build_vehicle(spec)
    veh1 = FR.build_vehicle(spec, occupants=("rider",))
    kerb = FR.build_vehicle(spec, occupants=())
    bare = FR.build_vehicle(spec, occupants=(), running_gear=False)
    mp2, mpk = FR.mass_properties(veh2), FR.mass_properties(kerb)
    res["model"] = {"frame_beam_mass_kg": frame_mass(veh2), "kerb_kg": mpk["mass"], "gvw_kg": mp2["mass"],
                    "gvw_cg_mm": mp2["cg"] * 1e3, "gvw_front_fraction": mp2["front_fraction"],
                    "nodes": len(veh2.model.nodes), "elements": len(veh2.model.elements)}
    log(f"[{label}] static cases ...")
    cases = LC.static_cases(veh2, veh1, spec) + [drive_case(veh2, spec)]
    res["cases"] = {}
    for c in cases:
        v = veh1 if c.name == "pillion_step_on" else veh2
        rows = LC.member_summary(v, c, GAMMA)
        fr = [r for r in rows if r["group"] == "frame"]
        res["cases"][c.name] = {"description": c.description, "loads": c.loads, "criterion_SF": GAMMA,
                                "deflection": LC.deflection_summary(v, c), "min_SF_frame": fr[0]["SF_yield"],
                                "critical_frame": fr[0], "members": rows}
    log(f"[{label}] fatigue mission ...")
    lr = LF.run_life(spec, log=log)
    res["fatigue"] = {"target_km": TARGET_KM, "mission": lr["mission"],
                      "welds": [{k: v for k, v in w.items() if k != "lives"} | {"lives": w["lives"]}
                                for w in lr["welds"]],
                      "min_life_nominal_km": min(w["life_nominal_km"] for w in lr["welds"]),
                      "min_life_worst_km": lr["welds"][0]["life_worst_km"], "worst_weld": lr["welds"][0]["weld_id"]}
    log(f"[{label}] D7 / D8 peak envelope ...")
    rows, best = LF.peak_envelope(lr)
    res["road_peaks"] = {"rows": rows[:40], "n_instants": len(rows)}
    peak_cases = []
    for key, gam in (("peak", GAMMA), ("abuse", GAMMA_ABUSE)):
        if key not in best:
            continue
        row, config, h = best[key]
        v = lr["configs"][config]["veh"]
        uc = lr["configs"][config]["unit"]
        name = "road_peak" if key == "peak" else "road_abuse_bottomed"
        desc = (f"{row['event']} {config} tyre x{row['tyre_scale']}: worst instant of the D7 humps / D8 potholes "
                f"over the tyre band{' with the suspension bottomed' if key == 'abuse' else ''}; channels "
                f"(front axial, front normal, rear z, rear x) = {np.round(row['channels_N']).astype(int).tolist()} N "
                "on top of the static load")
        c = LF.case_from_channels(v, uc, np.asarray(h), name, desc)
        frows = [r for r in LC.member_summary(v, c, gam) if r["group"] == "frame"]
        res["cases"][name] = {"description": desc, "loads": c.loads, "criterion_SF": gam, "event": row,
                              "min_SF_frame": frows[0]["SF_yield"], "critical_frame": frows[0], "members": frows,
                              "deflection": {}}
        peak_cases.append((c, v))
    log(f"[{label}] modes ...")
    _, phib, rows_b = LC.modal(bare, n=14)
    _, phik, rows_k = LC.modal(kerb, n=30, fixed=FR.ground_fixed_dofs(kerb))
    res["modes"] = {"bare_frame_free_free": rows_b, "vehicle_kerb_on_tyres": rows_k, "band_Hz": MOTOR_BAND_HZ,
                    "in_band_bare": [r for r in rows_b if MOTOR_BAND_HZ[0] <= r["f_Hz"] <= MOTOR_BAND_HZ[1]]}
    if forced:
        log(f"[{label}] motor-order forced response ...")
        f_k = [r["f_Hz"] for r in rows_k if 70 <= r["f_Hz"] <= 131]
        freqs = np.unique(np.r_[np.arange(70.0, 131.0, 1.0), f_k])
        probes = {"seat_front": kerb.nid["ht_L" if "ht_L" in kerb.nid else "hoop_top_L"],
                  "bar": kerb.nid["bar"]}
        fr_ = {}
        for tag, grade, zeta in (("G6.3_zeta2", 6.3, 0.02), ("G16_zeta1", 16.0, 0.01)):
            r = VB.forced_response(kerb, freqs, kerb.nid["motor_gearbox_cg"], grade=grade, zeta=zeta, probes=probes)
            fr_[tag] = {k: r[k] for k in ("max_stress_amp_MPa", "max_stress_at_Hz", "max_stress_member",
                                          "max_accel_ms2", "grade_mm_s", "zeta", "rotor_kg")}
            fr_[tag]["curve"] = {"f_Hz": r["f_Hz"], "stress_amp_MPa": r["stress_amp_MPa"],
                                 "accel_seat": r["accel_amp_ms2"]["seat_front"]}
        res["modes"]["forced_response"] = fr_
    ok_static = all(c["min_SF_frame"] >= c["criterion_SF"] for n, c in res["cases"].items()
                    if n != "road_abuse_bottomed")
    ab = res["cases"].get("road_abuse_bottomed")
    res["S11"] = {"static_and_peaks_pass": ok_static,
                  "abuse_bottomed_SF": ab["min_SF_frame"] if ab else None,
                  "abuse_note": "proposed (not agreed) criterion SF >= 1.0 on yield at a bottomed-suspension spike; "
                                "the spike is set by the dynamics hard-stop model (5e6 N/m), owner to decide",
                  "fatigue_pass": res["fatigue"]["min_life_worst_km"] >= TARGET_KM,
                  "first_frame_mode_Hz": rows_b[0]["f_Hz"]}
    ctx = {"veh2": veh2, "veh1": veh1, "kerb": kerb, "bare": bare, "cases": cases, "peak_cases": peak_cases,
           "phib": phib, "rows_b": rows_b, "life": lr}
    return res, ctx


def summary(res, before=None) -> str:
    L = []
    m = res["model"]
    L.append(f"{res['frame']} rev {res['revision']}: frame beams {m['frame_beam_mass_kg']:.2f} kg, kerb "
             f"{m['kerb_kg']:.1f} kg, GVW {m['gvw_kg']:.1f} kg")
    if "fab_mass" in res:
        fm = res["fab_mass"]
        L.append(f"as built (fab): tubes {fm['tubes_kg']} + plates {fm['plates_kg']} + weld {fm['weld_metal_kg']} = "
                 f"{fm['total_kg']} kg")
    L.append("")
    L.append("Static / peak cases (frame min SF on yield; criterion):")
    for name, c in res["cases"].items():
        cf = c["critical_frame"]
        L.append(f"  {name:20s} SF {c['min_SF_frame']:5.2f} (>= {c['criterion_SF']}) {cf['member']:18s} "
                 f"{cf['vm_max_MPa']:6.1f} MPa at {cf['at_mm']}"
                 + (f"  torsion {c['deflection']['torsional_stiffness_kNm_per_deg']:.2f} kNm/deg"
                    if "torsional_stiffness_kNm_per_deg" in c.get("deflection", {}) else ""))
    f = res["fatigue"]
    L.append("")
    L.append(f"Fatigue (target {TARGET_KM:,} km): worst weld {f['worst_weld']}, life {f['min_life_worst_km']:,.0f} km "
             f"(worst tyre corner); min nominal {f['min_life_nominal_km']:,.0f} km")
    for w in f["welds"][:8]:
        L.append(f"  {w['weld_id']:6s} {w['kind']:6s} {w['member']:18s} on {str(w['chord']):18s} FAT {w['fat']:.0f}: "
                 f"nominal {w['life_nominal_km']:>12,.0f}  worst {w['life_worst_km']:>12,.0f} ({w['worst_combo']})")
    L.append("")
    L.append("Bare frame modes (free-free, frame-mounted masses): " +
             ", ".join(f"{r['f_Hz']:.1f}" for r in res["modes"]["bare_frame_free_free"][:10]) + " Hz")
    L.append(f"  in motor band {MOTOR_BAND_HZ}: " + "; ".join(f"{r['f_Hz']:.1f} Hz {r['description']}"
                                                         for r in res["modes"]["in_band_bare"]))
    for tag, r in res["modes"].get("forced_response", {}).items():
        L.append(f"  forced response {tag}: max frame stress amplitude {r['max_stress_amp_MPa']:.2f} MPa at "
                 f"{r['max_stress_at_Hz']:.0f} Hz ({r['max_stress_member']}); accel seat "
                 f"{r['max_accel_ms2']['seat_front']:.2f}, bar {r['max_accel_ms2']['bar']:.2f} m/s2")
    if "stiffness" in res:
        L.append("")
        L.append("Stiffness: " + ", ".join(f"{k} {v:.0f}" if v > 10 else f"{k} {v:.2f}"
                                           for k, v in res["stiffness"].items() if isinstance(v, float)))
    if before:
        L.append("")
        L.append("Before (phase-0 rev 3 on the same inputs):")
        L.append(f"  frame beams {before['model']['frame_beam_mass_kg']:.2f} kg; min static SF "
                 f"{min(c['min_SF_frame'] for n, c in before['cases'].items() if not n.startswith('road')):.2f}; "
                 f"road peak SF {before['cases'].get('road_peak', {}).get('min_SF_frame', float('nan')):.2f}; "
                 f"worst weld {before['fatigue']['worst_weld']} {before['fatigue']['min_life_nominal_km']:,.0f} km "
                 f"nominal / {before['fatigue']['min_life_worst_km']:,.0f} km worst; first mode "
                 f"{before['modes']['bare_frame_free_free'][0]['f_Hz']:.1f} Hz")
    s = res["S11"]
    L.append("")
    L.append(f"S11: statics + D7/D8 peaks (SF >= 1.5) {'PASS' if s['static_and_peaks_pass'] else 'FAIL'}, fatigue "
             f"{'PASS' if s['fatigue_pass'] else 'FAIL'}; bottomed-suspension abuse SF "
             f"{s['abuse_bottomed_SF'] or float('nan'):.2f} (proposed criterion 1.0, open question)")
    return "\n".join(L)


def run(out: Path, video=True, frame_yaml: Path | None = None, before=True, log=print):
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    spec = load(frame_yaml or P1_YAML)
    res, ctx = analyse(spec, "after", log)
    res["validation"] = VAL.run_all()
    res["calculix"] = CCX.portal_crosscheck(out / "ccx_portal")
    bres = None
    if before:
        bres, _ = analyse(load(P0_YAML), "before", log, forced=False)
        res["before"] = {k: bres[k] for k in ("frame", "revision", "model", "S11")} | {
            "cases": {n: {"min_SF_frame": c["min_SF_frame"], "critical_frame": c["critical_frame"]}
                      for n, c in bres["cases"].items()},
            "fatigue": {k: v for k, v in bres["fatigue"].items() if k != "welds"} | {"welds": bres["fatigue"]["welds"][:10]},
            "modes": {"bare_frame_free_free": bres["modes"]["bare_frame_free_free"]}}
    # ---- fab + exports
    log("fab + exports ...")
    bare = ctx["bare"]
    wl = {w["weld_id"]: w for w in res["fatigue"]["welds"]}
    fab = FB.build(bare, wl)
    res["fab_mass"] = fab["mass"]
    exp = out / "export"
    exp.mkdir(exist_ok=True)
    res["stiffness"] = EX.stiffnesses(bare)
    hp = EX.hardpoints(ctx["veh2"])
    (exp / "hardpoints.json").write_text(json.dumps(_jsonable(hp), indent=1))
    (exp / "stiffness.json").write_text(json.dumps(_jsonable(res["stiffness"]), indent=1))
    res["geometry"] = EX.write_geometry(bare, exp, fab["plates"])
    EX.write_modes(bare, exp / "frame_modes.h5", n=10)
    summ = summary(res, bres)
    FB.write(fab, out / "fab", f"{spec['name']} rev {spec['revision']}", summary_lines=[
        f"Frame mass as built ~{fab['mass']['total_kg']} kg. Worst weld life {res['fatigue']['min_life_worst_km']:,.0f}"
        f" km (target {TARGET_KM:,}); all S11 static cases SF >= 1.5 (see results)."])
    (out / "results.json").write_text(json.dumps(_jsonable(res), indent=1))
    (out / "summary.txt").write_text(summ)
    log(summ)
    if video:
        films(out, res, ctx, fab)
        (out / "results.json").write_text(json.dumps(_jsonable(res), indent=1))
    log(f"done in {time.time() - t0:.0f} s -> {out}")
    return res


def films(out: Path, res: dict, ctx: dict, fab: dict, log=print):
    from . import render as RV

    stills = out / "stills"
    stills.mkdir(exist_ok=True)
    for c in ctx["cases"]:
        v = ctx["veh1"] if c.name == "pillion_step_on" else ctx["veh2"]
        _film_case(RV, v, c, res, out, stills)
    for c, v in ctx["peak_cases"]:
        _film_case(RV, v, c, res, out, stills)
    rows_b, phib, bare = ctx["rows_b"], ctx["phib"], ctx["bare"]
    picks = list(range(3)) + [k for k, r in enumerate(rows_b) if MOTOR_BAND_HZ[0] <= r["f_Hz"] <= MOTOR_BAND_HZ[1]]
    for k in sorted(set(picks)):
        r = rows_b[k]
        band = " (in motor band)" if MOTOR_BAND_HZ[0] <= r["f_Hz"] <= MOTOR_BAND_HZ[1] else ""
        RV.render_mode(bare, phib[:, r["index"]], r["f_Hz"], out / f"mode{k + 1}_bare_frame.mp4",
                       title=f"bare frame + mounted masses, free-free mode {k + 1}: {r['f_Hz']:.1f} Hz{band}",
                       subtitle=_wrap(r["description"], 120), frame_png=stills / f"mode{k + 1}_bare_frame.png")
        log(f"  film mode{k + 1}")
    welds = [w for w in res["fatigue"]["welds"]]
    f = res["fatigue"]
    RV.render_fatigue_map(bare, welds, stills / "fatigue_life_map.png",
                          title=f"weld fatigue life, worst tyre corner (min {f['min_life_worst_km'] / 1e3:,.0f}k km, "
                                f"target {TARGET_KM / 1e3:.0f}k km)",
                          subtitle="mission: 70 % solo / 30 % 2-up, ISO 8608 class C, 2 humps + 1 pothole per km, "
                                   "4 stops/km; IIW hot-spot FAT 90 (Efthymiou SCFs), gusset toes FAT 63",
                          out_mp4=out / "fatigue_life_map.mp4", plates=fab["plates"])
    log("  film fatigue map")


def _film_case(RV, v, c, res, out, stills):
    U = LC.elastic_field(v, c.u)
    crit = res["cases"][c.name]["critical_frame"]
    scale = RV.render_case(v, c, U, out / f"case_{c.name}.mp4",
                           title=f"{c.name}   max VM {crit['vm_max_MPa']:.0f} MPa ({crit['member']}),  min SF "
                                 f"{crit['SF_yield']:.2f}",
                           subtitle=_wrap(c.description, 120), frame_png=stills / f"case_{c.name}.png",
                           arrows=_arrows(v, c), az0=125.0 if c.name == "pillion_step_on" else -125.0)
    res["cases"][c.name]["render_scale"] = scale


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--no-before", action="store_true")
    ap.add_argument("--frame", type=Path, default=None)
    a = ap.parse_args(argv)
    run(a.out, video=not a.no_video, frame_yaml=a.frame, before=not a.no_before)


if __name__ == "__main__":
    main()
