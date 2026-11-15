"""Phase 0 structure run: validation, CalculiX cross-check, S11 static cases, modes, fatigue, films.

    python -m rea_hardware.vehicle.structure.run_phase0 [--out DIR] [--no-video] [--frame YAML]

Writes results.json, summary.txt, results.h5 (nodes, elements, displacements, stresses, modes) and MP4s
(+ a PNG still per film for review) into DIR (default /media/NG/rea-hardware/runs/mushak-phase0/structure).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from . import ccx as CCX
from . import fatigue as FT
from . import frame as FR
from . import loadcases as LC
from . import validation as VAL

DEFAULT_OUT = Path("/media/NG/rea-hardware/runs/mushak-phase0/structure")
GAMMA = 1.5  # S11: stress <= yield / 1.5
FATIGUE_TARGET_KM = 100_000


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, float) and not np.isfinite(o):
        return None
    return o


def run(out: Path, video: bool = True, frame_yaml: Path | None = None, log=print):
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    spec = FR.load_spec(frame_yaml)
    res: dict = {"frame": spec["name"], "revision": spec.get("revision")}

    log("validation ...")
    res["validation"] = VAL.run_all()
    log("calculix cross-check ...")
    res["calculix"] = CCX.portal_crosscheck(out / "ccx_portal")

    log("models ...")
    veh2 = FR.build_vehicle(spec)  # 2-up GVW
    veh1 = FR.build_vehicle(spec, occupants=("rider",))
    kerb = FR.build_vehicle(spec, occupants=())
    bare = FR.build_vehicle(spec, occupants=(), running_gear=False)
    mp2, mpk = FR.mass_properties(veh2), FR.mass_properties(kerb)
    frame_kg = sum(veh2.model.elements[e].mat.rho * veh2.model.elements[e].sec.A *
                   np.linalg.norm(veh2.model.nodes[veh2.model.elements[e].j] - veh2.model.nodes[veh2.model.elements[e].i])
                   for e in veh2.frame_elements)
    res["model"] = {"nodes": len(veh2.model.nodes), "elements": len(veh2.model.elements),
                    "springs": len(veh2.model.springs), "frame_tube_mass_kg": frame_kg,
                    "kerb_kg": mpk["mass"], "gvw_kg": mp2["mass"], "kerb_cg_mm": mpk["cg"] * 1e3,
                    "gvw_cg_mm": mp2["cg"] * 1e3, "gvw_axle_loads_N": [mp2["Wf"], mp2["Wr"]],
                    "gvw_front_fraction": mp2["front_fraction"], "mass_items_kg": veh2.mass_items,
                    "derived": {k: v for k, v in veh2.derived.items() if k not in ("axis", "normal")}}

    log("static cases ...")
    cases = LC.static_cases(veh2, veh1, spec)
    res["cases"] = {}
    for c in cases:
        v = veh1 if c.name == "pillion_step_on" else veh2
        rows = LC.member_summary(v, c, GAMMA)
        frame_rows = [r for r in rows if r["group"] == "frame"]
        gear_rows = [r for r in rows if r["group"] != "frame"]
        res["cases"][c.name] = {"description": c.description, "loads": c.loads,
                                "deflection": LC.deflection_summary(v, c),
                                "min_SF_frame": frame_rows[0]["SF_yield"], "critical_frame": frame_rows[0],
                                "min_SF_running_gear": gear_rows[0]["SF_yield"] if gear_rows else None,
                                "critical_running_gear": gear_rows[0] if gear_rows else None,
                                "members": rows}

    log("modes ...")
    fk, phik, rows_k = LC.modal(kerb, n=8, fixed=FR.ground_fixed_dofs(kerb))
    fb, phib, rows_b = LC.modal(bare, n=8)
    res["modes"] = {"vehicle_kerb_on_tyres": rows_k, "bare_frame_free_free": rows_b}
    # excitation bands for S11 "clear of wheel hop and motor orders"
    Rr = spec["geometry"]["rear_tyre_radius"] * 1e-3
    wheel_hz = lambda kmh: kmh / 3.6 / (2 * np.pi * Rr)  # noqa: E731
    res["modes"]["excitation"] = {
        "rear_wheel_1x_Hz_at_70kmh": wheel_hz(70), "motor_1x_Hz_at_40_70kmh": [10 * wheel_hz(40), 10 * wheel_hz(70)],
        "note": "motor mechanical order = 10 x wheel (10:1 gearbox); electrical / cogging orders are higher"}

    log("fatigue ...")
    fat = FT.run_fatigue(veh2)
    sample = fat.pop("history_sample")
    res["fatigue"] = fat
    res["fatigue"]["min_life_km"] = fat["hotspots"][0]["life_km"]
    res["fatigue"]["target_km"] = FATIGUE_TARGET_KM

    # verdict
    frame_ok = all(c["min_SF_frame"] >= GAMMA for c in res["cases"].values())
    gear_ok = all(c["min_SF_running_gear"] is None or c["min_SF_running_gear"] >= GAMMA
                  for c in res["cases"].values())
    res["S11"] = {"static_frame_pass": frame_ok, "static_running_gear_pass": gear_ok,
                  "fatigue_pass": res["fatigue"]["min_life_km"] >= FATIGUE_TARGET_KM,
                  "first_frame_mode_Hz": rows_b[0]["f_Hz"]}

    _write_h5(out / "results.h5", veh2, veh1, cases, kerb, fk, phik, bare, fb, phib)
    (out / "results.json").write_text(json.dumps(_jsonable(res), indent=1))
    (out / "summary.txt").write_text(summary_text(res))
    _fatigue_plot(out / "fatigue_history.png", sample, fat)
    log(summary_text(res))

    if video:
        from . import render as RV

        stills = out / "stills"
        stills.mkdir(exist_ok=True)
        for c in cases:
            v = veh1 if c.name == "pillion_step_on" else veh2
            U = LC.elastic_field(v, c.u)
            crit = res["cases"][c.name]["critical_frame"]
            arrows = _arrows(v, c)
            scale = RV.render_case(
                v, c, U, out / f"case_{c.name}.mp4",
                title=f"{c.name}   max VM {crit['vm_max_MPa']:.0f} MPa ({crit['member']}),  min SF {crit['SF_yield']:.2f}",
                subtitle=_wrap(c.description, 120),
                frame_png=stills / f"case_{c.name}.png", arrows=arrows,
                az0=125.0 if c.name == "pillion_step_on" else -125.0)  # peg load is on the left side
            res["cases"][c.name]["render_scale"] = scale
            log(f"  film case_{c.name}.mp4 (deformation x{scale:g})")
        for k in range(3):
            r = rows_b[k]
            RV.render_mode(bare, phib[:, r["index"]], r["f_Hz"], out / f"mode{k + 1}_bare_frame.mp4",
                           title=f"bare frame + mounted masses, free-free mode {k + 1}: {r['f_Hz']:.1f} Hz",
                           subtitle=_wrap(r["description"], 120), frame_png=stills / f"mode{k + 1}_bare_frame.png")
            log(f"  film mode{k + 1}_bare_frame.mp4")
        (out / "results.json").write_text(json.dumps(_jsonable(res), indent=1))
    log(f"done in {time.time() - t0:.0f} s -> {out}")
    return res


def _wrap(s, n):
    words, lines, cur = s.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > n:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    return "\n".join(lines)


def _arrows(veh, c):
    """Applied contact / peg forces as arrows (1 m per 10 kN), drawn into the contact point."""
    out = []
    s = 1.0 / 10e3
    for axle in ("front", "rear"):
        if axle in c.loads:
            F = np.asarray(c.loads[axle], float)
            p = veh.model.nodes[veh.contact[axle]]
            out.append((p - F * s, F * s, axle))
    if "peg_N" in c.loads:
        p = veh.model.nodes[veh.nid["peg_tip_L"]]
        F = np.array([0, 0, -c.loads["peg_N"]])
        out.append((p - F * s, F * s, "peg"))
    return out


def summary_text(res) -> str:
    L = []
    m = res["model"]
    L.append(f"{res['frame']} rev {res['revision']}  |  frame tubes {m['frame_tube_mass_kg']:.1f} kg, kerb "
             f"{m['kerb_kg']:.1f} kg, GVW {m['gvw_kg']:.1f} kg (front {100 * m['gvw_front_fraction']:.0f} %), CoM "
             f"height {m['gvw_cg_mm'][2]:.0f} mm")
    d = m["derived"]
    L.append(f"trail {d['trail_mm']:.0f} mm; fork rate {d['k_fork_axis'] / 1e3:.1f} N/mm (axis), rear wheel rate "
             f"{d['k_rear_wheel'] / 1e3:.1f} N/mm, shock {d['k_shock'] / 1e3:.1f} N/mm (MR {d['shock_motion_ratio']:.2f})")
    L.append("")
    L.append("S11 static (stress <= fy/1.5):  case | frame: max VM, member, SF | running gear: SF, member | "
             "frame elastic defl.")
    for name, c in res["cases"].items():
        cf, cg = c["critical_frame"], c["critical_running_gear"]
        extra = ""
        if "torsional_stiffness_kNm_per_deg" in c["deflection"]:
            extra = f"  torsional stiffness {c['deflection']['torsional_stiffness_kNm_per_deg']:.2f} kNm/deg"
        gtxt = f"{cg['SF_yield']:5.2f} {cg['member']:15s}" if cg["SF_yield"] < 100 else f"{'n/a':>5s} {'(unloaded)':15s}"
        L.append(f"  {name:16s} {cf['vm_max_MPa']:6.1f} MPa {cf['member']:18s} SF {cf['SF_yield']:5.2f} | "
                 f"{gtxt} | {c['deflection']['frame_elastic_max_mm']:5.2f} mm{extra}")
    L.append("")
    L.append("Modes, bare frame + frame-mounted masses (free-free, elastic):")
    for r in res["modes"]["bare_frame_free_free"][:6]:
        L.append(f"  {r['f_Hz']:7.1f} Hz  {r['description']}")
    L.append("Modes, kerb vehicle on its tyres:")
    for r in res["modes"]["vehicle_kerb_on_tyres"][:8]:
        L.append(f"  {r['f_Hz']:7.1f} Hz  {r['description']}")
    ex = res["modes"]["excitation"]
    L.append(f"  excitation: wheel 1x <= {ex['rear_wheel_1x_Hz_at_70kmh']:.1f} Hz at 70 km/h; motor 1x "
             f"{ex['motor_1x_Hz_at_40_70kmh'][0]:.0f}-{ex['motor_1x_Hz_at_40_70kmh'][1]:.0f} Hz at 40-70 km/h")
    L.append("")
    f = res["fatigue"]
    L.append(f"Fatigue (IIW, Miner D_allow {f['mission']['D_allow']}): worst welds, life in km "
             f"(target {f['target_km']:,} km):")
    for h in f["hotspots"][:6]:
        sh = ", ".join(f"{k} {100 * v:.0f}%" for k, v in sorted(h["damage_share"].items(), key=lambda t: -t[1]) if v > 0.01)
        L.append(f"  {h['member']:18s} FAT {h['FAT']:.0f} at {h['at_mm']}: {h['life_km']:>10,.0f} km  "
                 f"(max range {h['max_range_MPa']:.0f} MPa; {sh})")
    L.append(f"  mission: {f['mission']['description']}; segments {f['mission']['segments']}; humps "
             f"{f['mission']['humps_per_km']}/km, potholes {f['mission']['potholes_per_km']}/km, "
             f"{f['mission']['brakings_per_km']} x {f['mission']['braking_g']} g stops/km")
    L.append("")
    v = res["validation"]
    cs = v["cantilever_static"]
    L.append(f"Validation: cantilever tip err EB {100 * cs['euler_bernoulli']['tip_err']:.2e} %, Timoshenko "
             f"{100 * cs['timoshenko']['tip_err']:.2e} %; root stress err {100 * cs['euler_bernoulli']['stress_err']:.2e} %; "
             f"portal sway err {100 * v['portal_frame']['sway_err']:.2f} %, base moment "
             f"{100 * v['portal_frame']['base_moment_err']:.2f} %; mass err {v['mass']['err']:.1e}")
    for k, mm in v["modes"].items():
        L.append(f"  {k}: " + ", ".join(f"{a:.2f} Hz ({100 * e:+.2f} %)" for a, e in zip(mm["fe_Hz"], mm["err"], strict=True)))
    c = res["calculix"]
    if c.get("ok"):
        L.append(f"CalculiX B32R portal: sway {100 * c['sway_err']:+.2f} %, mid-span {100 * c['mid_err']:+.2f} %, "
                 f"modes 1-3 " + ", ".join(f"{100 * e:+.2f} %" for e in c["freq_err"]) + " (rea vs ccx)")
    else:
        L.append(f"CalculiX: {c}")
    s = res["S11"]
    L.append("")
    L.append(f"S11 verdict: frame static {'PASS' if s['static_frame_pass'] else 'FAIL'}, running gear static "
             f"{'PASS' if s['static_running_gear_pass'] else 'FAIL'}, fatigue "
             f"{'PASS' if s['fatigue_pass'] else 'FAIL'} ({f['min_life_km']:,.0f} km), first frame mode "
             f"{s['first_frame_mode_Hz']:.1f} Hz")
    return "\n".join(L)


def _write_h5(path, veh2, veh1, cases, kerb, fk, phik, bare, fb, phib):
    import h5py

    with h5py.File(path, "w") as h:
        for tag, v in (("gvw", veh2), ("rider_only", veh1), ("kerb", kerb), ("bare_frame", bare)):
            g = h.create_group(f"models/{tag}")
            g["nodes"] = v.model.nodes
            g["elements"] = np.array([[e.i, e.j] for e in v.model.elements])
            g["element_member"] = np.array([e.member for e in v.model.elements], dtype="S")
            g["node_group"] = np.array(v.model.node_group, dtype="S")
        for c in cases:
            g = h.create_group(f"cases/{c.name}")
            g.attrs["description"] = c.description
            g.attrs["model"] = "rider_only" if c.name == "pillion_step_on" else "gvw"
            g["u"] = c.u.reshape(-1, 6)
            g["von_mises_Pa"] = c.stress["vm"]
            g["internal_forces"] = c.stress["internal"]
        for tag, f, phi in (("kerb", fk, phik), ("bare_frame", fb, phib)):
            g = h.create_group(f"modes/{tag}")
            g["f_Hz"] = f
            g["phi"] = phi


def _fatigue_plot(path, sample, fat):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    dFf, dFr = sample
    t = np.arange(len(dFf)) / 2000.0
    fig, ax = plt.subplots(2, 1, figsize=(10, 6), constrained_layout=True)
    n = min(len(t), 2000 * 20)
    ax[0].plot(t[:n], dFf[:n] / 1e3, lw=0.6, label="front")
    ax[0].plot(t[:n], dFr[:n] / 1e3, lw=0.6, label="rear")
    ax[0].set_xlabel("time [s] (first 20 s, ISO 8608 class B at 40 km/h)")
    ax[0].set_ylabel("dynamic tyre force [kN]")
    ax[0].legend()
    hs = fat["hotspots"][:10]
    ax[1].barh([h["member"] for h in hs][::-1], [h["life_km"] for h in hs][::-1], color="#3a6ea5")
    ax[1].axvline(fat["target_km"], color="#c0392b", ls="--", label="target 100,000 km")
    ax[1].set_xscale("log")
    ax[1].set_xlabel("weld life [km] (IIW, Miner D = 0.5)")
    ax[1].legend()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--frame", type=Path, default=None)
    a = ap.parse_args(argv)
    run(a.out, video=not a.no_video, frame_yaml=a.frame)


if __name__ == "__main__":
    main()
