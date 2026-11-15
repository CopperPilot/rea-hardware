"""Cell-to-terminal resistance budget of the pack (HV connector TS- to TS+), at 20 degC.

Material data:
  copper (busbar plates, cables): resistivity 1.7241e-8 Ohm m (IACS annealed copper, IEC 60028); flexible class-5
    cable 25 mm2: 0.795 Ohm/km max at 20 degC (IEC 60228 table 3, plain copper).
  nickel fuse tabs, Ni201: 8.5 uOhm cm (Alloy Wire Nickel 201 datasheet
    https://www.alloywire.us.com/wp-content/uploads/2021/06/AW_Datasheet_NICKEL-201_Rev-2.pdf; HPMetals HPM 201).
Bought parts: components.py (fuse watts loss, connector contact resistance; AIR and MSD contact resistances are class
estimates). Resistance-weld contact resistance is not published for this joint: ESTIMATE 0.05-0.3 mOhm per weld.
"""

from __future__ import annotations

import numpy as np

from . import components as K
from . import layout as LY

RHO_CU = 1.7241e-8
RHO_NI201 = 8.5e-8
CABLE_25_OHM_PER_M = 0.795e-3
TEMP_CO_CU = 0.00393

# per-cell fuse tab (one at each cell end): neck + body, 0.2 mm Ni201
TAB = {"t": 0.2, "neck_w": 2.0, "neck_l": 3.0, "body_w": 6.0, "body_l": 4.0}
WELD_OHM = (0.05e-3, 0.15e-3, 0.3e-3)  # (lo, nominal, hi) per cell-end joint set (cell weld + tab-to-plate weld)
LUG_OHM = (0.01e-3, 0.03e-3, 0.05e-3)  # crimp lug + bolted joint, ESTIMATE


def tab_resistance(tab=TAB) -> dict:
    neck = RHO_NI201 * tab["neck_l"] * 1e-3 / (tab["neck_w"] * tab["t"] * 1e-6)
    body = RHO_NI201 * tab["body_l"] * 1e-3 / (tab["body_w"] * tab["t"] * 1e-6)
    return {"neck": neck, "body": body, "per_end": neck + body + WELD_OHM[1],
            "per_end_lo": neck + body + WELD_OHM[0], "per_end_hi": neck + body + WELD_OHM[2]}


def fuse_tab_fusing(tab=TAB, i_fault=(300.0, 1000.0, 2500.0)) -> dict:
    """Adiabatic fusing estimate of the Ni201 neck (order of magnitude; MUST be pulse-tested).
    Melting integral K = (rho_d c dT + rho_d L_f) / rho_e_avg with nickel density 8900 kg/m3, mean specific heat
    530 J/kg K over 20-1455 degC, latent heat 298 kJ/kg, and an average resistivity over the heating ESTIMATED as
    2.5-4.5e-7 Ohm m (cold 0.85e-7 rising roughly 5x by the melt); K range follows."""
    A = tab["neck_w"] * tab["t"] * 1e-6
    heat = 8900 * 530 * (1455 - 20) + 8900 * 298e3
    out = {}
    for tag, rho in (("hi_rho", 4.5e-7), ("lo_rho", 2.5e-7)):
        i2t = heat / rho * A * A
        out[tag] = {"i2t_A2s": i2t, **{f"t_at_{int(i)}A_ms": 1e3 * i2t / i ** 2 for i in i_fault}}
    r_neck = RHO_NI201 * tab["neck_l"] * 1e-3 / A
    g_neck = 2 * 70.0 * A / (tab["neck_l"] * 1e-3 / 2)
    out["dT_neck_7A_K"] = (100.0 / 14) ** 2 * r_neck / g_neck
    out["dT_neck_45A_K"] = 45.0 ** 2 * r_neck / g_neck
    # selectivity: a pack-level fault cleared by the main fuse loads each cell tab with (I/14)^2 t
    out["main_fuse_clear_share_A2s"] = K.FUSE["i2t_clear_a2s"] / LY.N_PARALLEL ** 2
    out["selective"] = out["main_fuse_clear_share_A2s"] < out["hi_rho"]["i2t_A2s"]
    return out


def plate_links(L: LY.Layout) -> list:
    """Series links through the copper group plates: length = distance between the two groups' band centroids,
    section = band height x plate thickness (upper bound: real current spreads over the whole band)."""
    out = []
    t = L.p["plate_t"] * 1e-3
    upright = L.info.get("orientation") == "upright"
    for pl in L.plates:
        if len(pl["groups"]) != 2:
            continue
        a, b = pl["groups"]
        ca = L.cells[(L.group == a)].mean(0)
        cb = L.cells[(L.group == b)].mean(0)
        if upright:  # plate in the x-y plane: length centroid to centroid, width across that direction
            d = (cb - ca)[:2]
            ln = float(np.linalg.norm(d)) or 1.0
            nrm = np.array([-d[1], d[0]]) / ln
            q = L.cells[np.isin(L.group, pl["groups"])][:, :2] @ nrm
            w = (q.max() - q.min() + 2 * L.info["z"]["r"]) * 1e-3
            out.append({"net": pl["net"], "slab": pl["slab"], "length_mm": round(ln, 1),
                        "section_mm2": round(w * t * 1e6, 1), "ohm": RHO_CU * ln * 1e-3 / (w * t)})
            continue
        zz = L.cells[np.isin(L.group, pl["groups"]), 2]
        h = (zz.max() - zz.min() + 2 * L.info["z"]["r"]) * 1e-3
        r = RHO_CU * abs(ca[0] - cb[0]) * 1e-3 / (h * t)
        out.append({"net": pl["net"], "slab": pl["slab"], "length_mm": round(abs(ca[0] - cb[0]), 1),
                    "section_mm2": round(h * t * 1e6, 1), "ohm": r})
    return out


def budget(L: LY.Layout, i_peak: float = 100.0, i_idc_rms: float | None = None,
           r_cell_dc: float = 0.0169) -> dict:
    """Series resistance from TS- to TS+ excluding (cells) and including the cells (DCIR 1 s and ACIR 1 kHz).
    r_cell_dc: powertrain/cell.py R0+R1+R2 at 25 degC mid SoC (fitted to batterydesign.net)."""
    ns, npar = LY.N_SERIES, LY.N_PARALLEL
    tab = tab_resistance()
    links = plate_links(L)
    int_cables = [c for c in L.cables if not c["name"].startswith(("hv_cable_bend_", "hvil_"))]
    cable_len = sum(c["length_mm"] for c in int_cables) * 1e-3 + 0.35  # + HV bay wiring (AIR, fuse, MSD, connectors)
    n_lugs = 2 * len(int_cables) + 10
    items = [
        {"item": "cell fuse tabs + welds (2 ends per cell, 14 in parallel, 16 groups)",
         "ohm": ns * 2 * tab["per_end"] / npar, "lo": ns * 2 * tab["per_end_lo"] / npar,
         "hi": ns * 2 * tab["per_end_hi"] / npar, "basis": "calc (Ni201 0.2 mm, neck 2.0 x 3.0 mm) + weld estimate"},
        {"item": f"group-plate series links ({len(links)}, 0.5 mm Cu)", "ohm": sum(q["ohm"] for q in links),
         "lo": 0.5 * sum(q["ohm"] for q in links), "hi": sum(q["ohm"] for q in links),
         "basis": "calc, upper bound (centroid-to-centroid)"},
        {"item": f"cables 25 mm2 class 5, {cable_len:.2f} m in series", "ohm": cable_len * CABLE_25_OHM_PER_M,
         "lo": cable_len * 0.69e-3, "hi": cable_len * CABLE_25_OHM_PER_M, "basis": "IEC 60228 max (lo: IACS)"},
        {"item": f"crimp lugs + bolted joints ({n_lugs})", "ohm": n_lugs * LUG_OHM[1], "lo": n_lugs * LUG_OHM[0],
         "hi": n_lugs * LUG_OHM[2], "basis": "estimate"},
        {"item": "maintenance plugs (4 contacts in series)", "ohm": 4 * 0.2e-3, "lo": 4 * K.MSD["r_contact_ohm"][0],
         "hi": 4 * K.MSD["r_contact_ohm"][1], "basis": "estimate (class)"},
        {"item": "main fuse FWX-150A", "ohm": K.FUSE["watts_loss_rated_w"] / K.FUSE["i_rated_a"] ** 2,
         "lo": 0.5 * K.FUSE["watts_loss_rated_w"] / K.FUSE["i_rated_a"] ** 2,
         "hi": K.FUSE["watts_loss_rated_w"] / K.FUSE["i_rated_a"] ** 2,
         "basis": "catalogue: 15.7 W at 150 A (hot); cold resistance lower"},
        {"item": "AIRs (2 x LEV100)", "ohm": 2 * 0.35e-3, "lo": 2 * K.AIR["r_contact_ohm"][0],
         "hi": 2 * K.AIR["r_contact_ohm"][1], "basis": "estimate (not published)"},
        {"item": "shunt", "ohm": K.SHUNT["ohm"], "lo": K.SHUNT["ohm"], "hi": K.SHUNT["ohm"], "basis": "design value"},
        {"item": "HV connector (Amphenol HVSL800022A16I, 2 x 8 mm Radsok poles)", "ohm": 2 * 0.3e-3, "lo": 2 * 0.1e-3,
         "hi": 2 * K.HV_CONNECTOR["r_contact_ohm"], "basis": "datasheet max 0.5 mOhm per pole; nominal estimate 0.3"},
    ]
    if L.info.get("hv") == "scooter":  # DESIGN.md 11: one contactor, main fuse, precharge, BMS; no MSDs
        items = [q for q in items if not q["item"].startswith(("maintenance", "AIRs"))]
        items.insert(5, {"item": "main contactor (1 x LEV100)", "ohm": 0.35e-3, "lo": K.AIR["r_contact_ohm"][0],
                         "hi": K.AIR["r_contact_ohm"][1], "basis": "estimate (not published)"})
    r_ic = sum(q["ohm"] for q in items)
    r_ic_lo = sum(q["lo"] for q in items)
    r_ic_hi = sum(q["hi"] for q in items)
    cells_dc = ns * r_cell_dc / npar
    cells_ac = ns * K.CELL["acir_meas_ohm"] / npar
    out = {
        "items": [{**q, "mohm": round(q["ohm"] * 1e3, 3), "mohm_lo": round(q["lo"] * 1e3, 3),
                   "mohm_hi": round(q["hi"] * 1e3, 3)} for q in items],
        "interconnect_mohm": round(r_ic * 1e3, 3), "interconnect_range_mohm": [round(r_ic_lo * 1e3, 3),
                                                                             round(r_ic_hi * 1e3, 3)],
        "assumed_in_powertrain_mohm": 6.0,
        "cells_dcir_mohm": round(cells_dc * 1e3, 2), "cells_acir_mohm": round(cells_ac * 1e3, 2),
        "pack_total_dc_mohm": round((cells_dc + r_ic) * 1e3, 2),
        "interconnect_share_of_pack_dc": round(r_ic / (cells_dc + r_ic), 3),
        "plate_links": links, "fuse_tab": {k: round(v * 1e3, 3) for k, v in tab.items()},
        "fuse_tab_fusing": fuse_tab_fusing(),
        "i_peak_a": i_peak,
        "loss_at_peak_w": {"interconnect": round(i_peak ** 2 * r_ic, 1), "cells_dc": round(i_peak ** 2 * cells_dc, 1)},
    }
    if i_idc_rms is not None:
        out["i_idc_rms_a"] = round(i_idc_rms, 2)
        out["loss_at_idc_rms_w"] = {"interconnect": round(i_idc_rms ** 2 * r_ic, 2),
                                    "cells_dc": round(i_idc_rms ** 2 * cells_dc, 2)}
    out["prospective_fault_current_a"] = {k: round(v) for k, v in LY.prospective_fault_current(r_ic).items()}
    return out


def markdown(b: dict) -> str:
    L = ["# Pack resistance budget (TS- to TS+, 20 degC)", "",
         "| Item | nominal mOhm | range mOhm | basis |", "|---|---|---|---|"]
    for q in b["items"]:
        L.append(f"| {q['item']} | {q['mohm']:.3f} | {q['mohm_lo']:.3f}-{q['mohm_hi']:.3f} | {q['basis']} |")
    L += ["", f"**Interconnect total: {b['interconnect_mohm']:.2f} mOhm** (range {b['interconnect_range_mohm'][0]:.2f}-"
          f"{b['interconnect_range_mohm'][1]:.2f}); powertrain/pack.py assumes {b['assumed_in_powertrain_mohm']:.1f} mOhm.",
          f"Cells: 16 x DCIR / 14 = {b['cells_dcir_mohm']:.2f} mOhm (1 s DC, cell.py fit) or "
          f"{b['cells_acir_mohm']:.2f} mOhm (1 kHz ACIR, batterydesign.net). Pack total (DC): "
          f"{b['pack_total_dc_mohm']:.2f} mOhm; interconnect share {100 * b['interconnect_share_of_pack_dc']:.0f} %.", "",
          f"Loss at {b['i_peak_a']:.0f} A (controller bus limit): interconnect {b['loss_at_peak_w']['interconnect']} W, "
          f"cells {b['loss_at_peak_w']['cells_dc']} W."]
    if "loss_at_idc_rms_w" in b:
        L.append(f"Loss at the IDC rms current {b['i_idc_rms_a']} A: interconnect {b['loss_at_idc_rms_w']['interconnect']} W, "
                 f"cells {b['loss_at_idc_rms_w']['cells_dc']} W.")
    ft = b["fuse_tab_fusing"]
    L += ["", "## Per-cell fuse tab (Ni201 0.2 mm, neck 2.0 x 3.0 mm)",
          f"Neck {b['fuse_tab']['neck']:.3f} mOhm, body {b['fuse_tab']['body']:.3f} mOhm per end. Adiabatic melt I2t "
          f"{min(ft['lo_rho']['i2t_A2s'], ft['hi_rho']['i2t_A2s']):.0f}-"
          f"{max(ft['lo_rho']['i2t_A2s'], ft['hi_rho']['i2t_A2s']):.0f} A2s (order of magnitude): blows in "
          f"{min(ft['hi_rho']['t_at_1000A_ms'], ft['lo_rho']['t_at_1000A_ms']):.1f}-"
          f"{max(ft['hi_rho']['t_at_1000A_ms'], ft['lo_rho']['t_at_1000A_ms']):.1f} ms at 1 kA (internal-short feed "
          f"from 13 parallel cells). Steady neck temperature rise by 1-D conduction to the cell cap and plate "
          f"(Ni201 k = 70 W/m K): {ft['dT_neck_7A_K']:.1f} K at 7.1 A (100 A pack), {ft['dT_neck_45A_K']:.0f} K at 45 A "
          f"(datasheet max), so it does not open in service. A pack-level fault cleared by the "
          f"FWX-150A loads each tab with {ft['main_fuse_clear_share_A2s']:.0f} A2s, below the tab's melt I2t: "
          f"{'selective' if ft['selective'] else 'NOT selective'}. Pulse-test 10 tabs before release.",
          "", "## Prospective bolted-fault current at the pack terminals",
          *(f"- {k}: {v} A" for k, v in b["prospective_fault_current_a"].items()),
          "", "Littelfuse CNN150E (80 Vdc) interrupts only 2.5 kA, so the main fuse is the 250 V / 50 kA-DC Bussmann "
              "FWX-150A."]
    return "\n".join(L) + "\n"
