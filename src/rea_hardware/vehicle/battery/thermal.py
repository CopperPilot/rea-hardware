"""Pack thermal network: one node per cell (224), one per busbar plate, enclosure panels, interior, HV bay.

Implicit (backward-Euler) integration of C dT/dt = q - G T + G_amb T_amb with the conductance matrix rebuilt every
step (convection depends on vehicle speed). Pack current comes from the battery terminal power of the powertrain
co-simulation (rea_hardware.vehicle.powertrain), solved against this model's own pack EMF and resistance, so SoC
and temperature feed back on the current.

Cell heat: q = (I/14)^2 (R0 + R1 + R2)(SoC, T) - (I/14) T dU/dT, with the fitted P45B resistances of
powertrain/cell.py (quasi-steady: the RC branches are taken as fully charged, which over-predicts heat in short
pulses - conservative). Parallel cells share current equally (the fuse-tab resistance, ~10 % of the cell DCIR,
helps that; a known simplification).

Conductances are ESTIMATES (no pack test yet) with the ranges noted; the ones that set the result (cell to floor
through the gap pad, outer-slab cell ends to the side walls, under-floor air speed) are swept in `sensitivity`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from ..powertrain.cell import P45B, CellTables
from ..powertrain.pack import flat_plate_h
from . import components as K
from . import layout as LY
from . import resistance as RS

SIGMA = 5.670e-8


@dataclass
class ThermalParams:
    # cell
    c_cell: float = P45B.mass_kg * P45B.cp_j_kgk          # J/K (cell.py: 67.5 g x 1050 J/kg K, cp ASSUMED)
    r_core_half_kw: float = 1.0                          # K/W, cell node -> core (cell.py hot-spot: ~2 K/W core-can)
    # conductances, W/K (ESTIMATES, range in comments)
    g_cell_cell: float = 0.03       # neighbours in a slab through the holder ribs + air (0.015-0.06)
    g_cell_floor: float = 0.30      # bottom-row cell -> floor: 1 mm gap pad k~3 W/mK over ~4 x 50 mm, in series with
                                    #   the cell's radial resistance (0.15-0.6)
    g_cell_wall_end: float = 0.15   # outer-slab cell end -> side wall: tab + 1 mm insulating pad (k~1.5) in series
                                    #   with half the cell's axial conduction (0.08-0.3)
    g_cell_lid: float = 0.005       # top-row cell -> lid across ~2.5 mm air
    g_cell_air: float = 0.003       # cell lateral surface -> interior air (h ~2 W/m2K, enclosed)
    g_cell_end_end: float = 0.007   # cell ends across a segment wall (2 air gaps + FR-4)
    g_tab: float = 0.0093           # cell -> busbar plate through one Ni201 fuse-tab neck (k 70 W/mK)
    # upright single-layer slab (battery/slab.py), ESTIMATES with ranges:
    g_cell_floor_up: float = 0.35   # cell bottom (can end, ~360 mm2) -> floor: tab + 0.5 mm plate (not under the
                                    #   whole end) + 0.8 mm insulating gap pad (k ~3) + contact (0.2-0.7)
    g_cell_lid_up: float = 0.006    # cell top -> lid across the 1.8 mm air gap + 0.5 mm FR sheet
    g_cell_wall_up: float = 0.03    # outer-ring cell -> wall through the holder border + lane air (0.015-0.06)
    g_plate_floor_up: float = 1500.0  # W/m2K bottom plate -> floor through the 0.8 mm pad (k ~1.5-3, contact)
    g_floor_wall: float = 2.5       # 5052 corner conduction (floor <-> side wall), per side
    g_floor_end: float = 1.6
    g_wall_lid: float = 0.5         # through the gasket + bolts, per side wall
    g_end_lid: float = 0.3
    g_air_panel_h: float = 2.5      # W/m2K interior air <-> enclosure panels
    g_hv_tub: float = 1.0           # HV bay box <-> tub rear wall (bolted flange)
    # outside
    eps: float = 0.85               # emissivity: anodised / powder-coated 5052 (ESTIMATE)
    h_nat_floor: float = 3.0        # W/m2K, downward-facing plate (low)
    h_nat_side: float = 4.0
    h_nat_lid: float = 2.0          # lid under the floorboard (enclosed cavity)
    floor_speed_ratio: float = 0.6  # under-floor air speed / vehicle speed (powertrain PackParams, ASSUMED)
    side_speed_ratio: float = 0.2   # side walls behind the body side panels (ASSUMED)
    rad_view_lid: float = 0.5       # lid sees the floorboard (near the cavity temperature)
    # masses for the panels (5052 2.68 g/cc, cp 900)
    al_cp: float = 900.0
    # auxiliary heat
    air_coil_w: float = 2 * K.AIR["coil_w"]  # two LEV100 coils at 12 V (no economiser), whenever the TS is on
    bms_w: float = 1.0
    balance_w: float = 0.0          # passive balancing heat on the BMS (charging case)
    # BMS policy, same numbers as powertrain/pack.py PackParams (ASSUMED there)
    t_dis_derate: float = 50.0
    t_dis_cut: float = 58.0
    t_chg_derate: float = 45.0
    t_chg_cut: float = 55.0
    i_dis_max: float = 100.0        # controller bus-current limit (powertrain/drive.py InverterParams)


@dataclass
class Model:
    L: LY.Layout
    tp: ThermalParams = field(default_factory=ThermalParams)

    def __post_init__(self):
        L, tp = self.L, self.tp
        self.nc = len(L.cells)
        self.np_ = len(L.plates)
        names = [f"cell{i}" for i in range(self.nc)] + [f"plate{j}" for j in range(self.np_)]
        self.panels = ["floor", "wall+y", "wall-y", "front", "rear", "lid", "interior", "hv_bay"]
        names += self.panels
        self.names = names
        self.n = len(names)
        self.idx = {nm: i for i, nm in enumerate(names)}
        zs, ys, xs = L.info["z"], L.info["y"], L.info["x"]
        Lx = (xs["x1"] - xs["x0"]) * 1e-3
        Wy = 2 * ys["half"] * 1e-3
        Hz = (zs["z_top_main"] - L.p["floor_z"]) * 1e-3
        self.area = {"floor": Lx * Wy, "wall+y": Lx * Hz, "wall-y": Lx * Hz, "front": Wy * Hz, "rear": Wy * Hz,
                     "lid": Lx * Wy + 0.21 * 0.23 * 0.4, "hv_bay": 0.085 * 0.2 * 2 + 0.2 * 0.16 * 2 + 0.085 * 0.16 * 2}
        tk = {"floor": L.p["floor_t"], "wall+y": L.p["wall_t"], "wall-y": L.p["wall_t"], "front": L.p["wall_t"],
              "rear": L.p["wall_t"], "lid": L.p["lid_t"]}
        C = np.zeros(self.n)
        C[:self.nc] = tp.c_cell
        # plates: copper mass ~ cells on the plate x pitch^2 x t (minus holes ~30 %)
        for j, pl in enumerate(L.plates):
            a = len(pl["cells"]) * (L.p["pitch"] * 1e-3) ** 2 * 0.7
            C[self.nc + j] = a * L.p["plate_t"] * 1e-3 * 8960 * 385 + len(pl["cells"]) * 0.0006 * 445
        for k, t in tk.items():
            C[self.idx[k]] = self.area[k] * t * 1e-3 * 2680 * tp.al_cp
        # interior: holders (PC ~0.75 kg, cp 1200), FR-4 walls, gap pad, air
        C[self.idx["interior"]] = 0.75 * 1200 + 0.25 * 1100 + 0.01 * 1005
        # HV bay: box ~0.9 kg Al + switchgear ~0.8 kg (copper / steel, cp ~450)
        C[self.idx["hv_bay"]] = 0.9 * 900 + 0.8 * 450
        self.C = C
        self._static_G()
        self.tab = CellTables(P45B)
        r = RS.budget(L)
        self.r_ic = r["interconnect_mohm"] * 1e-3
        self.r_tab_end = RS.tab_resistance()["per_end"]
        self.plate_link_r = {q["net"]: q["ohm"] for q in r["plate_links"]}
        # where the interconnect heat goes: tabs -> cells / plates; plates -> plate nodes; cables -> interior;
        # fuse, AIRs, shunt, MSDs, connectors -> HV bay
        self.r_hv = sum(q["ohm"] for q in r["items"] if any(s in q["item"] for s in
                                                             ("fuse", "AIR", "contactor", "shunt", "HV conn", "maintenance")))
        self.r_cable = sum(q["ohm"] for q in r["items"] if q["item"].startswith(("cables", "crimp")))

    # -------------------------------------------------------------------------------------------- network
    def _static_G(self):
        L, tp = self.L, self.tp
        n = self.n
        G = np.zeros((n, n))

        def link(a, b, g):
            G[a, a] += g
            G[b, b] += g
            G[a, b] -= g
            G[b, a] -= g

        X = L.cells
        pit = L.p["pitch"]
        if L.info.get("orientation") == "upright":
            self._static_G_upright(G, link)
            self.G0 = G
            self.G0s = sp.csc_matrix(G)
            return
        for s in LY.SLAB_ORDER:
            ii = np.where(L.slab == s)[0]
            P = X[ii][:, [0, 2]]
            for a_ in range(len(ii)):
                d = np.linalg.norm(P - P[a_], axis=1)
                for b_ in np.where((d > 1) & (d < 1.1 * pit))[0]:
                    if b_ > a_:
                        link(ii[a_], ii[b_], tp.g_cell_cell)
        # end-to-end across segment walls (same x, z in adjacent slabs)
        for sa, sb in (("A", "B"), ("B", "C")):
            ia, ib = np.where(L.slab == sa)[0], np.where(L.slab == sb)[0]
            for a_ in ia:
                d = np.linalg.norm(X[ib][:, [0, 2]] - X[a_][[0, 2]], axis=1)
                if d.min() < 1.0:
                    link(a_, ib[d.argmin()], tp.g_cell_end_end)
        zr = L.info["z"]["rows"]
        fl, wp, wm, lid, air = (self.idx[k] for k in ("floor", "wall+y", "wall-y", "lid", "interior"))
        top_main = L.p["rows"] - 1
        for i in range(self.nc):
            if L.row[i] == 0:
                link(i, fl, tp.g_cell_floor)
            if L.row[i] in (top_main, L.p["rows"]):
                link(i, lid, tp.g_cell_lid)
            if L.slab[i] == "A":
                link(i, wp, tp.g_cell_wall_end)
            if L.slab[i] == "C":
                link(i, wm, tp.g_cell_wall_end)
            link(i, air, tp.g_cell_air)
        _ = zr
        # cells <-> plates through the tabs; plates <-> interior air
        for j, pl in enumerate(L.plates):
            pj = self.nc + j
            for i in pl["cells"]:
                link(i, pj, tp.g_tab)
            a = len(pl["cells"]) * (pit * 1e-3) ** 2
            link(pj, air, 2.0 * a)
        f, b = self.idx["front"], self.idx["rear"]
        link(fl, wp, tp.g_floor_wall)
        link(fl, wm, tp.g_floor_wall)
        link(fl, f, tp.g_floor_end)
        link(fl, b, tp.g_floor_end)
        for w in (wp, wm):
            link(w, lid, tp.g_wall_lid)
            link(w, f, 0.8)
            link(w, b, 0.8)
        for w in (f, b):
            link(w, lid, tp.g_end_lid)
        for k in ("floor", "wall+y", "wall-y", "front", "rear", "lid"):
            link(air, self.idx[k], tp.g_air_panel_h * self.area[k])
        link(self.idx["hv_bay"], b, tp.g_hv_tub)
        self.G0 = G
        self.G0s = sp.csc_matrix(G)

    def _static_G_upright(self, G, link):
        """One layer of upright cells (battery/slab.py): neighbours in x-y; every cell stands on the floor (gap pad
        under its bottom plate) and faces the lid across the top gap; the outer ring of cells sees the side / end
        walls through the holder border."""
        L, tp = self.L, self.tp
        X = L.cells[:, :2]
        pit = L.p["pitch"]
        for a_ in range(self.nc):
            d = np.linalg.norm(X - X[a_], axis=1)
            for b_ in np.where((d > 1) & (d < 1.1 * pit))[0]:
                if b_ > a_:
                    link(a_, b_, tp.g_cell_cell)
        fl, wp, wm, lid, air, f, b = (self.idx[k] for k in ("floor", "wall+y", "wall-y", "lid", "interior", "front",
                                                             "rear"))
        ymax, ymin = X[:, 1].max(), X[:, 1].min()
        xmax, xmin = X[:, 0].max(), X[:, 0].min()
        for i in range(self.nc):
            link(i, fl, tp.g_cell_floor_up)
            link(i, lid, tp.g_cell_lid_up)
            link(i, air, tp.g_cell_air)
            if X[i, 1] > ymax - 0.6 * pit:
                link(i, wp, tp.g_cell_wall_up)
            if X[i, 1] < ymin + 0.6 * pit:
                link(i, wm, tp.g_cell_wall_up)
            if X[i, 0] > xmax - 0.5 * pit:
                link(i, f, tp.g_cell_wall_up)
            if X[i, 0] < xmin + 0.5 * pit:
                link(i, b, tp.g_cell_wall_up)
        for j, pl in enumerate(L.plates):
            pj = self.nc + j
            for i in pl["cells"]:
                link(i, pj, tp.g_tab)
            a = len(pl["cells"]) * (pit * 1e-3) ** 2
            link(pj, air, 2.0 * a)
            if pl.get("face_sign", 1) < 0:  # bottom plates lie on the floor gap pad
                link(pj, fl, tp.g_plate_floor_up * a)
        link(fl, wp, tp.g_floor_wall)
        link(fl, wm, tp.g_floor_wall)
        link(fl, f, tp.g_floor_end)
        link(fl, b, tp.g_floor_end)
        for w in (wp, wm):
            link(w, lid, tp.g_wall_lid)
            link(w, f, 0.8)
            link(w, b, 0.8)
        for w in (f, b):
            link(w, lid, tp.g_end_lid)
        for k in ("floor", "wall+y", "wall-y", "front", "rear", "lid"):
            link(air, self.idx[k], tp.g_air_panel_h * self.area[k])
        link(self.idx["hv_bay"], lid, tp.g_hv_tub)

    def g_ambient(self, v: float, t_surf: float = 40.0) -> np.ndarray:
        """Conductance to ambient per node (W/K) at vehicle speed v [m/s]."""
        tp = self.tp
        g = np.zeros(self.n)
        tk = t_surf + 273.15
        h_rad = 4 * tp.eps * SIGMA * tk ** 3
        Lx = self.area["floor"] / (2 * self.L.info["y"]["half"] * 1e-3)
        hf = tp.h_nat_floor + flat_plate_h(tp.floor_speed_ratio * abs(v), Lx) + h_rad
        hs = tp.h_nat_side + flat_plate_h(tp.side_speed_ratio * abs(v), Lx) + h_rad
        hl = tp.h_nat_lid + tp.rad_view_lid * h_rad
        g[self.idx["floor"]] = hf * self.area["floor"]
        for k in ("wall+y", "wall-y", "front", "rear"):
            g[self.idx[k]] = hs * self.area[k]
        g[self.idx["lid"]] = hl * self.area["lid"]
        g[self.idx["hv_bay"]] = (tp.h_nat_side + flat_plate_h(tp.side_speed_ratio * abs(v), 0.1) + h_rad) * \
            self.area["hv_bay"]
        return g

    # -------------------------------------------------------------------------------------------- electrical
    def pack_emf_r(self, soc: float, t_cells: np.ndarray) -> tuple[float, float]:
        """Pack EMF and resistance (cells per group in parallel at their own temperature, + interconnect)."""
        r0, r1, r2 = self.tab.resistances(soc, t_cells)
        rc = r0 + r1 + r2 + 2 * self.r_tab_end
        g_par = np.zeros(LY.N_SERIES)
        np.add.at(g_par, self.L.group - 1, 1.0 / rc)
        r_pack = float(np.sum(1.0 / g_par)) + self.r_ic - LY.N_SERIES * 2 * self.r_tab_end / LY.N_PARALLEL
        e = LY.N_SERIES * float(self.tab.ocv(soc))
        return e, r_pack

    def current_for_power(self, p_w: float, e: float, r: float) -> float:
        disc = e * e - 4 * r * p_w
        if disc <= 0:
            return e / (2 * r)
        return (e - math.sqrt(disc)) / (2 * r)

    def heat(self, i_pack: float, soc: float, T: np.ndarray, extra_hv: float = 0.0) -> np.ndarray:
        """Heat per node [W] for pack current i_pack (discharge > 0)."""
        L, tp = self.L, self.tp
        q = np.zeros(self.n)
        tc = T[:self.nc]
        r0, r1, r2 = self.tab.resistances(soc, tc)
        rc = r0 + r1 + r2
        # current share per cell inside its group ~ 1 / (R_cell + tabs)
        g = 1.0 / (rc + 2 * self.r_tab_end)
        gsum = np.zeros(LY.N_SERIES)
        np.add.at(gsum, L.group - 1, g)
        ic = i_pack * g / gsum[L.group - 1]
        q_rev = -ic * (tc + 273.15) * float(self.tab.dudt(soc))
        q[:self.nc] = ic * ic * rc + q_rev + ic * ic * self.r_tab_end  # half of each tab's heat to the cell
        for j, pl in enumerate(L.plates):
            q[self.nc + j] += float(np.sum(ic[pl["cells"]] ** 2)) * self.r_tab_end / 2  # other half of the tab
            q[self.nc + j] += i_pack ** 2 * self.plate_link_r.get(pl["net"], 0.0)
        q[self.idx["interior"]] += i_pack ** 2 * self.r_cable
        q[self.idx["hv_bay"]] += i_pack ** 2 * self.r_hv + tp.air_coil_w + tp.bms_w + extra_hv
        q[self.idx["hv_bay"]] += tp.balance_w
        return q

    # -------------------------------------------------------------------------------------------- run
    def run(self, t: np.ndarray, p_bat: np.ndarray | None, v: np.ndarray, t_amb: float, t0: float | np.ndarray,
            soc0: float, dt: float = 1.0, record_dt: float = 10.0, mode: str = "power", charger=None,
            ts_on: bool = True, stop_soc: float = 0.03) -> dict:
        """Integrate over the profile. mode 'power': p_bat(t) at the terminals (discharge > 0);
        mode 'charge': CC/CV charger dict {p_w, i_a, v_cv, i_term} (current negative)."""
        tp = self.tp
        T = np.full(self.n, float(t0)) if np.isscalar(t0) else np.array(t0, float)
        soc = soc0
        cap_as = LY.N_PARALLEL * P45B.capacity_ah * 3600.0
        tt = np.arange(0.0, float(t[-1]) + 1e-9, dt)
        rec = {"t": [], "T_cells": [], "T_panels": [], "soc": [], "i": [], "q_cells": [], "v": []}
        e_in = e_out = 0.0
        E0 = float(self.C @ T)
        next_rec = 0.0
        derated = 0.0
        stop = "end of profile"
        for _k, ti in enumerate(tt):
            vv = float(np.interp(ti, t, v)) if v is not None else 0.0
            e, r = self.pack_emf_r(soc, T[:self.nc])
            t_hot = float(T[:self.nc].max())
            if mode == "power":
                i = self.current_for_power(float(np.interp(ti, t, p_bat)), e, r)
                if i > 0:  # BMS discharge derate (powertrain PackParams policy: 50 -> 58 degC)
                    f = min(1.0, max(0.0, (tp.t_dis_cut - t_hot) / (tp.t_dis_cut - tp.t_dis_derate)))
                    if f < 1.0:
                        i = min(i, f * tp.i_dis_max)
                        derated += dt
            else:
                i_cc = min(charger["i_a"], charger["p_w"] / max(e, 1.0))
                i_cv = (charger["v_cv"] - e) / r
                f = min(1.0, max(0.0, (tp.t_chg_cut - t_hot) / (tp.t_chg_cut - tp.t_chg_derate)))
                if f < 1.0:
                    derated += dt
                i = -max(0.0, min(i_cc * f, i_cv))
                if -i <= charger["i_term"] and i_cv < i_cc:
                    stop = "charge terminated (CV taper)"
                    break
            q = self.heat(i, soc, T, 0.0 if ts_on else -tp.air_coil_w)
            ga = self.g_ambient(vv, float(np.mean(T[self.idx["floor"]])))
            A = (self.G0s + sp.diags(self.C / dt + ga)).tocsc()
            T_new = spla.spsolve(A, self.C / dt * T + q + ga * t_amb)
            e_in += float(q.sum()) * dt
            e_out += float(ga @ (T_new - t_amb)) * dt
            T = T_new
            soc -= i * dt / cap_as
            if ti + 1e-9 >= next_rec:
                rec["t"].append(ti)
                rec["T_cells"].append(T[:self.nc].copy())
                rec["T_panels"].append(T[self.nc + self.np_:].copy())
                rec["soc"].append(soc)
                rec["i"].append(i)
                rec["q_cells"].append(float(q[:self.nc].sum()))
                rec["v"].append(vv)
                next_rec += record_dt
            if mode == "power" and soc <= stop_soc:
                stop = "SoC floor"
                break
        out = {k: np.array(v_) for k, v_ in rec.items()}
        out["stop"] = stop
        out["derated_s"] = derated
        out["T_final"] = T
        out["soc_final"] = soc
        out["energy_balance"] = {"heat_in_J": e_in, "to_ambient_J": e_out, "stored_J": float(self.C @ T) - E0,
                                 "error": (e_in - e_out - (float(self.C @ T) - E0)) / max(abs(e_in), 1.0)}
        q_last = self.heat(out["i"][-1] if len(out["i"]) else 0.0, soc, T)[:self.nc]
        out["T_core_final"] = T[:self.nc] + q_last * tp.r_core_half_kw
        return out


def summarise(res: dict, model: Model, limits: dict) -> dict:
    Tc = res["T_cells"]
    hot = float(Tc.max())
    i_hot = int(np.unravel_index(Tc.argmax(), Tc.shape)[1])
    # core estimate: node + q x R_half; q at the max-current sample
    i_abs = np.abs(res["i"])
    q_cell_max = (i_abs.max() / LY.N_PARALLEL) ** 2 * 0.02
    core = hot + q_cell_max * model.tp.r_core_half_kw
    spread = float((Tc.max(1) - Tc.min(1)).max())
    pan = res["T_panels"]
    out = {"duration_s": float(res["t"][-1]), "stop": res["stop"], "soc_end": float(res["soc"][-1]),
           "cell_peak_c": round(hot, 2), "cell_core_peak_est_c": round(core, 2), "hottest_cell": i_hot,
           "hottest_cell_slab_group": [str(model.L.slab[i_hot]), int(model.L.group[i_hot])],
           "cell_spread_max_k": round(spread, 2), "cell_mean_end_c": round(float(Tc[-1].mean()), 2),
           "floor_peak_c": round(float(pan[:, 0].max()), 2), "hv_bay_peak_c": round(float(pan[:, -1].max()), 2),
           "i_rms_a": round(float(np.sqrt(np.mean(res["i"] ** 2))), 2), "i_peak_a": round(float(i_abs.max()), 1),
           "energy_balance_error": res["energy_balance"]["error"]}
    out["limits"] = {k: {"limit_c": v, "margin_k": round(v - (core if "surface" in k or "D5" in k else hot), 2)}
                     for k, v in limits.items()}
    return out
