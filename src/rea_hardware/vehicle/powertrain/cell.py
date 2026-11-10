"""Molicel INR21700-P45B: 2-RC equivalent-circuit cell model with heat generation and lumped thermal mass.

Sources (cited where each number is used):
  [DS]  Molicel "Cell Specifications of INR-21700-P45B", doc INR21700P45B-01 ver 0.2 (E-One Moli Energy),
        copy at https://www.kronium.cz/uploads/p45b-datasheet.pdf
  [BD]  batterydesign.net / Melstronic, "Molicel P45B 21700 Tests" (2 genuine cells, 22 degC),
        https://www.batterydesign.net/genuine-p45b-tests/  -- capacity, Wh and mean voltage at C/5, 1C, 2C,
        5C and 40 A; 1 kHz ACIR 6.2 mOhm at 30 % SoC; mass 66.75 g without wrap.

Everything marked ASSUMED is not from a P45B source: it is a generic NMC/graphite 21700 value and should be
replaced by HPPC data from our own cells. The OCV curve and R0/R1/R2 were tuned (see
tests/vehicle/test_powertrain_cell.py) so the model reproduces the [BD] capacity and mean-voltage table.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

R_GAS = 8.314
T_REF_K = 298.15


def _arr(x):
    return np.asarray(x, dtype=float)


@dataclass(frozen=True)
class CellParams:
    name: str = "Molicel INR21700-P45B"
    # [DS] 4.5 Ah typical, 4.35 Ah min (0.9 A to 2.5 V at 23 degC). [BD] measured 4.485/4.492 Ah at C/5.
    capacity_ah: float = 4.50
    v_max: float = 4.20  # [DS] end-of-charge voltage 4.20 +/- 0.05 V
    v_min: float = 2.50  # [DS] end-of-discharge voltage
    i_dis_max: float = 45.0  # [DS] max continuous discharge current
    i_chg_max: float = 9.0  # [DS] max continuous charge current (10-60 degC surface, fig 4.14)
    i_chg_max_cold: float = 4.5  # [DS] fig 4.14: 4.5 A between 0 and 10 degC; 0 A below 0 degC
    t_chg_min_c: float = 0.0  # [DS] charge 0-60 degC (environment)
    t_chg_max_c: float = 60.0
    t_dis_min_c: float = -40.0  # [DS] discharge -40..60 degC environment, surface limit 80 degC
    t_dis_max_c: float = 60.0
    t_surface_abs_max_c: float = 80.0  # [DS] 11.2 limit of cell surface temperature, discharging
    mass_kg: float = 0.0675  # [BD] 66.75 g + ~0.6 g wrap; [DS] 70.0 g max
    cp_j_kgk: float = 1050.0  # ASSUMED: typical 21700 NMC specific heat 0.95-1.1 kJ/kg/K
    diameter_m: float = 0.0214  # [DS]
    height_m: float = 0.0700  # [DS]

    # OCV(SoC) at 25 degC. ASSUMED shape (generic Ni-rich NMC / graphite-SiOx); plateau offset FITTED with
    # the resistances below against the [BD] rate table. SoC 0 is defined at 2.5 V rest, SoC 1 as rested after
    # the rated CC-CV charge. The two points above 1 only exist so a CV charge (and regen at full) can push
    # the cell to 4.20 V; they are never reached in normal use.
    soc_bp: tuple = (0.0, 0.01, 0.02, 0.04, 0.07, 0.10, 0.15, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80,
                     0.90, 0.95, 1.00, 1.01, 1.10)
    ocv_bp: tuple = (2.500, 2.988, 3.108, 3.228, 3.318, 3.378, 3.443, 3.488, 3.553, 3.606, 3.663, 3.733,
                     3.818, 3.908, 4.008, 4.078, 4.175, 4.200, 4.450)
    # Entropic coefficient dOCV/dT [V/K] vs SoC. ASSUMED: typical NMC/graphite magnitudes (+-0.1-0.3 mV/K,
    # e.g. Viswanathan et al., J. Power Sources 195 (2010) 3720). Sign convention: q_rev = -I*T*dU/dT, I>0
    # discharge.
    dudt_soc_bp: tuple = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
    dudt_bp: tuple = (-0.30e-3, -0.25e-3, -0.15e-3, -0.06e-3, -0.01e-3, 0.02e-3, 0.0, -0.04e-3, -0.07e-3,
                      -0.05e-3, -0.02e-3)

    # Resistances at 25 degC, mid SoC. FITTED (scipy least_squares of constant_current_discharge, with the
    # cell's own self-heating, against BD_RATE_TABLE at 22 degC). R0 is a DC ~1 s resistance, so it sits well
    # above the 1 kHz ACIR ([BD] 6.2 mOhm, [DS] <= 8 mOhm). Time constants tau1 ~ 10 s, tau2 ~ 150 s are
    # ASSUMED (no P45B pulse data found); CC data constrain only the total R0+R1+R2.
    # Known gap: one Arrhenius term cannot also reproduce the [DS] cold capacities (0 degC >= 3.85 Ah,
    # -20 degC >= 3.60 Ah at 4.5 A); the model overpredicts cold capacity. Events here run at 25/45 degC.
    r0_ohm: float = 0.0143
    r1_ohm: float = 0.0015
    tau1_s: float = 10.0
    r2_ohm: float = 0.0011
    tau2_s: float = 150.0
    # Arrhenius activation energies [J/mol]. FITTED as above. They are below the 15-35 kJ/mol literature
    # range, which is conservative for hot events (less resistance drop when warm, so more heat).
    ea_r0: float = 12_200.0
    ea_rc: float = 17_800.0
    # Low-SoC resistance rise: R *= 1 + k_low*exp(-soc/s_low). ASSUMED shape, FITTED k and s (they give the
    # high-rate capacity fall-off in [BD]).
    k_low: float = 2.67
    s_low: float = 0.129

    @property
    def heat_capacity(self) -> float:
        return self.mass_kg * self.cp_j_kgk

    @property
    def surface_area(self) -> float:
        r = self.diameter_m / 2
        return 2 * math.pi * r * self.height_m + 2 * math.pi * r * r


P45B = CellParams()


@dataclass
class CellTables:
    """Pre-built interpolation arrays (np.interp is the hot path)."""

    p: CellParams = field(default_factory=CellParams)

    def __post_init__(self):
        self.soc_bp = _arr(self.p.soc_bp)
        self.ocv_bp = _arr(self.p.ocv_bp)
        self.dudt_soc = _arr(self.p.dudt_soc_bp)
        self.dudt_v = _arr(self.p.dudt_bp)

    def ocv(self, soc):
        return np.interp(soc, self.soc_bp, self.ocv_bp)

    def dudt(self, soc):
        return np.interp(soc, self.dudt_soc, self.dudt_v)

    def soc_from_ocv(self, v):
        return np.interp(v, self.ocv_bp, self.soc_bp)

    def resistances(self, soc, t_c):
        """Return R0, R1, R2 [ohm] for SoC (0-1) and cell temperature [degC] (scalars or arrays)."""
        p = self.p
        tk = _arr(t_c) + 273.15
        f0 = np.exp(p.ea_r0 / R_GAS * (1.0 / tk - 1.0 / T_REF_K))
        frc = np.exp(p.ea_rc / R_GAS * (1.0 / tk - 1.0 / T_REF_K))
        fs = 1.0 + p.k_low * np.exp(-np.clip(soc, 0.0, 1.0) / p.s_low)
        return p.r0_ohm * f0 * fs, p.r1_ohm * frc * fs, p.r2_ohm * frc * fs


class Cell:
    """Single cell, 2-RC ECM, exact zero-order-hold discretisation of the RC branches.

    State: soc, v1, v2 [V], temperature [degC]. Current I > 0 is discharge.
    """

    def __init__(self, params: CellParams = P45B, soc: float = 1.0, t_c: float = 25.0):
        self.p = params
        self.tab = CellTables(params)
        self.soc = soc
        self.v1 = 0.0
        self.v2 = 0.0
        self.t_c = t_c

    def terminal_voltage(self, i: float) -> float:
        r0, _, _ = self.tab.resistances(self.soc, self.t_c)
        return float(self.tab.ocv(self.soc) - self.v1 - self.v2 - r0 * i)

    def step(self, i: float, dt: float, h_w_m2k: float = 10.0, t_amb_c: float = 25.0) -> dict:
        p = self.p
        r0, r1, r2 = self.tab.resistances(self.soc, self.t_c)
        ocv = float(self.tab.ocv(self.soc))
        v = ocv - self.v1 - self.v2 - r0 * i
        q_joule = i * i * r0 + self.v1 ** 2 / r1 + self.v2 ** 2 / r2
        q_rev = -i * (self.t_c + 273.15) * float(self.tab.dudt(self.soc))
        a1 = math.exp(-dt / p.tau1_s)
        a2 = math.exp(-dt / p.tau2_s)
        self.v1 = self.v1 * a1 + r1 * (1 - a1) * i
        self.v2 = self.v2 * a2 + r2 * (1 - a2) * i
        self.soc -= i * dt / (p.capacity_ah * 3600.0)
        q_out = h_w_m2k * p.surface_area * (self.t_c - t_amb_c)
        self.t_c += (q_joule + q_rev - q_out) * dt / p.heat_capacity
        return {"v": v, "ocv": ocv, "q": q_joule + q_rev}


def constant_current_discharge(i: float, t_amb_c: float = 22.0, h_w_m2k: float = 10.0, dt: float = 1.0,
                               params: CellParams = P45B) -> dict:
    """Datasheet-style CC discharge from full (rested at 4.2 V) to v_min. Returns Ah, Wh, mean V, peak T."""
    c = Cell(params, soc=1.0, t_c=t_amb_c)
    ah = wh = 0.0
    t_peak = t_amb_c
    for _ in range(int(1.2 * params.capacity_ah * 3600 / (i * dt)) + 10):
        out = c.step(i, dt, h_w_m2k, t_amb_c)
        if out["v"] <= params.v_min or c.soc <= -0.02:
            break
        ah += i * dt / 3600.0
        wh += out["v"] * i * dt / 3600.0
        t_peak = max(t_peak, c.t_c)
    return {"ah": ah, "wh": wh, "v_mean": wh / ah if ah > 0 else float("nan"), "t_peak_c": t_peak}


# [BD] measured at 22 degC (mean of the two samples). The 40 A test was forced-air cooled.
BD_RATE_TABLE = [
    # (current A, Ah, Wh, mean V, cooling h [W/m2K] ASSUMED: cell in a bench fixture with lead conduction ~15, forced air ~45)
    (0.9, 4.4885, 16.315, 3.635, 15.0),
    (4.5, 4.399, 15.785, 3.59, 15.0),
    (9.0, 4.420, 15.635, 3.54, 15.0),
    (22.5, 4.3635, 14.70, 3.365, 15.0),
    (40.0, 4.2565, 13.665, 3.21, 45.0),
]
