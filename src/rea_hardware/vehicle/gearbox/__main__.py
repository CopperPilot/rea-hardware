"""Run the gearbox concept: CAD + exports, ratings, spectrum life, bearings, shafts, thermal, packaging, mass
properties, BOM, films.

    python -m rea_hardware.vehicle.gearbox [--out DIR] [--no-video]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import time
from pathlib import Path

import numpy as np

from . import cad
from . import design as D

DEFAULT_OUT = Path("/media/NG/rea-hardware/runs/mushak-phase1/gearbox")


def _clean(o):
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return _clean(o.tolist())
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if math.isnan(f) else (f if math.isfinite(f) else ("inf" if f > 0 else "-inf"))
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def mass_properties(bodies, oil_mm3: float, z_oil: float) -> dict:
    """Gearbox only (no motor), vehicle coords. CAD volumes x densities; bearings at catalogue mass; the rest
    estimates."""
    bdat = D.cfg()["bearings"]
    items = []
    props = {p["name"]: p for p in cad.body_props(bodies)}
    for b in bodies:
        if b.group == "motor":
            continue
        pr = props[b.name]
        kg, J, basis, src = pr["mass_kg"], pr["inertia_kgmm2"], "cad", "OCP solid x density (cad.MATERIALS)"
        rng = (0.97, 1.03)
        if b.group == "bearing":
            bn = b.name.split("_")[-1]
            kg_cat = bdat[bn]["kg"]
            J = J * kg_cat / pr["mass_kg"]
            kg, basis, src, rng = kg_cat, "catalogue", "SKF mass (gearbox.yaml bearings)", (1.0, 1.0)
        elif b.group == "gear" and b.name.startswith("pinion_teeth_"):
            src = "OCP solid: toothed band of the integral pinion shaft (KHG tooth data; shaft body is shaft_*)"
            rng = (0.95, 1.05)
        elif b.group == "gear":
            key = D._key(b.name.replace("gear_", ""))
            src = f"OCP solid with re-bore, keyway and web pockets; KHK catalogue blank {D.cfg()['gears'][key]['kg']} kg"
            rng = (0.95, 1.05)
        elif b.group == "seal":
            basis, rng = "estimate", (0.5, 1.5)
        items.append({"name": b.name, "kg": kg, "basis": basis, "source": src, "com_mm": pr["com_mm"], "J": J,
                      "range": rng})
    lay = D.layout()
    S = lay["shafts"]
    O = S["output"]  # noqa: E741
    oil_kg = oil_mm3 * 0.86e-6 * 2.0  # fill = 2 x the static dip volume (see oil block)
    items.append({"name": "oil_75W90", "kg": oil_kg, "basis": "estimate", "source": "2 x static volume to the dip "
                  "level (cad.oil_volume) x 0.86 kg/l", "com_mm": np.array([O[0], 80.0, z_oil - 5]),
                  "J": np.zeros((3, 3)), "range": (0.7, 1.5)})
    fast = 0.012 * 14 + 0.03 * 3 + 0.04 * 2 + 0.03  # M6 split bolts, 3 x M8, 2 plugs, keys + circlips
    items.append({"name": "fasteners_keys_plugs", "kg": fast, "basis": "estimate",
                  "source": "~14 x M6x25 (12 g), 3 x M8x30 (30 g), 2 x M12 plugs, 3 keys + circlips",
                  "com_mm": np.array([60.0, 110.0, 290.0]), "J": np.zeros((3, 3)), "range": (0.6, 1.5)})
    m = sum(i["kg"] for i in items)
    com = sum(i["kg"] * np.asarray(i["com_mm"]) for i in items) / m
    Jt = np.zeros((3, 3))
    for i in items:
        d = np.asarray(i["com_mm"]) - com
        Jt += np.asarray(i["J"]) + i["kg"] * (float(d @ d) * np.eye(3) - np.outer(d, d))
    lo = sum(i["kg"] * i["range"][0] for i in items)
    hi = sum(i["kg"] * i["range"][1] for i in items)
    return {"mass_kg": m, "mass_range_kg": [lo, hi], "com_mm": com, "inertia_kgm2": Jt * 1e-6,
            "frame": "vehicle coords, mm (x fwd from the rear contact patch, y left, z up), reference configuration",
            "excludes": "motor (envelope only: gearbox.yaml motor_envelope, ESTIMATE "
                        f"{D.cfg()['motor_envelope']['mass_kg']} kg, range 6.5-9)",
            "items": [{k: i[k] for k in ("name", "kg", "basis", "source")} for i in items],
            "motor_axis_mm": [S["input"][0], lay["y"]["motor_face"] + D.cfg()["motor_envelope"]["length"] / 2,
                              S["input"][1]],
            "motor_axis_detail": {"x": S["input"][0], "z": S["input"][1], "axis": [0, 1, 0],
                                  "motor_face_y": lay["y"]["motor_face"],
                                  "motor_envelope_y": [lay["y"]["motor_face"],
                                                       lay["y"]["motor_face"] + D.cfg()["motor_envelope"]["length"]]},
            "output_axis_mm": [O[0], 0.0, O[1]],
            "axes_note": "motor_axis_mm = motor envelope centre on the input axis; output_axis_mm = rear axle at the "
                         "tyre mid-plane; both axes parallel to +y"}


def bom(bodies, mp: dict) -> list[dict]:
    c = D.cfg()
    rows = []
    for s in c["stages"]:
        for pn in (s["pinion"], s["wheel"]):
            g = D.gear_data(pn)
            if pn == s["pinion"] and s.get("pinion_form") == "integral_shaft":
                sh = "input" if s["name"] == "stage1" else "intermediate"
                rows.append({"item": f"Integral pinion shaft ({sh}), tooth data = KHK {pn}", "qty": 1,
                             "source": "gear shop (custom): hob, induction harden 50-60 HRC, grind to JIS N6 / ISO 6",
                             "material": "42CrMo4+QT (SCM440), teeth IH", "process": "cnc_turn + hob + IH + grind",
                             "kg_each": None, "spec": f"m_t {g['mt']}, z {g['z']}, b {g['b']}, helix 21.5 {pn[-1]}; "
                             f"body {c['shafts'][sh]['d_pinion_body']} mm, journals {c['shafts'][sh]['d_bearing']} mm"})
                continue
            rows.append({"item": f"Helical gear {pn}", "qty": 1, "source": "KHK KHG catalogue (bought), re-bore + "
                         "keyway (+ web pockets on the 60T wheels) by the CNC shop", "material": "SCM440 IH 50-60 HRC",
                         "process": "bought + secondary machining", "kg_each": g["kg"], "spec": f"m_t {g['mt']}, z {g['z']},"
                         f" b {g['b']}, helix 21.5 {pn[-1]}"})
    for sh in ("input", "intermediate", "output"):
        for bn, _ in D.layout()["bearings"][sh]:
            b = c["bearings"][bn]
            rows.append({"item": f"Deep groove ball bearing {bn} (open, C3)", "qty": 1, "source": "SKF / NSK / FAG",
                         "material": "100Cr6", "process": "bought", "kg_each": b["kg"],
                         "spec": f"{b['d']}x{b['D']}x{b['B']}, C {b['C'] / 1000:.2f} kN ({sh})"})
    rows += [
        {"item": "Input shaft body (part of the integral pinion shaft)", "qty": 1, "source": "gear shop",
         "material": "42CrMo4+QT", "process": "cnc_turn + spline", "kg_each": None,
         "spec": "17 mm bearing seats, 22 mm body, motor spline (TBD)"},
        {"item": "Intermediate shaft body (part of the integral pinion shaft)", "qty": 1, "source": "gear shop",
         "material": "42CrMo4+QT", "process": "cnc_turn + 1 keyway", "kg_each": None,
         "spec": "25 mm bearing seats (6205), 35 mm body / stage-1 wheel seat (key 10x8)"},
        {"item": "Output shaft (axle)", "qty": 1, "source": "local turning + spline hobbing", "material":
         "42CrMo4+QT, IH spline", "process": "cnc_turn + spline", "kg_each": None,
         "spec": "30/25 mm seats; Jupiter hub spline 19T 17/15 mm ESTIMATE - MEASURE; M14x1.5 nut"},
        {"item": "Gear case (drum brake panel)", "qty": 1, "source": "JLCCNC", "material": "6061-T6, hard anodised",
         "process": "cnc_mill 3-axis, 2 setups", "kg_each": None, "spec": "6 mm walls, stepped floor"},
        {"item": "Gear cover", "qty": 1, "source": "JLCCNC", "material": "6061-T6", "process": "cnc_mill",
         "kg_each": None, "spec": "6 mm plate + bosses + motor spigot"},
        {"item": "Lip seal 17x30x6 FKM", "qty": 1, "source": "SKF / Simrit / NAK (DIN 3760 A)", "material": "FKM",
         "process": "bought", "kg_each": 0.005, "spec": "input"},
        {"item": "Lip seal 30x47x7 FKM", "qty": 1, "source": "DIN 3760 AS (dust lip)", "material": "FKM",
         "process": "bought", "kg_each": 0.016, "spec": "output"},
        {"item": "Gear oil SAE 75W-90 GL-4", "qty": 1, "source": "any", "material": "PAO", "process": "fill",
         "kg_each": None, "spec": "see results.json oil"},
        {"item": "Socket head cap screw M6x25 8.8 (split)", "qty": len(_bolts()), "source": "ISO 4762",
         "material": "8.8 zinc flake", "process": "bought", "kg_each": 0.012, "spec": "8 Nm, FIPG flange"},
        {"item": "Hex bolt M8x30 10.9 (swingarm)", "qty": 3, "source": "ISO 4017", "material": "10.9",
         "process": "bought", "kg_each": 0.03, "spec": "25 Nm, threadlock"},
        {"item": "Socket head cap screw M6x20 8.8 (motor flange)", "qty": 4, "source": "ISO 4762",
         "material": "8.8", "process": "bought", "kg_each": 0.010, "spec": "PCD 100 (motor flange TBD)"},
        {"item": "Parallel key DIN 6885 A (10x8 stage-1 wheel, 10x8 stage-2 wheel)", "qty": 2, "source": "DIN 6885", "material": "C45",
         "process": "bought", "kg_each": 0.004, "spec": ""},
        {"item": "Drain + fill plug M12x1.5 with Cu washer", "qty": 2, "source": "DIN 908", "material": "steel",
         "process": "bought", "kg_each": 0.02, "spec": ""},
        {"item": "Castle nut M14x1.5 + split pin", "qty": 1, "source": "TVS Jupiter OE (rear axle nut)", "material":
         "steel", "process": "bought", "kg_each": 0.02, "spec": "~110 N m (estimate)"},
    ]
    massmap = {i["name"]: i["kg"] for i in mp["items"]}
    for r in rows:
        if r["kg_each"] is None:
            for k, v in massmap.items():
                if (("shaft_" + r["item"].split()[0].lower()) == k or (r["item"].startswith("Gear case") and k == "case_6061")
                        or (r["item"].startswith("Gear cover") and k == "cover_6061")
                        or (r["item"].startswith("Output shaft") and k == "shaft_output")
                        or (r["item"].startswith("Gear oil") and k == "oil_75W90")
                        or (r["item"].startswith("Integral pinion shaft") and k == "pinion_teeth_"
                            + r["item"].split("KHK ")[-1])):
                    r["kg_each"] = round(v, 3)
    return rows


def _bolts():
    H_fl = cad._hull(cad.housing_circles(19.0))
    H_out = cad._hull(cad.housing_circles(10.0))
    return cad._bolt_points(H_fl, H_out)


def ratings_markdown(res: dict) -> str:
    t = res["ratings"]
    L = ["# mushak gearbox ratings (ISO 6336:2019 methods B/C, own implementation)\n",
         f"Rated input {t['T_rated_Nm']} N m (motor peak 16 N m), max input {D.cfg()['input']['n_max_rpm']:.0f} rpm, "
         f"oil nu40 {D.nu40():.0f} mm2/s.\n",
         "| stage | gear | part | z | m_t | b | S_H static 22.5 | S_F static 22.5 | S_H endur. 22.5 | S_F endur. 22.5 | "
         "S_H endur. 16 | S_F endur. 16 | sigma_H 22.5 | sigma_F 22.5 | KHK T_bend / T_surf |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in t["rows"]:
        L.append(f"| {r['stage']} | {r['gear']} | {r['part_no']} | {r['z']} | {r['mt']} | {r['b']} | "
                 f"{r['S_H_22p5_static']:.2f} | {r['S_F_22p5_static']:.2f} | {r['S_H_22p5_endurance']:.2f} | "
                 f"{r['S_F_22p5_endurance']:.2f} | {r['S_H_16_endurance']:.2f} | {r['S_F_16_endurance']:.2f} | "
                 f"{r['sigma_H_22p5']:.0f} | {r['sigma_F_22p5']:.0f} | {r['T_khk_bend_Nm']} / {r['T_khk_surf_Nm']} |")
    L.append(f"\nS12 (static peak at 22.5 N m): S_H min {t['S12']['S_H_min']:.2f} (mark 1.1), S_F min "
             f"{t['S12']['S_F_min']:.2f} (mark 1.4): {'PASS' if t['S12']['pass'] else 'FAIL'}. {t['S12']['basis']}.\n")
    L.append("| stage | u | a | eps_alpha | eps_beta | KV (1000 rpm) | KV (7900 rpm, half load) | KHbeta | KFbeta | "
             "KHalpha | ZH | Zeps | Zbeta | Ybeta | v at 7900 rpm |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in t["stages"]:
        L.append(f"| {s['stage']} | {s['u']:.3f} | {s['a_mm']:.0f} | {s['eps_alpha']:.3f} | {s['eps_beta']:.3f} | "
                 f"{s['KV_at_1000rpm']:.3f} | {s['KV_at_7900rpm_halfload']:.3f} | {s['KHb']:.3f} | {s['KFb']:.3f} | "
                 f"{s['KHa']:.3f} | {s['ZH']:.3f} | {s['Zeps']:.3f} | {s['Zbeta']:.3f} | {s['Ybeta']:.3f} | "
                 f"{s['v_7900_mps']:.1f} m/s |")
    L.append("\n## Spectrum life (ISO 6336-6 Miner, K_A 1.25, Y_M 0.85)\n")
    L.append("| case | stage | gear | flank life km | root life km |")
    L.append("|---|---|---|---|---|")
    for name, d in res["damage"].items():
        for r in d["table"]:
            fl = r["life_km_flank"]
            ro = r["life_km_root"]
            L.append(f"| {name} | {r['stage']} | {r['gear']} | {fl if isinstance(fl, str) else f'{fl:,.0f}'} | "
                     f"{ro if isinstance(ro, str) else f'{ro:,.0f}'} |")
    L.append("\n## Bearings (ISO 281 L10, 90 % reliability)\n")
    L.append("| position | bearing | C kN | P_mean N | L10 Mrev | needed Mrev | L10 km |")
    L.append("|---|---|---|---|---|---|---|")
    for k, b in res["bearings"]["nominal_16Nm"].items():
        L.append(f"| {k} | {b['bearing']} | {b['C'] / 1000:.2f} | {b['P_mean_N']:.0f} | {b['L10_Mrev']:.0f} | "
                 f"{b['revs_needed_Mrev']:.0f} | {b['L10_km']:,.0f} |")
    return "\n".join(L) + "\n"


def bom_markdown(rows, mp) -> str:
    L = ["# mushak gearbox BOM (concept)\n", "| item | qty | spec | material | process / source | kg each |",
         "|---|---|---|---|---|---|"]
    for r in rows:
        L.append(f"| {r['item']} | {r['qty']} | {r['spec']} | {r['material']} | {r['process']}: {r['source']} | "
                 f"{'' if r['kg_each'] is None else r['kg_each']} |")
    L.append(f"\nGearbox mass (no motor): {mp['mass_kg']:.2f} kg (range {mp['mass_range_kg'][0]:.2f}-"
             f"{mp['mass_range_kg'][1]:.2f}).")
    return "\n".join(L) + "\n"


def run(out: Path = DEFAULT_OUT, video: bool = True, log=print) -> dict:
    t0 = time.time()
    out.mkdir(parents=True, exist_ok=True)
    c = D.cfg()
    bodies, hinfo = cad.build()
    log(f"cad built {time.time() - t0:.0f} s")
    paths = cad.export(bodies, out)
    lay = D.layout()
    O = lay["shafts"]["output"]  # noqa: E741
    r_tip = D.gear_data(c["stages"][1]["wheel"])["da"] / 2
    m_out = D.gear_data(c["stages"][1]["wheel"])["mt"]
    z_oil = O[1] - r_tip + 2 * m_out
    case = next(b for b in bodies if b.name == "case_6061")
    oil_static = cad.oil_volume(case.shape, bodies, z_oil)
    mp = mass_properties(bodies, oil_static, z_oil)
    log(f"mass {mp['mass_kg']:.2f} kg")
    ratings = D.ratings_table()
    damage = {}
    for sev in ("nominal", "low", "high"):
        damage[f"{sev}_16Nm"] = D.damage(sev, 1.0)
    damage["nominal_22p5Nm_scaled"] = D.damage("nominal", c["input"]["T_rated"] / c["input"]["T_peak_motor"])
    life = {"nominal_16Nm_km": damage["nominal_16Nm"]["min_life_km"],
            "low_16Nm_km": damage["low_16Nm"]["min_life_km"], "high_16Nm_km": damage["high_16Nm"]["min_life_km"],
            "nominal_22p5_scaled_km": damage["nominal_22p5Nm_scaled"]["min_life_km"],
            "target_km": c["input"]["life_km"]}
    life["pass_16Nm_nominal"] = life["nominal_16Nm_km"] >= life["target_km"]
    log(f"life {life}")
    bearings = {"nominal_16Nm": D.bearing_lives("nominal", 1.0),
                "nominal_22p5_scaled": D.bearing_lives("nominal", c["input"]["T_rated"] / c["input"]["T_peak_motor"])}
    shafts = {"rated_22p5": D.shaft_checks(c["input"]["T_rated"]), "peak_16": D.shaft_checks(c["input"]["T_peak_motor"])}
    area = cad.outer_area_m2()
    props = {p["name"]: p for p in cad.body_props(bodies)}
    c_th = sum(i["kg"] * (900 if "6061" in i["name"] else 2000 if "oil" in i["name"] else 460) for i in mp["items"])
    thermal = D.thermal(area, c_th, t_amb=40.0)
    thermal45 = D.thermal(area, c_th, t_amb=45.0)
    log(f"thermal worst {thermal['worst_C']:.1f} C")
    effs = {f"{T:g}Nm_{n:g}rpm": D.losses(T, n, 80.0) for T in (4.0, 8.0, 16.0, 22.5) for n in (1000.0, 4000.0, 7900.0)}
    pack = D.packaging_options()
    sw = D.swingarm_effect(mp["mass_kg"], [mp["com_mm"][0], mp["com_mm"][2]], c["motor_envelope"]["mass_kg"])
    lo, hi = cad.occ.bbox(cad.occ.compound([b.shape for b in bodies if b.group == "case"]))
    lo2, hi2 = cad.occ.bbox(cad.occ.compound([b.shape for b in bodies if b.group == "cover"]))
    housing = {"material": c["housing"]["material"], "wall_mm": c["housing"]["wall"],
               "case_bbox_mm": (hi - lo).tolist(), "cover_bbox_mm": (hi2 - lo2).tolist(),
               "jlccnc_limit_mm": c["housing"]["jlccnc_limits_mm"],
               "fits_jlccnc": bool(sorted(hi - lo)[0] <= 120 and max(hi - lo) <= 950 and sorted(hi2 - lo2)[0] <= 120),
               "case_kg": props["case_6061"]["mass_kg"], "cover_kg": props["cover_6061"]["mass_kg"],
               "outer_area_m2": area, "split_bolts": len(hinfo["bolts"]), "bolt_spec": c["housing"]["bolts_split"],
               "swingarm_lugs_xz": hinfo["lugs"], "swingarm_bolts": c["housing"]["bolts_swingarm"],
               "motor_bolts": c["housing"]["bolts_motor"], "split": c["housing"]["split"]}
    oil = {**c["oil"], "static_volume_to_dip_ml": oil_static / 1000, "fill_ml": 2 * oil_static / 1000,
           "dip_level_z_mm": z_oil, "fill_note": "fill = 2 x the static dip volume (oil held up on walls / gears "
           "while running); level plug on the cover; confirm by a run-in test"}
    res = {
        "name": c["name"], "ratio": float(np.prod(D.ratios())), "stage_ratios": D.ratios(),
        "stages": c["stages"], "centre_distances_mm": lay["a"],
        "layout": {k: (v.tolist() if hasattr(v, "tolist") else v) for k, v in lay.items()},
        "ratings": ratings, "life": life, "damage": damage, "bearings": bearings, "shafts": shafts,
        "housing": housing, "seals": c["seals"], "oil": oil, "thermal_40C": thermal, "thermal_45C": thermal45,
        "efficiency_points": effs, "packaging_options": pack, "swingarm_effect": sw, "mass_properties": mp,
        "exports": {**paths, "assembly_vehicle_stl_note": "assembled gearbox (no motor), mm, vehicle axes, z up",
                    "motor_envelope_note": "motor envelope cylinder, mm, vehicle axes, z up (not in the gearbox mass)"},
        "mission": c["mission"],
        "assumptions": ASSUMPTIONS, "open_questions": OPEN_QUESTIONS,
        "sources": SOURCES,
    }
    (out / "results.json").write_text(json.dumps(_clean(res), indent=1))
    (out / "ratings.md").write_text(ratings_markdown(res))
    (out / "ratings.json").write_text(json.dumps(_clean({"ratings": ratings, "life": life, "damage": damage,
                                                         "bearings": bearings}), indent=1))
    rows = bom(bodies, mp)
    (out / "bom.json").write_text(json.dumps(_clean(rows), indent=1))
    with open(out / "bom.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out / "bom.md").write_text(bom_markdown(rows, mp))
    if video:
        from . import render

        v1 = render.exploded_video(out, res)
        v2 = render.contact_video(out, res, stage=1)
        res["videos"] = {"exploded": v1, "contact_stage2": v2}
        (out / "results.json").write_text(json.dumps(_clean(res), indent=1))
    log(f"done {time.time() - t0:.0f} s -> {out}")
    return res


ASSUMPTIONS = [
    "Mission (100,000 km): 60 % IDC urban, 25 % steady 60 km/h, 10 % full-throttle 0-60 km/h launches + 4 m/s^2 "
    "stops, 5 % full-throttle climbs from rest (1-up 16 deg, 2-up 12 deg, 200 m); 70 % solo / 30 % 2-up. Severity "
    "range: launches 5-20 %, hills 2-10 %. ASSUMPTION for the owner.",
    "Motor torque/speed histories from rea_hardware.vehicle.powertrain Sim (motor option A: 16 N m, 4.7 kW cap, "
    "8000 rpm limit, regen up to 8 N m); spectrum binned at 0.25 N m (upper edge) x 250 rpm.",
    "Gear material limits = KHK's published allowables for KHG (sigma_Hlim 1098, sigma_Flim 294 MPa); ISO 6336 "
    "S-N curves for induction-hardened steel (Z_NT 0.85 / Y_NT 0.85 at 1e10, 'no pitting permitted').",
    "KHG geometry: transverse module, alpha_t 20 deg, beta 21.5 deg (catalogue); x = 0; basic rack in the transverse "
    "plane 1.0/1.25 m_t, root radius 0.30 m_n (ESTIMATE 0.25-0.38); ISO 1328 grade 6 for JIS N6; flank Rz 3.2, root "
    "Rz 16 um (ESTIMATES).",
    "K_A 1.25 on the spectrum (electric motor, moderate road shocks); K_A 1.0 on the 22.5 N m peak check.",
    "K_Hbeta method C with K' = 0.8 (keyed gears, no stiffening) and f_ma = f_Hbeta (no lead correction): "
    "conservative; it is the term that limits stage-2 life.",
    "Bending with Y_M 0.85 (partial load reversal from regen, between 0.7 full reversal and 1.0); coast-flank "
    "damage from regen counted separately.",
    "Y_F / Y_S: ISO 6336-3 method B with the classic (2006) load point; versus the published 2019 KISSsoft example "
    "our Y_F is ~17 % higher (conservative for bending); all other factors match within 1 %.",
    "Mesh loss: ISO/TR 14179-2 style (Ohlendorf H_V, Schlenk mu, X_L = 1); churning and bearing drag from "
    "powertrain/drive.py GearboxParams (ASSUMED there); lip-seal drag 0.03 N m at the input (ESTIMATE 0.02-0.06).",
    "Housing dissipation: natural 7 W/m2K + flat-plate forced convection at 35 % of road speed + radiation "
    "(hard anodised, emissivity 0.8); conduction into the swingarm ignored (conservative).",
    "Wheel load on the output bearings: rear static load (62 % solo / 67 % 2-up) x 1.2 road factor, shared with a "
    "right-arm axle bearing at y = -110 (frame_p1.yaml rear_axle support), ESTIMATE.",
    "Motor envelope Ø162 x 120 mm, 7.5 kg (ESTIMATE; QS138 70H OD from its spec sheet, length and mass of the "
    "re-wound version without the V3 reduction unknown).",
    "Shaft steel 42CrMo4+QT Rp0.2 650 MPa (ESTIMATE, lower end of 650-750 for 16-40 mm).",
]

OPEN_QUESTIONS = [
    "Motor position: the compact two-stage box needs the motor axis at about (x 143, z 325) mm, 165 mm from the "
    "rear axle at 30 deg above horizontal, instead of frame_p1.yaml sa_motor (300, 245) / rough_scooter rotor_axis "
    "(0.30, 0.27). Keeping x = 300 needs a stage-2 idler (+~4.2 kg, one more mesh) AND then fails the 40 deg lean "
    "clearance (motor bottom 164 mm at y 250: limit ~35 deg). Approve the new hardpoints (frame/dynamics owners to "
    "update the swingarm, rough_scooter rotor_axis and the swingarm mass/CoM).",
    "TVS Jupiter 125 rear hub spline: 19 T / 17 / 15 mm is an ESTIMATE; buy a hub and measure (teeth, major/minor, "
    "flank form, length, nut thread) before the output shaft is cut. At 22.5 N m x 10 the 15 mm root sees ~330 MPa "
    "shear (SF 1.13 on yield) - fine at 16 N m (SF 1.59).",
    "Rated 22.5 N m (rev 2): both pinions are now custom integral pinion shafts with KHG tooth data (stage-2 "
    "upgrade per the owner's phase-1 review; stage 1 needed the same fix: 95,000 km at 22.5 N m with the bought "
    "pinion). Confirm a gear shop can hob, induction-harden and grind them to N6 with the KHK flank hardness - "
    "fine for the 16 N m motor.",
    "QS: motor flange PCD / spigot, shaft spline and length of the 58 V re-wound motor (motor_envelope is a guess).",
    "Body panels must clear the motor at full bump (motor top z ~405 mm static, ~470 mm at full bump, y 130-250).",
    "Gearbox mass is ~9 kg ex motor vs 4.5 kg in frame_p1.yaml (motor_gearbox 14 kg): catalogue gears with hubs and "
    "a 6 mm CNC case are heavy. Levers: custom integral pinion shafts, thinner 4 mm walls with ribs, pressure-die-"
    "cast case at volume.",
    "Use the S12 interpretation here (static life factors at the 22.5 N m peak + spectrum life >= 100,000 km)?",
]

SOURCES = [
    "KHK Helical Gears catalogue 2025: https://khkgears.us/media/3brezdia/catalog-2025-helical-gears.pdf",
    "SKF bearing data via https://www.coolenbearings.com/skf/ball-bearings/deep-groove/ (6203/6204/6205/6206/6304)",
    "JLCCNC capabilities: https://jlccnc.com/capabilities/cnc-machining-service",
    "ISO 6336 validation example (KISSsoft 2020 report, ISO 6336:2019): "
    "https://dspace5.zcu.cz/bitstream/11025/44392/5/Prilohy_DP_David_Vydrzel.pdf",
    "ISO/TR 6336-30:2017 example 1 inputs (public preview): https://cdn.standards.iteh.ai/samples/73531/"
    "f8880e0017ff4b1c9654088afb7f2bbb/ISO-TR-6336-30-2017.pdf",
]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m rea_hardware.vehicle.gearbox")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--no-video", action="store_true")
    a = ap.parse_args(argv)
    run(a.out, video=not a.no_video)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
