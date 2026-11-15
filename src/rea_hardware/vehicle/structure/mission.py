"""Phase-1 fatigue mission and road-load channels for the frame (DESIGN.md section 11, owner decision 10 Nov).

Mission per km: 70 % solo / 30 % 2-up; ISO 8608 class C road; 2 IRC:99 speed humps; 1 pothole (100 mm deep x
500 mm long); stops and launches. Tyre vertical stiffness has a +-25 % uncertainty band; every result is computed
at the nominal value and at the band corners.

Road -> loads:
1. Road elevation: ISO 8608 random profile (fatigue.iso8608_profile) or a discrete event profile.
2. Rigid-ring tyre envelope: the effective road height under the hub is max_s [z(x + s) + sqrt(R^2 - s^2) - R] over
   the contact window. It also gives the contact angle phi (the point that is touched, seen from the hub), so an
   edge strike produces a longitudinal force Fx = -Fz tan(phi) on the hub: that force does not pass through the
   suspension spring (fork bending / swingarm pivot) and goes straight into the frame.
3. Quarter car per axle with the dynamics parameter set (spring + preload with top-out, two-rate damper with a
   blow-off knee, progressive bump rubber, metal hard stop), radial tyre with lift-off and rim strike (tyre crushed
   to the rim flange).
4. Frame-input channels per axle: dFs = suspension force on the sprung mass minus its static value (what the
   spring / damper / stops push into the frame), and Fx (edge-strike longitudinal force at the hub).

Channels are applied to the beam model as unit contact-patch loads (inertia relief), see joints.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import beam as B
from . import fatigue as FT
from . import frame as FR

G = B.G0


# ----------------------------------------------------------------------------------------- mission definition
@dataclass
class Mission:
    description: str = ("Per km: 70 % solo / 30 % 2-up; ISO 8608 class C road at a speed mix; 2 IRC:99 speed humps; "
                        "1 pothole 100 mm deep x 500 mm long; 4 stop / launch cycles")
    configs: dict = field(default_factory=lambda: {"solo": 0.70, "2up": 0.30})
    road_class: str = "C"
    road_speeds: tuple = ((25.0, 0.30), (40.0, 0.40), (55.0, 0.30))  # (km/h, share of the km)
    humps_per_km: float = 2.0
    hump_speeds: tuple = (15.0, 20.0, 25.0)  # equal shares; IRC:99 humps are designed for a 25 km/h crossing
    potholes_per_km: float = 1.0
    pothole_speeds: tuple = (20.0, 30.0, 40.0)  # equal shares (the D8 test speeds)
    pothole_depth: float = 0.100
    pothole_length: float = 0.500
    stops_per_km: float = 4.0
    braking_g: float = 0.5
    launch_motor_Nm: float = 16.0  # reference motor; strength cases use the 22.5 Nm rating
    realisations: int = 2
    tyre_band: float = 0.25  # +-25 % vertical stiffness
    D_allow_iiw: float = 0.5  # IIW 2016 recommended Miner sum (variable amplitude)
    D_allow_dnv: float = 1.0  # DNV-RP-C203 (with its m = 5 tail below the knee)
    dt: float = 1 / 2000.0

    def as_dict(self):
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


# ----------------------------------------------------------------------------------------- profiles
def pothole_profile(dx=0.01, length=0.5, depth=0.10, run=8.0, edge=0.01):
    """Pothole with near-square edges (10 mm round-over), centred in a flat run."""
    x = np.arange(0, run, dx)
    s = np.abs(x - run / 2)
    z = -depth * np.clip((length / 2 - s) / edge, 0, 1)
    return x, z


def ring_envelope(z: np.ndarray, dx: float, R: float):
    """Rigid-ring envelope of the road under a wheel of radius R: effective height and contact angle (rad,
    + = contact point ahead of the hub)."""
    half = int(np.ceil(0.9 * R / dx))
    s = np.arange(-half, half + 1) * dx
    drop = np.sqrt(np.maximum(R * R - s * s, 0.0)) - R
    n = len(z)
    zp = np.r_[np.full(half, z[0]), z, np.full(half, z[-1])]
    # sliding window: rows = position, cols = offset
    idx = np.arange(n)[:, None] + np.arange(2 * half + 1)[None, :]
    cand = zp[idx] + drop[None, :]
    k = cand.argmax(1)
    zeff = cand[np.arange(n), k]
    phi = np.arcsin(np.clip(s[k] / R, -1, 1))
    # flat road: many equal maxima -> argmax picks the first; force phi = 0 where the hub point itself is active
    flat = np.isclose(zeff, z, atol=1e-9)
    phi = np.where(flat, 0.0, phi)
    return zeff, phi


# ----------------------------------------------------------------------------------------- quarter car
@dataclass
class AxleParams:
    ms: float  # sprung mass share (kg)
    mu: float  # unsprung mass (kg)
    k: float  # wheel rate (N/m, vertical at the wheel)
    preload: float  # N at the wheel (spring force at top-out)
    c_bump: float
    c_reb: float
    v_knee: float
    knee_ratio: float
    travel: float  # m, vertical at the wheel
    bs_gap: float  # bump rubber engages this far before full travel (m)
    bs_k1: float
    bs_k2: float
    topout_k: float
    hard_k: float
    kt: float  # tyre radial stiffness (N/m)
    ct: float
    tyre_defl_max: float  # rim strike (m)
    rim_k: float
    R: float  # tyre radius (m)
    k2: float = 0.0  # progressive spring: + k2 x^2 (N/m^2) on top of k x

    def static(self):
        """Static suspension compression from top-out (m) and spring force at that position."""
        W = self.ms * G
        if W <= self.preload:
            return 0.0
        if self.k2 > 0:  # progressive: preload + k x + k2 x^2 = W
            return (-self.k + np.sqrt(self.k * self.k + 4 * self.k2 * (W - self.preload))) / (2 * self.k2)
        return (W - self.preload) / self.k


def axle_params(veh: FR.Vehicle, axle: str, kt: float, preload_extra: float = 0.0,
                rate_extra: float = 0.0) -> AxleParams:
    spec = veh.spec
    mp = FR.mass_properties(veh)
    sp = spec["suspension"]
    eps = np.radians(spec["geometry"]["rake_deg"])
    fat = spec.get("fatigue", {})
    q = sp["quarter_car"][axle]
    if axle == "front":
        mu = float(fat.get("unsprung_front_kg", 10.0))
        W = mp["Wf"]
        ce = np.cos(eps)  # fork axis -> vertical at the wheel: rates and damping scale with cos^2
        k, pre = q["rate"] * ce**2, q["preload"] * ce
        cb, cr = q["c_bump"] * ce**2, q["c_rebound"] * ce**2
        travel = sp["front_travel"] * 1e-3 * ce
        gap = q["bumpstop_gap"] * ce
        bk1, bk2 = q["bumpstop_k"][0] * ce**2, q["bumpstop_k"][1] * ce**3
        R = spec["geometry"]["front_tyre_radius"] * 1e-3
    else:
        mu = float(fat.get("unsprung_rear_kg", 12.0))
        W = mp["Wr"]
        k, pre = q["rate"], q["preload"]
        cb, cr = q["c_bump"], q["c_rebound"]
        travel = sp["rear_travel"] * 1e-3
        gap = q["bumpstop_gap"]
        bk1, bk2 = q["bumpstop_k"]
        R = spec["geometry"]["rear_tyre_radius"] * 1e-3
    ty = spec["tyres"][axle]
    k2 = float(q.get("rate2", 0.0)) if axle == "rear" else 0.0
    return AxleParams(ms=W / G - mu, mu=mu, k=k + rate_extra, preload=pre + preload_extra, c_bump=cb, c_reb=cr,
                      v_knee=q["v_knee"], knee_ratio=q["knee_ratio"], travel=travel, bs_gap=gap,
                      bs_k1=bk1, bs_k2=bk2, topout_k=sp["quarter_car"]["topout_k"],
                      hard_k=sp["quarter_car"]["hardstop_k"], kt=kt, ct=ty.get("ct", 150.0),
                      tyre_defl_max=ty["rim_strike_mm"] * 1e-3, rim_k=ty["rim_k"], R=R, k2=k2)


def _susp_force(p: AxleParams, x: float, v: float) -> float:
    """Force on the sprung mass (up +) at compression x from top-out (m) and compression rate v (m/s)."""
    if x >= 0:
        F = p.preload + p.k * x + p.k2 * x * x
    else:  # extended past top-out: top-out stop
        F = p.topout_k * x
    room = p.travel - p.bs_gap
    if x > room:
        d = x - room
        F += p.bs_k1 * d + p.bs_k2 * d * d
    if x > p.travel:
        F += p.hard_k * (x - p.travel)
    c = p.c_bump if v > 0 else p.c_reb
    av = abs(v)
    Fd = c * av if av < p.v_knee else c * (p.v_knee + p.knee_ratio * (av - p.v_knee))
    return F + (Fd if v > 0 else -Fd)


def quarter_car(zr: np.ndarray, dt: float, p: AxleParams):
    """Semi-implicit Euler; returns (Fs, Ft, x) histories: suspension force on the sprung mass, tyre force,
    suspension compression from top-out. Starts at static equilibrium."""
    n = len(zr)
    x0 = p.static()
    Fs0 = p.ms * G
    defl0 = (p.ms + p.mu) * G / p.kt
    zs, zu = x0, 0.0  # sprung / unsprung displacement (sprung measured so that compression = zs - ... )
    # positions: unsprung zu, sprung zs (absolute, static = 0 for both); compression x = x0 + zu - zs
    zs = 0.0
    vs = vu = 0.0
    Fs_h = np.empty(n)
    Ft_h = np.empty(n)
    x_h = np.empty(n)
    ms, mu, kt, ct = p.ms, p.mu, p.kt, p.ct
    dmax, rim_k = p.tyre_defl_max, p.rim_k
    for i in range(n):
        x = x0 + zu - zs
        v = vu - vs
        Fs = _susp_force(p, x, v)
        d = defl0 + zr[i] - zu  # tyre deflection
        if d > 0:
            Ft = kt * d + ct * (-vu)
            if d > dmax:
                Ft += rim_k * (d - dmax)
            if Ft < 0:
                Ft = 0.0
        else:
            Ft = 0.0
        au = (Ft - Fs) / mu - G
        as_ = Fs / ms - G
        vu += au * dt
        vs += as_ * dt
        zu += vu * dt
        zs += vs * dt
        Fs_h[i] = Fs - Fs0
        Ft_h[i] = Ft
        x_h[i] = x
    return Fs_h, Ft_h, x_h


# ----------------------------------------------------------------------------------------- events -> channels
def run_profile(x: np.ndarray, z: np.ndarray, v_kmh: float, pf: AxleParams, pr: AxleParams, wheelbase: float,
                dt: float):
    """Front and rear channels for one road piece: dict with Fs/Fx/Ft/x per axle (time histories)."""
    v = v_kmh / 3.6
    dx = x[1] - x[0]
    pad = int(np.ceil(wheelbase / dx)) + 100
    z = np.r_[np.zeros(100), z, np.zeros(pad)]
    xs = np.arange(len(z)) * dx
    t = np.arange(0, xs[-1] / v, dt)
    out = {}
    for axle, p, lag in (("front", pf, 0.0), ("rear", pr, wheelbase)):
        ze, ph = ring_envelope(z, dx, p.R)
        zi = np.interp(v * t - lag, xs, ze, left=0.0)
        phi = np.interp(v * t - lag, xs, ph, left=0.0)
        Fs, Ft, xx = quarter_car(zi, dt, p)
        # contact force is normal to the touched surface: Fx = -Ft tan(phi) (rearward for an edge ahead of the hub)
        Fx = -Ft * np.tan(np.clip(phi, -1.2, 1.2))
        out[axle] = {"Fs": Fs, "Ft": Ft, "Fx": Fx, "x": xx}
    out["t"] = t
    return out


def mission_pieces(spec: dict, mission: Mission, seed: int = 0):
    """Road pieces for one km: (label, weight per km, x, z, speed). Road segments are length-weighted by 1."""
    rng = np.random.default_rng(seed)
    out = []
    for v, share in mission.road_speeds:
        L = 1000.0 * share
        x, z = FT.iso8608_profile(L, mission.road_class, dx=0.01, seed=int(rng.integers(1 << 30)))
        out.append((f"road_{mission.road_class}_{v:.0f}", 1.0, x, z, v))
    x, z = FT.hump_profile(dx=0.01)
    for v in mission.hump_speeds:
        out.append((f"hump_{v:.0f}", mission.humps_per_km / len(mission.hump_speeds), x, z, v))
    x, z = pothole_profile(dx=0.01, length=mission.pothole_length, depth=mission.pothole_depth)
    for v in mission.pothole_speeds:
        out.append((f"pothole_{v:.0f}", mission.potholes_per_km / len(mission.pothole_speeds), x, z, v))
    return out


def tyre_rates(spec: dict, config: str) -> dict:
    ty = spec["tyres"]
    return {a: float(ty[a]["k_2up" if config == "2up" else "k_solo"]) for a in ("front", "rear")}


def axle_set(veh: FR.Vehicle, config: str, scale_front: float = 1.0, scale_rear: float = 1.0):
    kt = tyre_rates(veh.spec, config)
    extra = float(veh.spec["suspension"]["quarter_car"]["rear"].get("preload_2up_extra", 0.0)) if config == "2up" else 0.0
    pf = axle_params(veh, "front", kt["front"] * scale_front)
    rx = float(veh.spec["suspension"]["quarter_car"]["rear"].get("rate_2up_extra", 0.0)) if config == "2up" else 0.0
    pr = axle_params(veh, "rear", kt["rear"] * scale_rear, preload_extra=extra, rate_extra=rx)
    return pf, pr


def peak_events(veh: FR.Vehicle, config: str, mission: Mission, speeds=(20.0, 30.0, 40.0), scales=(0.75, 1.0, 1.25)):
    """D8 pothole and D7 hump peak frame inputs across the tyre band. Returns rows with the peak suspension force,
    peak |Fx| and tyre force, and travel used, per axle / speed / tyre scale."""
    rows = []
    L = veh.spec["geometry"]["wheelbase"] * 1e-3
    xp, zp = pothole_profile(dx=0.005, length=mission.pothole_length, depth=mission.pothole_depth)
    xh, zh = FT.hump_profile(dx=0.005)
    for ev, (x, z), sp in (("pothole", (xp, zp), speeds), ("hump", (xh, zh), (10.0, 20.0, 30.0, 40.0))):
        for v in sp:
            for s in scales:
                pf, pr = axle_set(veh, config, s, s)
                r = run_profile(x, z, v, pf, pr, L, mission.dt)
                for axle, p in (("front", pf), ("rear", pr)):
                    h = r[axle]
                    W = (p.ms + p.mu) * G
                    k = int(np.argmax(h["Fs"]))
                    j = int(np.argmax(np.abs(h["Fx"])))
                    rows.append({"event": ev, "config": config, "speed_kmh": v, "tyre_scale": s, "axle": axle,
                                 "static_N": W, "Fs_peak_N": float(h["Fs"][k] + p.ms * G),
                                 "Fx_at_Fs_peak_N": float(h["Fx"][k]), "Ft_at_Fs_peak_N": float(h["Ft"][k]),
                                 "Fx_peak_N": float(h["Fx"][j]), "Ft_at_Fx_peak_N": float(h["Ft"][j]),
                                 "Fs_at_Fx_peak_N": float(h["Fs"][j] + p.ms * G),
                                 "Ft_peak_N": float(h["Ft"].max()), "travel_used": float(h["x"].max() / p.travel),
                                 "bottomed": bool(h["x"].max() > p.travel - 1e-4),
                                 "rim_strike": bool(h["Ft"].max() > p.kt * p.tyre_defl_max)})
    return rows
