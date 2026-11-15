"""16S14P Molicel P45B pack: series groups of the 2-RC cell, BMS limits, lumped thermal, 450 W charger.

The pack is 16 series groups of 14 parallel cells (DESIGN.md section 3). Each group is one 2-RC ECM with
14x the capacity and 1/14 the resistance (parallel cells assumed to share current equally: a known
simplification). Groups may have a capacity spread (option `capacity_sigma`), so the weakest group sets the
cut-off, as it would with top balancing by passive bleed (BQ76952).

Thermal: two nodes, cells (one lumped mass) and the aluminium IP67 enclosure under the floor. Enclosure to
ambient is natural convection plus forced convection from the under-floor airflow (flat-plate turbulent
correlation, Nu = 0.037 Re^0.8 Pr^1/3). All enclosure numbers are ASSUMED until the pack CAD exists.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .cell import P45B, CellParams, CellTables

AIR_K = 0.027  # W/m/K, air at ~35 degC
AIR_NU = 1.65e-5  # m2/s
AIR_PR = 0.71


def flat_plate_h(v_air: float, length: float) -> float:
    """Average forced-convection coefficient on a plate of `length` [m] (mixed laminar/turbulent)."""
    if v_air <= 0.05:
        return 0.0
    re = v_air * length / AIR_NU
    nu = (0.037 * re ** 0.8 - 871.0) * AIR_PR ** (1 / 3) if re > 5e5 else 0.664 * math.sqrt(re) * AIR_PR ** (1 / 3)
    return max(nu, 0.0) * AIR_K / length


@dataclass(frozen=True)
class PackParams:
    cell: CellParams = P45B
    n_series: int = 16
    n_parallel: int = 14
    r_interconnect_ohm: float = 0.006  # ASSUMED: busbars, nickel strip, fuse links, cables, MOSFET switch
    capacity_sigma: float = 0.0  # relative 1-sigma capacity spread between series groups (option)
    resistance_sigma: float = 0.0
    seed: int = 1
    # BMS policy (BQ76952, our firmware). Cell limits from the datasheet, derating bands ASSUMED.
    v_cell_max: float = 4.20
    v_cell_min: float = 2.80  # ASSUMED BMS under-voltage cut (datasheet floor 2.5 V); headroom for ageing
    v_cell_min_hard: float = 2.50  # [DS]
    t_dis_derate_start_c: float = 50.0  # ASSUMED: linear discharge derate to zero at t_dis_cut
    t_dis_cut_c: float = 58.0
    t_chg_derate_start_c: float = 45.0  # ASSUMED
    t_chg_cut_c: float = 55.0
    t_cell_limit_c: float = 55.0  # DESIGN.md D5 mark
    # Thermal (ASSUMED until pack CAD): cells bonded to the enclosure floor through a 1 mm gap pad.
    r_cells_enc_kw: float = 0.035  # K/W, all 224 cells to enclosure
    enc_mass_kg: float = 4.0  # aluminium enclosure + lid + busbars
    enc_cp: float = 900.0
    enc_area_total_m2: float = 0.53  # 550 x 300 x 120 mm box
    enc_area_forced_m2: float = 0.25  # floor + part of the sides in the under-floor stream
    enc_length_m: float = 0.55
    h_natural: float = 5.0  # W/m2/K
    underfloor_speed_ratio: float = 0.6  # ASSUMED air speed under the floor / vehicle speed
    # Mid-pack hot-spot: cell core and surface above the lumped mean, per watt of cell heat.
    r_hotspot_kw_per_cell: float = 3.0  # ASSUMED: radial core-to-can ~2 K/W plus pack position ~1 K/W

    @property
    def n_cells(self) -> int:
        return self.n_series * self.n_parallel

    @property
    def capacity_ah(self) -> float:
        return self.cell.capacity_ah * self.n_parallel

    @property
    def nominal_v(self) -> float:
        return 3.6 * self.n_series

    @property
    def energy_nominal_kwh(self) -> float:
        return self.nominal_v * self.capacity_ah / 1000.0


class Pack:
    """Series groups vectorised with numpy (n_series entries)."""

    def __init__(self, p: PackParams | None = None, soc: float = 1.0, t_c: float = 25.0):
        p = p or PackParams()
        self.p = p
        self.tab = CellTables(p.cell)
        rng = np.random.default_rng(p.seed)
        ns = p.n_series
        self.cap_scale = 1.0 + p.capacity_sigma * rng.standard_normal(ns) if p.capacity_sigma else np.ones(ns)
        self.r_scale = 1.0 + p.resistance_sigma * rng.standard_normal(ns) if p.resistance_sigma else np.ones(ns)
        self.group_ah = p.cell.capacity_ah * p.n_parallel * self.cap_scale
        # Top-balanced: every group starts at the same SoC.
        self.soc = np.full(ns, float(soc))
        self.v1 = np.zeros(ns)
        self.v2 = np.zeros(ns)
        self.t_cells = float(t_c)
        self.t_enc = float(t_c)
        self.a1 = self.a2 = None
        self._refresh(0.0)

    # ----- electrical -------------------------------------------------------------------------------------
    def _refresh(self, i_last: float):
        p = self.p
        r0, r1, r2 = self.tab.resistances(self.soc, self.t_cells)
        npar = p.n_parallel
        self.r0g = r0 * self.r_scale / npar
        self.r1g = r1 * self.r_scale / npar
        self.r2g = r2 * self.r_scale / npar
        self.ocvg = self.tab.ocv(self.soc)
        self.eg = self.ocvg - self.v1 - self.v2  # group source voltage behind R0
        self.e_pack = float(self.eg.sum())
        self.r_pack = float(self.r0g.sum()) + p.r_interconnect_ohm

    def current_for_power(self, p_w: float) -> float:
        """Pack current [A] (discharge > 0) that delivers terminal power p_w: P = (E - R I) I."""
        e, r = self.e_pack, self.r_pack
        disc = e * e - 4 * r * p_w
        if disc <= 0:
            return e / (2 * r)  # max-power point; caller must have limited p_w
        return (e - math.sqrt(disc)) / (2 * r)

    def terminal_voltage(self, i: float) -> float:
        return self.e_pack - self.r_pack * i

    def current_limits(self, i_ctrl_dis: float, i_ctrl_chg: float) -> tuple[float, float]:
        """(max discharge A, max charge A >= 0) from cell voltage windows, datasheet currents, temperatures."""
        p, c = self.p, self.p.cell
        # Voltage windows per group (instantaneous, through R0 + share of interconnect).
        r_g = self.r0g + p.r_interconnect_ohm / p.n_series
        i_v_dis = float(np.min((self.eg - p.v_cell_min) / r_g))
        i_v_chg = float(np.min((p.v_cell_max - self.eg) / r_g))
        t = self.t_cells
        f_dis = np.clip((p.t_dis_cut_c - t) / (p.t_dis_cut_c - p.t_dis_derate_start_c), 0.0, 1.0)
        i_dis = min(min(i_ctrl_dis, c.i_dis_max * p.n_parallel) * f_dis, max(i_v_dis, 0.0))
        if t < c.t_chg_min_c:
            i_cell_chg = 0.0
        elif t < 10.0:
            i_cell_chg = c.i_chg_max_cold
        else:
            i_cell_chg = c.i_chg_max
        f_chg = np.clip((p.t_chg_cut_c - t) / (p.t_chg_cut_c - p.t_chg_derate_start_c), 0.0, 1.0)
        i_chg = min(min(i_ctrl_chg, i_cell_chg * p.n_parallel) * f_chg, max(i_v_chg, 0.0))
        return float(i_dis), float(i_chg)

    def step(self, i: float, dt: float, t_amb_c: float, v_vehicle: float) -> dict:
        """Advance by dt with pack current i (discharge > 0). Returns channel dict for this step."""
        p = self.p
        tk = self.t_cells + 273.15
        vg = self.eg - self.r0g * i
        v_term = float(vg.sum()) - p.r_interconnect_ohm * i
        # Heat (pack total): Joule in R0, RC resistors, interconnect; reversible entropic term.
        q_joule = float(np.sum(i * i * self.r0g + self.v1 ** 2 / self.r1g + self.v2 ** 2 / self.r2g))
        q_ic = i * i * p.r_interconnect_ohm
        # Reversible heat: each of the 14 cells carries i/14, so a group gives -i*T*dU/dT in total.
        q_rev = float(np.sum(-i * tk * self.tab.dudt(self.soc)))
        p_chem = float(np.sum(self.ocvg)) * i
        tau1, tau2 = p.cell.tau1_s, p.cell.tau2_s
        a1, a2 = math.exp(-dt / tau1), math.exp(-dt / tau2)
        self.v1 = self.v1 * a1 + self.r1g * (1 - a1) * i
        self.v2 = self.v2 * a2 + self.r2g * (1 - a2) * i
        self.soc = self.soc - i * dt / (self.group_ah * 3600.0)
        # Thermal.
        c_cells = p.n_cells * p.cell.heat_capacity
        c_enc = p.enc_mass_kg * p.enc_cp
        h_f = flat_plate_h(p.underfloor_speed_ratio * abs(v_vehicle), p.enc_length_m)
        g_amb = p.h_natural * p.enc_area_total_m2 + h_f * p.enc_area_forced_m2
        q_ce = (self.t_cells - self.t_enc) / p.r_cells_enc_kw
        q_ea = g_amb * (self.t_enc - t_amb_c)
        q_cells = q_joule + q_rev
        self.t_cells += (q_cells - q_ce) * dt / c_cells
        self.t_enc += (q_ce + q_ic - q_ea) * dt / c_enc
        q_per_cell = max(q_cells, 0.0) / p.n_cells
        out = {
            "v": v_term,
            "i": i,
            "v_cell_min": float(np.min(vg)) / 1.0,
            "v_cell_max": float(np.max(vg)),
            "soc": float(np.mean(self.soc)),
            "soc_min": float(np.min(self.soc)),
            "q_cells": q_cells,
            "q_joule": q_joule + q_ic,
            "q_rev": q_rev,
            "p_chem": p_chem,
            "t_cells": self.t_cells,
            "t_cell_hot": self.t_cells + q_per_cell * p.r_hotspot_kw_per_cell,
            "t_enc": self.t_enc,
        }
        self._refresh(i)
        return out

    @property
    def stored_rc_energy(self) -> float:
        """Energy in the RC capacitors [J] (for the energy balance)."""
        c1 = self.p.cell.tau1_s / self.r1g
        c2 = self.p.cell.tau2_s / self.r2g
        return float(np.sum(0.5 * c1 * self.v1 ** 2 + 0.5 * c2 * self.v2 ** 2))


@dataclass(frozen=True)
class ChargerParams:
    """About 450 W on-board charger module (DESIGN.md section 3). Efficiency and CV cut-off ASSUMED."""

    p_out_max_w: float = 450.0
    i_out_max_a: float = 8.0
    efficiency: float = 0.92
    i_term_a: float = 0.05 * 14 * 4.5 / 2  # CV terminates at C/40 per cell = 1.6 A pack (ASSUMED)


def simulate_charge(pack: Pack, cp: ChargerParams | None = None, t_amb_c: float = 25.0, dt: float = 5.0,
                    t_max_s: float = 16 * 3600) -> dict:
    """CC (power-limited) then CV at 16 x 4.20 V. Returns time series and the times to 80 % and full."""
    cp = cp or ChargerParams()
    p = pack.p
    v_cv = p.v_cell_max * p.n_series
    ts, socs, vs, is_, tcs = [], [], [], [], []
    t = 0.0
    t80 = None
    e_grid = 0.0
    while t < t_max_s:
        e, r = pack.e_pack, pack.r_pack
        i_cc = min(cp.i_out_max_a, cp.p_out_max_w / max(e, 1.0))
        _, i_bms = pack.current_limits(0.0, 1e9)
        i_cv = (v_cv - e) / r
        i = min(i_cc, i_bms, i_cv)
        if i <= cp.i_term_a and i_cv < i_cc:
            break
        out = pack.step(-i, dt, t_amb_c, 0.0)
        e_grid += out["v"] * i / cp.efficiency * dt
        t += dt
        ts.append(t)
        socs.append(out["soc"])
        vs.append(out["v"])
        is_.append(i)
        tcs.append(out["t_cells"])
        if t80 is None and out["soc_min"] >= 0.8:
            t80 = t
    return {"t": np.array(ts), "soc": np.array(socs), "v": np.array(vs), "i": np.array(is_),
            "t_cells": np.array(tcs), "t_full_s": t, "t_80_s": t80, "e_grid_kwh": e_grid / 3.6e6}
