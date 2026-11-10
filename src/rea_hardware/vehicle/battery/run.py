"""Run the pack deliverable: layout + clearances, CAD + mass properties + exports, resistance budget, thermal runs,
reports and videos.

    python -m rea_hardware.vehicle.battery [--out DIR] [--no-video] [--quick]
"""

from __future__ import annotations

import dataclasses
import json
import math
import time
from pathlib import Path

import numpy as np

from . import cad as CAD
from . import components as K
from . import layout as LY
from . import profiles as PR
from . import resistance as RS
from . import thermal as TH

DEFAULT_OUT = Path("/media/NG/rea-hardware/runs/mushak-phase1/battery")
T_AMB = 40.0

LIMITS = {  # Molicel P45B datasheet 11.1 / 11.2 and DESIGN.md D5
    "discharge": {"surface_max_c": 80.0, "environment_max_c": 60.0, "D5_cell_max_c": 55.0},
    "charge": {"surface_max_c": 70.0, "environment_max_c": 60.0, "D5_cell_max_c": 55.0},
}

NON_CAD_ITEMS = [  # (name, kg, lo, hi, basis, source)
    ("fasteners: M5 lid bolts + rivet nuts (~34), M8 mount bolts / sleeves / rebound washers (4), holder screws",
     0.30, 0.20, 0.45, "estimate", "count from the layout x catalogue masses of M5 / M8 steel hardware"),
    ("sense harness (17 leads), 8 NTC thermistors, sealant, labels, liners (FS EV 5.4.1 lid liner)",
     0.15, 0.08, 0.25, "estimate", "class"),
]


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return _jsonable(o.tolist())
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


# ------------------------------------------------------------------------------------------------ mass
def mass_block(mp: dict) -> dict:
    groups = {}
    for b in mp["bodies"]:
        groups.setdefault(b["group"], []).append(b)
    src = {"cells": ("datasheet", "224 x 67.5 g (batterydesign.net measured; Molicel datasheet max 70.0 g)"),
           "holder": ("cad", "CAD volume x PC 1.20 g/cm3 / FR-4 1.85"),
           "busbar": ("cad", "CAD volume x Cu 8.90 / Ni 8.89 g/cm3"),
           "pad": ("cad", "CAD volume x silicone pad 2.8 g/cm3 (estimate)"),
           "enclosure": ("cad", "CAD volume x 5052 2.68 g/cm3"),
           "switchgear": ("datasheet", "LEV100 190 g each (TE datasheet); fuse, relay, resistor, shunt estimates"),
           "bms": ("estimate", K.BMS["name"]),
           "connector": ("estimate", "SurLok Plus receptacles, MSDs, LV connector, vent (class masses)"),
           "mount": ("cad", "rubber 1.2 g/cm3, 6061 spacers"),
           "cable": ("estimate", "25 mm2 silicone cable 0.29 kg/m x routed length")}
    items = []
    lo = hi = 0.0
    for g, rows in groups.items():
        kg = sum(r["kg"] for r in rows)
        basis, source = src.get(g, ("cad", ""))
        if g == "cells":
            klo, khi = 224 * 0.06675, 224 * K.CELL["mass_max_kg"]
        elif basis == "cad":
            klo, khi = 0.92 * kg, 1.08 * kg
        else:
            klo, khi = 0.75 * kg, 1.35 * kg
        lo += klo
        hi += khi
        items.append({"name": g, "kg": round(kg, 3), "range_kg": [round(klo, 3), round(khi, 3)], "basis": basis,
                      "source": source, "bodies": [r["name"] for r in rows][:40]})
    for nm, kg, klo, khi, basis, source in NON_CAD_ITEMS:
        items.append({"name": nm, "kg": kg, "range_kg": [klo, khi], "basis": basis, "source": source})
        lo += klo
        hi += khi
    m_total = mp["mass_kg"] + sum(x[1] for x in NON_CAD_ITEMS)
    # non-CAD items placed at the pack CoM (they are spread over the pack); inertia scaled by mass
    J = mp["inertia_kgm2"] * m_total / mp["mass_kg"]
    return {"mass_kg": round(m_total, 3), "mass_range_kg": [round(lo, 2), round(hi, 2)],
            "com_mm": [round(float(c), 1) for c in mp["com_mm"]],
            "inertia_kgm2": [[round(float(v), 4) for v in row] for row in J],
            "frame": "vehicle axes (x fwd from rear contact patch, y left, z up), mm; inertia about the CoM",
            "items": items,
            "note": "complete pack assembly incl. HV bay, mounts' rubber/spacers; IMD (52 g) sits in the controller "
                    "enclosure and is NOT included"}


# ------------------------------------------------------------------------------------------------ thermal runs
def thermal_runs(L: LY.Layout, quick: bool = False, log=print) -> dict:
    model = TH.Model(L)
    out = {}
    dt = 2.0 if quick else 1.0
    # 1. IDC continuous at 40 degC from full to the SoC floor
    p_idc = PR.idc(T_AMB)
    prof = PR.tile(p_idc, 3600 * (1.5 if quick else 9.0))
    r = model.run(prof["t"], prof["p_bat"], prof["v"], T_AMB, T_AMB, 1.0, dt=dt, record_dt=30.0, stop_soc=0.03)
    out["idc"] = (r, p_idc["desc"] + f", {T_AMB:.0f} degC ambient, from 100 % SoC until 3 %", "discharge")
    log(f"  idc: {r['stop']} after {r['t'][-1] / 3600:.2f} h, peak {r['T_cells'].max():.1f} C")
    # 2. repeated launches, 2-up and 1-up, 60 min from 95 %
    for tag, two in (("launch_2up", True), ("launch_1up", False)):
        pl = PR.launch(two, T_AMB)
        prof = PR.tile(pl, 3600 * (0.4 if quick else 1.0))
        r = model.run(prof["t"], prof["p_bat"], prof["v"], T_AMB, T_AMB, 0.95, dt=dt / 2, record_dt=10.0,
                      stop_soc=0.10)
        out[tag] = (r, f"repeated {pl['desc']} for 60 min, {T_AMB:.0f} degC", "discharge")
        log(f"  {tag}: {r['stop']} after {r['t'][-1] / 60:.1f} min, peak {r['T_cells'].max():.1f} C, "
            f"{int(r['t'][-1] / pl['period_s'])} launches")
    # 3. 40 degC climb
    pc = PR.climb(7.0, T_AMB, 0.95, 12.0)
    r = model.run(pc["t"], pc["p_bat"], pc["v"], T_AMB, T_AMB, 0.95, dt=dt / 2, record_dt=5.0)
    out["climb"] = (r, pc["desc"] + f", {T_AMB:.0f} degC", "discharge")
    log(f"  climb: peak {r['T_cells'].max():.1f} C")
    # 4. 450 W onboard + 450 W offboard charging at 40 degC, starting hot from the end of the IDC run
    r_idc = out["idc"][0]
    charger = {"p_w": 900.0, "i_a": 16.0, "v_cv": 16 * 4.2, "i_term": 1.6}
    tch = np.array([0.0, 6 * 3600.0])
    model_ch = TH.Model(L, dataclasses.replace(model.tp, balance_w=2.0))
    r = model_ch.run(tch, None, np.zeros(2), T_AMB, r_idc["T_final"], r_idc["soc_final"], dt=dt * 2, record_dt=30.0,
                     mode="charge", charger=charger)
    out["charge"] = (r, f"450 W onboard + 450 W offboard (16 A, 900 W CC then CV 67.2 V), parked, {T_AMB:.0f} degC, "
                        f"starting at the end of the IDC run", "charge")
    log(f"  charge: {r['stop']} after {r['t'][-1] / 3600:.2f} h, peak {r['T_cells'].max():.1f} C")
    # sensitivity: worst-corner conductances and no under-floor airflow on the two hardest discharge cases
    worst = dataclasses.replace(model.tp, g_cell_floor=0.15, g_cell_wall_end=0.08, g_cell_cell=0.015,
                                floor_speed_ratio=0.0, side_speed_ratio=0.0)
    mw = TH.Model(L, worst)
    sens = {}
    for tag in ("launch_2up", "climb"):
        if tag == "climb":
            r = mw.run(pc["t"], pc["p_bat"], pc["v"], T_AMB, T_AMB, 0.95, dt=dt / 2, record_dt=5.0)
        else:
            pl = PR.launch(True, T_AMB)
            prof = PR.tile(pl, 3600 * (0.4 if quick else 1.0))
            r = mw.run(prof["t"], prof["p_bat"], prof["v"], T_AMB, T_AMB, 0.95, dt=dt / 2, record_dt=10.0,
                       stop_soc=0.10)
        sens[tag] = TH.summarise(r, mw, LIMITS["discharge"])
    # AIR coils with a PWM economiser (hold at ~25 % of the 2 x 5.5 W pick-up power, ESTIMATE): IDC case
    me = TH.Model(L, dataclasses.replace(model.tp, air_coil_w=0.25 * 2 * K.AIR["coil_w"]))
    prof = PR.tile(p_idc, 3600 * (1.5 if quick else 9.0))
    r = me.run(prof["t"], prof["p_bat"], prof["v"], T_AMB, T_AMB, 1.0, dt=dt, record_dt=30.0, stop_soc=0.03)
    sens["idc_air_economiser"] = TH.summarise(r, me, LIMITS["discharge"])
    out["_sensitivity"] = sens
    out["_model"] = model
    out["_profiles"] = {"idc": p_idc, "climb": pc}
    return out


def summarise_runs(runs: dict) -> dict:
    model = runs["_model"]
    res = {}
    for tag in ("idc", "launch_2up", "launch_1up", "climb", "charge"):
        r, desc, kind = runs[tag]
        s = TH.summarise(r, model, LIMITS[kind])
        s["desc"] = desc
        s["derated_s"] = r["derated_s"]
        s["limits"] = {
            "surface (datasheet 11.2)": {"limit_c": LIMITS[kind]["surface_max_c"],
                                         "margin_k": round(LIMITS[kind]["surface_max_c"] - s["cell_peak_c"], 1)},
            "D5 cell mark (core estimate)": {"limit_c": 55.0, "margin_k": round(55.0 - s["cell_core_peak_est_c"], 1)},
            "environment (datasheet 11.1)": {"limit_c": 60.0, "ambient_c": T_AMB, "ok": T_AMB <= 60.0},
        }
        s["energy_balance"] = r["energy_balance"]
        res[tag] = s
    res["sensitivity_worst_corner"] = runs["_sensitivity"]
    return res


# ------------------------------------------------------------------------------------------------ reports
def layout_markdown(L, clr, topo, sheet, mass, fs) -> str:
    z, y, x = L.info["z"], L.info["y"], L.info["x"]
    p = L.p
    out = ["# Pack layout and clearances (phase-1 frame floor bay)", "",
           f"- **Cells:** {topo['n_cells']} x Molicel P45B, {topo['config']}, lying across the vehicle (axis y) in "
           f"three slabs A (left) / B / C (right) of {p['cell_len']:.2f} mm, hex pitch {p['pitch']} mm, 5 rows of "
           f"16/15 (+ a 6th row of 8 cells in slab A under the lid hump). Spare positions: "
           f"{ {k: len(v) for k, v in L.spares.items()} } (B / C top-row ends = cable channel; A / C top-row front "
           f"positions removed under the front upper-cross gussets).",
           "- **Segments (FS-Rules 2026 EV 5.3.2: <= 120 V, <= 6 MJ, <= 12 kg):** " + "; ".join(
               f"{s}: G{v['groups'][0]}-G{v['groups'][-1]} {v['cells']} cells, {v['v_max']:.1f} V max, "
               f"{v['energy_MJ_FS']} MJ, {v['cell_mass_kg']} kg {'OK' if v['fs_ok'] else 'FAIL'}"
               for s, v in topo["segments"].items()) + f". Whole pack {topo['pack_energy_MJ_FS']} MJ.",
           "- **Series path:** A runs front->rear (G1- = PACK- at the front), B rear->front, C front->rear "
           "(G16+ = PACK+ at the rear). Groups are 14-cell bands across the slab height; adjacent groups alternate "
           "polarity so one copper plate on a face joins G(n)+ to G(n+1)-. Segment ends go to two 2-pole "
           "maintenance plugs in the HV bay (MSD1 = PACK- and G6+/G7-; MSD2 = G11+/G12- and G16+); front-end "
           "terminals reach the HV bay through 25 mm2 cables in the top-row channel and the hump.",
           f"- **Envelope (vehicle coordinates, mm):** tub x {x['x0']:.1f}..{x['x1']:.1f}, |y| <= {y['half']:.2f}, "
           f"z {p['floor_z']:.1f}..{z['z_top_main']:.2f}; lid flange |y| <= {y['half'] + p['flange_w']:.1f}, lid top "
           f"z {z['z_lid1']:.2f}; hump x {p['hump_x'][0]}..{p['hump_x'][1]} to z {z['z_hump_top']:.2f}; notch x "
           f"{p['notch_x'][0]}..{p['notch_x'][1]} |y| > {p['notch_y']} z > {p['notch_z']}; HV bay x {p['hv_x0']}.."
           f"{x['x0']:.1f} |y| <= {p['hv_y']} z {p['hv_floor_z']}..{z['z_lid1']:.2f}, tower to x {p['hv_tower_x1']} "
           f"z {p['hv_tower_top']}. Overall {x['x1'] - p['hv_x0']:.0f} x {2 * (y['half'] + p['flange_w']):.0f} x "
           f"{p['hv_tower_top'] - p['floor_z']:.0f} mm.",
           f"- **Mass:** {mass['mass_kg']:.2f} kg (range {mass['mass_range_kg'][0]}-{mass['mass_range_kg'][1]}), CoM "
           f"{mass['com_mm']} mm (frame_p1.yaml placeholder: 25 kg at [690, 0, 292]).", "",
           "## Clearances to the frame (every tube and gusset plate of frame_p1.yaml rev 4, sampled at 1 mm)", "",
           f"Required: {clr['static_mm']:.1f} mm static + {clr['mount_travel_mm']:.2f} mm rubber-mount travel "
           f"(1 g sag + S11 3 g vertical bump, 4 x {p['mount_k'] / 1e3:.0f} kN/m) = **{clr['required_mm']:.2f} mm**. "
           f"Minimum found: **{clr['min_clearance_mm']:.2f} mm** -> {'PASS' if clr['all_ok'] else 'FAIL'}.", "",
           "| item | clearance mm | nearest frame part | point (mm) |", "|---|---|---|---|"]
    for r in sorted(clr["rows"], key=lambda r: r["clearance_mm"]):
        out.append(f"| {r['item']} | {r['clearance_mm']:.2f} | {r['nearest']} | {r['at']} |")
    out += ["", f"**Crush margin:** pack lowest point z = {clr['pack_lowest_z_mm']:.1f} mm, bottom of the floor tubes "
                f"(lower chords / pack crosses, z 190 - 12.7) = {clr['floor_tube_bottom_z_mm']:.1f} mm: the pack sits "
                f"**{clr['crush_margin_mm']:.1f} mm** above them (required >= {clr['crush_required_mm']:.0f}) and "
                f"entirely inside the floor truss, so a ground strike lands on the tubes first. Ground clearance "
                f"(S1, 160 mm) is set by the tubes, not the pack.",
            "", "## Rubber mounts", "",
            f"Four bonded pads dia {p['mount_rubber_d']} x {p['mount_rubber_h']} mm on the frame's M8 pack-cross "
            f"bosses ([820, +-100, 190], [560, +-100, 203.1]); front pair on {p['floor_z'] - p['mount_rubber_h'] - 202.7:.1f}"
            f" mm 6061 spacers. Gent estimate {LY.mount_stiffness_estimate() / 1e3:.0f} kN/m each (target 300 kN/m, "
            f"frame_p1.yaml bush_k); buy to the supplier's curve. Static sag "
            f"{9.81 * mass['mass_kg'] / 4 / p['mount_k'] * 1e3:.2f} mm; rebound washers retain the pack at the FS 60 deg "
            f"tilt (S4) and under rebound.",
            "", "## Sheet-metal parts (JLCCNC sheet metal: max 800 mm, 0.5-6 mm; 5052 at 2.5 / 3.0 / 4.0 mm; "
                "https://jlccnc.com/sheet-metal-fabrication)", "",
            "| part | t mm | flat pattern mm | max mm | process | ok |", "|---|---|---|---|---|---|"]
    for q in sheet:
        out.append(f"| {q['part']} | {q['t']} | {q['flat'][0]} x {q['flat'][1]} | {q['max_mm']} | {q['process']} | "
                   f"{'yes' if q['ok'] else 'NO'} |")
    out += ["", "## Busbars and fusing", "",
            f"- Per-cell fuse tabs: Ni201 0.2 mm, pad 8 x 13 mm on the cell cap (2 resistance welds), neck "
            f"{RS.TAB['neck_w']} x {RS.TAB['neck_l']} mm to the group plate (see resistance_budget.md for the fusing "
            f"estimate; pulse-test before release).",
            f"- Group plates: 0.5 mm nickel-plated C11000 copper, one hexagonal land per cell with a 10 mm weld "
            f"window, bridges only between cells of the same plate (1.5 mm gaps to the next net). Series links carry "
            f"the pack current across the band boundary: section ~{min(q['section_mm2'] for q in RS.plate_links(L))}"
            f" mm2 -> {100 / min(q['section_mm2'] for q in RS.plate_links(L)):.1f} A/mm2 at 100 A.",
            "- Inter-segment / terminal leads: 25 mm2 class-5 silicone (2.0 A/mm2 continuous at the 100 A bus limit "
            "here, 8.5 A/mm2 for 3 min at the LEV100 200 A rating).",
            "", "## FS-EV-style HV safety (FS-Rules 2026 EV 5-6)", ""]
    out += [f"- {k}: {v}" for k, v in fs.items()]
    return "\n".join(out) + "\n"


def fs_items(L) -> dict:
    pc = LY.precharge()
    dc = LY.discharge()
    return {
        "AIRs (EV 5.6)": f"2 x {K.AIR['name']}, NO, one per pole, in the HV bay; 100 A cont / 200 A 3 min; coil "
                         f"{K.AIR['coil_w']} W each at 12 V -> add an economiser (PWM hold) on the BMS driver",
        "pre-charge (EV 5.7)": f"{K.PRECHARGE_RELAY['name']} + {K.PRECHARGE_RESISTOR['ohm']:.0f} Ohm; with the "
                               f"ASSUMED 2 mF controller DC link: tau {pc['tau_s'] * 1e3:.0f} ms, 95 % in "
                               f"{pc['t95_s']:.2f} s (1-4 mF: {pc['range']}), {pc['energy_resistor_J']:.1f} J and "
                               f"{pc['peak_power_W']:.0f} W peak in the resistor",
        "discharge (EV 6.1.5)": f"{K.DISCHARGE_RESISTOR['name']} in the controller enclosure: < 60 V in "
                                f"{dc['t_below_60V_s']:.2f} s (4 mF: {dc['t_below_60V_4mF_s']:.2f} s), limit 5 s",
        "main fuse (EV 5.4.2)": f"{K.FUSE['name']}, inside the TSAC on PACK+; 50 kA DC interrupting vs the "
                                f"~2.5-4.5 kA prospective fault",
        "segments + maintenance plugs (EV 5.3.2, 5.4.4-5.4.6, 5.5.7)": "3 segments (6S/5S/5S) separated by FR-4 "
                                f"walls up to the lid; {K.MSD['name']} in the tower lid (tool-free, keyed, visible)",
        "AIR / fuse barrier (EV 5.5.13)": "1.5 mm FR-4 on the tub rear wall between the cells and the HV bay",
        "IMD (EV 6.3)": f"{K.IMD['name']}; {K.IMD['location']}; response set >= 500 Ohm/V x 67.2 V = 33.6 kOhm",
        "TSAL / voltage indicator (EV 5.4.8-5.4.10)": "hard-wired red LED on the tower lid, supplied from the vehicle "
                                                       "side of the AIRs; TSAL logic in the VCU",
        "HV connector (IP67)": K.HV_CONNECTOR["name"] + "; " + K.HV_CONNECTOR["open"],
        "TSAC material (EV 5.5.5)": "aluminium: bottom 4.0 mm (>= 3.2), walls / lid 2.5 mm (>= 2.3)",
        "pressure relief (EV 5.5.19)": K.VENT["open"],
    }


def ip67_markdown(L) -> str:
    p = L.p
    return f"""# IP67 enclosure notes (pack TSAC)

**Construction (JLCCNC sheet metal, 5052-H32, clear anodised).**
- **Tub:** 4.0 mm floor plate and 2.5 mm walls, bent with a 6 mm outward lid flange at the top.
  - Corner and floor seams are TIG-welded (preferred, watertight by construction).
  - Alternative: riveted with an MS-polymer seam sealant inside and out.
  - JLCCNC lists bending, not welding, on its sheet-metal page. Welding is an open question: a local TIG shop is the
    fallback.
- **Lid:** 2.5 mm, with a welded 2.5 mm hump hat over x {p['hump_x'][0]}-{p['hump_x'][1]} mm.
- **HV bay box:** 2.5 mm, bolted to the tub rear wall through an O-ring-sealed flange around the pass-through cut-out.
  The tower lid carries the maintenance plugs, the voltage indicator and the vent.
- **Size:** every flat pattern is within JLCCNC's 800 mm limit (layout_report.md).

**Seal.**
- **Gasket:** closed-cell silicone sponge (2.5 mm free, ~40 % compression to 1.5 mm, 6 mm wide) on the outward
  flange.
- **Clamping:** M5 A2 bolts into closed-end (blind) rivet nuts at <= 60 mm pitch (~34 bolts), with steel compression
  limiters so the flange is not over-crushed.
- **Gasket corners:** moulded or vulcanised; no butt joints at corners.
- **Notch:** the flange turns inward (the notched top-row cells are absent there).
- **Mounts:** M8 studs into the floor are welded-in or PEM blind studs. No through-holes in the floor.

**Penetrations.**
- **HV:** 2 x {K.HV_CONNECTOR['name']}, IP67 mated. A cap is needed for the unmated, stored pack (FS EV 5.3.6 dummy
  connector).
- **LV:** one DT-class 12-pin sealed connector (12 V, CAN, SDC, TSAL indicator, HVIL, AIR coils).
- **Maintenance plugs:** IP67 class is required of the chosen MSD (open).
- **No cable glands:** none are used, because all wiring is on connectors.

**Breathing and pressure.**
- **Vent:** {K.VENT['name']} ({K.VENT['source']}) on the tower lid, which is the highest point and protected under the
  seat. It equalises pressure from the 40 degC daily swing and altitude, so the gasket is not loaded.
- **Pressure relief:** FS EV 5.5.19 also needs a pressure relief for a sealed TSAC (cell venting). Fit a degassing
  vent or a burst disc in the lid (open).

**Insulation (FS EV 5.4.1, conductive TSAC).**
- **Lid and walls:** 0.25 mm FR liner under the lid; insulating thermal pads (1 mm, >= 4 kV class) between the outer
  busbars and the side walls.
- **Floor:** a 1 mm gap pad between the cells (cans are at cell potential under the wrap) and the floor.
- **Segment walls:** FR-4 segment walls and an FR-4 HV barrier.
- **Creepage / clearance:** >= 4 mm between nets on the plates (1.5 mm plate gaps are inside FR-4 or under
  insulating film; check against IEC 60664-1 at 67 V once the plates are drawn).

**Verification.**
- IP67 per IEC 60529: 1 m, 30 min immersion of the closed pack.
- Production: a pressure-decay leak test of every pack through the vent port.
- Thermal: a thermal-shock soak before the immersion test, so the gasket is tested hot / cold.
- Insulation: pack-to-chassis insulation >= 500 Ohm/V (S9) measured at 500 V DC after the immersion.

**Water path from the road.**
- **Floor:** the pack floor sits {LY.clearance_report(L)['crush_margin_mm']:.0f} mm above the floor tubes. Road spray
  hits the floor and walls, which have no penetrations.
- **Connectors:** all connectors face rearward / up inside the body under the seat (S13 spray).
"""


def resistance_json(b) -> dict:
    return b


# ------------------------------------------------------------------------------------------------ main
def run(out: Path = DEFAULT_OUT, video: bool = True, quick: bool = False, log=print) -> dict:
    t0 = time.time()
    out.mkdir(parents=True, exist_ok=True)
    stills = out / "stills"
    stills.mkdir(exist_ok=True)
    L = LY.build()
    topo = LY.topology(L)
    sheet = LY.sheet_parts(L)
    log(f"layout: {topo['n_cells']} cells, {topo['config']}")
    bodies = CAD.build_bodies(L, detail=not quick)
    mp = CAD.mass_properties(bodies)
    mass = mass_block(mp)
    clr = LY.clearance_report(L, mass["mass_kg"])
    log(f"mass {mass['mass_kg']:.2f} kg, CoM {mass['com_mm']}; min clearance {clr['min_clearance_mm']} mm "
        f"(need {clr['required_mm']})")
    exports = CAD.export(bodies, out)
    log("thermal runs ...")
    runs = thermal_runs(L, quick, log)
    i_idc_rms = float(np.sqrt(np.mean(runs["_profiles"]["idc"]["i"] ** 2)))
    rb = RS.budget(L, i_peak=100.0, i_idc_rms=i_idc_rms)
    (out / "resistance_budget.md").write_text(RS.markdown(rb))
    (out / "resistance_budget.json").write_text(json.dumps(_jsonable(rb), indent=1))
    th = summarise_runs(runs)
    fs = fs_items(L)
    (out / "layout_report.md").write_text(layout_markdown(L, clr, topo, sheet, mass, fs))
    (out / "ip67_enclosure.md").write_text(ip67_markdown(L))
    res = {
        "deliverable": "mushak-e-scooter 16S14P Molicel P45B pack: layout, clearances, busbars, HV safety, thermal",
        "layout": {"topology": topo, "envelope": {k: v for k, v in L.info.items()}, "params": L.p,
                   "spares": L.spares, "plates": [{k: (v.tolist() if isinstance(v, np.ndarray) else v)
                                                    for k, v in q.items()} for q in L.plates],
                   "cables": [{"name": c["name"], "net": c["net"], "length_mm": round(c["length_mm"], 1),
                               "area_mm2": c["area_mm2"]} for c in L.cables],
                   "boxes": [{"name": b.name, "group": b.group, "lo": b.lo, "hi": b.hi, "material": b.material,
                              "note": b.note} for b in L.boxes]},
        "clearances": clr, "sheet_parts": sheet, "fs_ev": fs,
        "components": K.all_parts(),
        "mass_properties": mass,
        "resistance": {k: rb[k] for k in ("interconnect_mohm", "interconnect_range_mohm", "assumed_in_powertrain_mohm",
                                          "cells_dcir_mohm", "pack_total_dc_mohm", "loss_at_peak_w",
                                          "loss_at_idc_rms_w", "prospective_fault_current_a")},
        "thermal": th,
        "thermal_params": dataclasses.asdict(runs["_model"].tp),
        "exports": {**exports, "results": str(out / "results.json"), "layout_report": str(out / "layout_report.md"),
                    "ip67_notes": str(out / "ip67_enclosure.md"),
                    "resistance_budget": [str(out / "resistance_budget.md"), str(out / "resistance_budget.json")]},
    }
    # thermal time series (for the video and later plotting)
    import h5py

    with h5py.File(out / "thermal_runs.h5", "w") as f:
        for tag in ("idc", "launch_2up", "launch_1up", "climb", "charge"):
            r = runs[tag][0]
            g = f.create_group(tag)
            g.attrs["desc"] = runs[tag][1]
            for k in ("t", "T_cells", "T_panels", "soc", "i", "q_cells", "v"):
                g.create_dataset(k, data=r[k], compression="gzip")
        f.attrs["panels"] = json.dumps(runs["_model"].panels)
    res["exports"]["thermal_h5"] = str(out / "thermal_runs.h5")
    res["exports"]["videos"] = [str(out / "pack_exploded.mp4"), str(out / "pack_thermal_map.mp4")]
    res["runtime_s"] = round(time.time() - t0, 1)
    (out / "results.json").write_text(json.dumps(_jsonable(res), indent=1, default=str))
    if video:
        res["exports"]["stills"] = videos(out, L, bodies, log)
        (out / "results.json").write_text(json.dumps(_jsonable(res), indent=1, default=str))
    log(f"done in {round(time.time() - t0, 1)} s -> {out}")
    return res


def videos(out: Path = DEFAULT_OUT, L: LY.Layout | None = None, bodies: list | None = None, log=print) -> list:
    """Exploded-view and thermal-map videos from results.json + thermal_runs.h5 (re-renderable on their own)."""
    import h5py

    from . import render as RD

    L = L or LY.build()
    bodies = bodies or CAD.build_bodies(L)
    res = json.loads((out / "results.json").read_text())
    mass, clr, th = res["mass_properties"], res["clearances"], res["thermal"]
    stills = out / "stills"
    stills.mkdir(exist_ok=True)
    log("videos ...")
    summ = (f"{mass['mass_kg']:.1f} kg, CoM {mass['com_mm']} mm | 3 slabs = FS segments 6S/5S/5S (5.7 / 4.8 / "
            f"4.8 MJ) | min frame clearance {clr['min_clearance_mm']:.1f} mm (need {clr['required_mm']:.1f}) | "
            f"crush margin {clr['crush_margin_mm']:.0f} mm | HV bay: 2 AIRs, FWX-150A, precharge, BMS, 2 MSDs")
    st1 = RD.exploded_video(L, bodies, out / "pack_exploded.mp4", stills, summ)
    rr = []
    with h5py.File(out / "thermal_runs.h5", "r") as f:
        for tag, title in (("idc", "IDC continuous, 1-up, 40 degC, 100 -> 3 % SoC"),
                           ("launch_2up", "repeated 0-60 km/h launches (WOT, 3 m/s2 stops), 2-up, 40 degC, 60 min"),
                           ("climb", "7 deg climb at GVW 280 kg, 40 degC, 12 min"),
                           ("charge", "450 W + 450 W charging right after the IDC run, 40 degC")):
            g = f[tag]
            s = th[tag]
            rr.append({"title": title, "t": g["t"][:], "T_cells": g["T_cells"][:], "soc": g["soc"][:],
                       "i": g["i"][:], "t_amb": T_AMB,
                       "limit_note": f"run peak {s['cell_peak_c']:.1f} degC\n(core est. {s['cell_core_peak_est_c']:.1f})"
                                     f"\nlimits: D5 55 degC,\ndatasheet surface "
                                     f"{'70 (charge)' if tag == 'charge' else '80 (discharge)'}"})
    tmax = max(float(r["T_cells"].max()) for r in rr)
    st2 = RD.thermal_video(L, rr, out / "pack_thermal_map.mp4", stills, clim=(T_AMB, math.ceil(tmax + 0.5)))
    return st1 + st2
