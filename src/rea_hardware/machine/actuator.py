"""Bought-in actuator (motor + reduction + driver) as a torque-speed envelope on a DC bus, with copper loss, bus
power and a winding temperature model.

Used by the robot for the RobStride joint actuators; usable by any machine that buys integrated actuators.

Envelope (all quantities at the output shaft):

    no-load speed   w0(V) = no_load_rpm * 2 pi / 60 * V / V_rated     (linear in bus voltage, at no load)
    torque limit    |tau| <= peak                                     for |w| <= knee_fraction * w0(V)
                    |tau| <= peak * (w0 - |w|) / (w0 - w_knee)        above the knee, 0 at w0  (motoring)
                    |tau| <= peak                                     when tau opposes w (braking / regen)
                    x derate(T): 1 below t_derate_c, falling linearly to 0 at the trip temperature t_trip_c

Vendors publish peak, rated and no-load speed only; the torque-speed curve itself is not published for the
RobStride parts (SPEC section 3: "torque-speed curves are not in the research"), so ``knee_fraction`` is an
inferred parameter (I) and is reported with every result that depends on it.

Electrical and thermal model (:class:`ElectroThermal`; numbers, bands and sources in the robot YAML):

    phase current   I(tau) [A rms] = tau / Kt                          up to the rated current I_r
                    tau = Kt I - k (I - I_r)^2                         above it; k puts the vendor peak torque at
                                                                       the vendor peak current (Kt saturation)
    copper loss     P_cu = 3 R_ph(T) I^2,  R_ph(T) = R_ph,25 (1 + 0.00393 (T - 25))
    drag loss       P_drag = tau_drag |w|                              (no-load current x Kt, I)
    bus power       P_bus = sum over motors of [ mech + P_cu + P_drag ] / eta_drv + standby,
                    mech = tau w / eta_gear when motoring, tau w * eta_gear when braking (regen)
    temperature     first order (the default; owner decision):  C dT/dt = P_cu + P_drag - (T - T_amb) / R_th,
                    C = tau_th / R_th, one node per actuator
                    two node (burst check): winding C_w -- R_wh -- housing C_h -- (R_th - R_wh) -- ambient, fitted to
                    the vendor's own overload table (cold start to the trip temperature)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

RPM = 2 * math.pi / 60
ALPHA_CU = 0.00393  # 1/K, copper resistance temperature coefficient


@dataclass
class ElectroThermal:
    """Electrical and thermal parameters of one actuator. ``*_band`` = (low, high) around the nominal value.
    ``tags`` / ``sources``: field -> SPEC tag (C / P / I / U) and where the number comes from."""

    r_phase_ohm: float  # per phase at 25 C
    r_phase_band: tuple[float, float] = (0.0, 0.0)
    kt_peak_fraction: float = 1.0  # torque per amp at peak current / linear Kt
    no_load_current_arms: float = 0.0
    rth_k_per_w: float = 2.5  # winding to ambient, single node
    rth_band: tuple[float, float] = (0.0, 0.0)
    tau_th_s: float = 300.0
    tau_th_band: tuple[float, float] = (0.0, 0.0)
    r_wh_k_per_w: float = 0.3  # two-node: winding -> housing
    c_winding_j_per_k: float = 60.0
    c_housing_j_per_k: float = 500.0
    t_trip_c: float = 145.0  # vendor over-temperature fault
    t_derate_c: float = 120.0  # start of the derating ramp (Prop: the vendor publishes none)
    t_ambient_c: float = 30.0  # inside the robot (Prop)
    standby_w: float = 1.0
    gear_efficiency: float = 0.92
    driver_efficiency: float = 0.97
    overload_s: dict = field(default_factory=dict)  # vendor overload table: torque N m -> seconds to trip (cold)
    tags: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)

    @property
    def c_lumped_j_per_k(self) -> float:
        return self.tau_th_s / self.rth_k_per_w


@dataclass
class ActuatorSpec:
    name: str
    peak_torque: float  # N m, vendor dynamic peak
    rated_torque: float  # N m, vendor rated (on the vendor's heatsink plate); nominal of the range
    no_load_rpm: float  # at rated_voltage
    rated_voltage: float  # V
    mass_kg: float  # nominal
    mass_range_kg: tuple[float, float] = (0.0, 0.0)
    rated_torque_range: tuple[float, float] = (0.0, 0.0)
    diameter_mm: float = 0.0
    length_mm: float = 0.0
    gear_ratio: float = 1.0
    kt_nm_per_arms: float | None = None  # output-side torque constant, if published
    peak_current_a: float | None = None  # vendor figure (RobStride: amplitude, A pk)
    rated_current_a: float | None = None  # vendor figure (A pk)
    phase_resistance_ohm: float | None = None  # per phase at 25 C; None: not known -> copper loss not modelled
    knee_fraction: float = 0.5  # I: fraction of no-load speed up to which peak torque is available
    tags: dict = field(default_factory=dict)  # field -> C / P / I tag
    source: str = ""
    thermal: ElectroThermal | None = None
    current_is_amplitude: bool = True  # vendor currents are amplitudes (RobStride manuals: "Apk")

    def no_load_speed(self, bus_v: float) -> float:
        """rad/s at the output, linear in bus voltage (I: no-load scaling, SPEC section 3)."""
        return self.no_load_rpm * RPM * bus_v / self.rated_voltage

    def torque_limit(self, omega: float, bus_v: float, tau_sign: float = 1.0, temp_c: float | None = None) -> float:
        """Largest |tau| available at output speed ``omega`` when the torque has sign ``tau_sign``."""
        der = self.derate(temp_c)
        if tau_sign * omega < 0:  # torque opposes motion: braking, not limited by back-EMF
            return self.peak_torque * der
        w0 = self.no_load_speed(bus_v)
        wk = self.knee_fraction * w0
        w = abs(omega)
        if w <= wk:
            return self.peak_torque * der
        if w >= w0:
            return 0.0
        return self.peak_torque * (w0 - w) / (w0 - wk) * der

    def derate(self, temp_c: float | None) -> float:
        th = self.thermal
        if temp_c is None or th is None:
            return 1.0
        return float(np.clip((th.t_trip_c - temp_c) / max(th.t_trip_c - th.t_derate_c, 1e-6), 0.0, 1.0))

    def clamp(self, tau: float, omega: float, bus_v: float) -> float:
        lim = self.torque_limit(omega, bus_v, 1.0 if tau >= 0 else -1.0)
        return max(-lim, min(lim, tau))

    # ------------------------------------------------------------------ electrical
    def current_rms(self, which: str) -> float | None:
        v = self.peak_current_a if which == "peak" else self.rated_current_a
        if v is None:
            return None
        return v / math.sqrt(2) if self.current_is_amplitude else v

    def phase_current(self, tau: float) -> float | None:
        """A rms phase current for output torque ``tau``, with the Kt saturation above rated current (if the
        electro-thermal data exist; else linear Kt). None when Kt is not published."""
        if not self.kt_nm_per_arms:
            return None
        return float(phase_current_rms(abs(tau), *self._kt_curve()))

    def _kt_curve(self) -> tuple[float, float, float]:
        """(Kt, I_r, k) of tau = Kt I - k (I - I_r)^2 above I_r (A rms)."""
        kt = float(self.kt_nm_per_arms or 0.0)
        th, ip, ir = self.thermal, self.current_rms("peak"), self.current_rms("rated")
        if th is None or ip is None or ir is None or th.kt_peak_fraction >= 1.0 or ip <= ir:
            return kt, math.inf, 0.0
        # tau(I_p) = frac * Kt * I_p  ->  k = Kt I_p (1 - frac) / (I_p - I_r)^2
        k = kt * ip * (1 - th.kt_peak_fraction) / (ip - ir) ** 2
        return kt, ir, k

    def capability(self, bus_v: float) -> dict:
        return {"actuator": self.name, "peak_nm": self.peak_torque, "rated_nm": self.rated_torque,
                "no_load_rad_s": round(self.no_load_speed(bus_v), 2), "bus_v": bus_v,
                "knee_fraction": self.knee_fraction}


def phase_current_rms(tau, kt, i_r, k):
    """Inverse of tau = Kt I (I <= I_r), tau = Kt I - k (I - I_r)^2 (I > I_r); vectorised. Beyond the curve's
    maximum (I = I_r + Kt / 2k) the current is extrapolated linearly at the slope it has there."""
    tau = np.abs(np.asarray(tau, float))
    kt = np.asarray(kt, float)
    i_lin = tau / np.where(kt > 0, kt, np.nan)
    k = np.asarray(k, float)
    i_r = np.asarray(i_r, float)
    with np.errstate(invalid="ignore", divide="ignore"):
        # k u^2 - Kt u + (tau - Kt I_r) = 0 with u = I - I_r >= 0 -> smaller root
        c = tau - kt * i_r
        disc = kt * kt - 4 * k * c
        u = np.where(k > 0, (kt - np.sqrt(np.maximum(disc, 0.0))) / (2 * np.where(k > 0, k, 1.0)), c / kt)
        i_sat = i_r + u
        # past the vertex (disc < 0): continue at a steep slope
        u_max = kt / (2 * np.where(k > 0, k, 1.0))
        tau_max = kt * (i_r + u_max) - k * u_max ** 2
        i_sat = np.where(disc < 0, i_r + u_max + (tau - tau_max) / (0.05 * kt), i_sat)
    return np.where(np.isfinite(i_r) & (tau > kt * i_r), i_sat, i_lin)


class MotorBank:
    """Vectorised electro-thermal state of a set of actuators (one entry per motor), stepped with the simulation.

    ``step(tau, w, dt)`` integrates the temperatures; ``power(tau, w, V)`` gives currents, losses and bus power.
    Motors without electro-thermal data (``thermal is None``) contribute mechanical power only and keep ambient
    temperature."""

    def __init__(self, specs: list[ActuatorSpec], model: str = "first_order", band: str = "nom"):
        self.specs = specs
        self.model = model
        n = len(specs)
        th = [s.thermal for s in specs]
        has = np.array([t is not None for t in th])
        self.has = has

        def arr(f, default=0.0):
            return np.array([f(t) if t is not None else default for t in th], float)

        def pick(nom, bnd, hi_is_worse=True):
            if band == "nom":
                return nom
            lo, hi = bnd
            worse = hi if hi_is_worse else lo
            better = lo if hi_is_worse else hi
            v = worse if band == "worst" else better
            return v if v else nom

        self.r25 = arr(lambda t: pick(t.r_phase_ohm, t.r_phase_band))
        self.rth = arr(lambda t: pick(t.rth_k_per_w, t.rth_band), 1.0)
        tau = arr(lambda t: pick(t.tau_th_s, t.tau_th_band, hi_is_worse=False), 1.0)
        self.c = tau / self.rth
        self.r_wh = arr(lambda t: t.r_wh_k_per_w, 1.0)
        self.c_w = arr(lambda t: t.c_winding_j_per_k, 1.0)
        self.c_h = arr(lambda t: t.c_housing_j_per_k, 1.0)
        self.t_amb = arr(lambda t: t.t_ambient_c, 30.0)
        self.t_trip = arr(lambda t: t.t_trip_c, 1e9)
        self.t_derate = arr(lambda t: t.t_derate_c, 1e9)
        self.standby = arr(lambda t: t.standby_w)
        self.eta_g = arr(lambda t: t.gear_efficiency, 1.0)
        self.eta_d = arr(lambda t: t.driver_efficiency, 1.0)
        self.i_nl = arr(lambda t: t.no_load_current_arms)
        curves = [s._kt_curve() if s.kt_nm_per_arms else (np.nan, math.inf, 0.0) for s in specs]
        self.kt = np.array([c[0] for c in curves], float)
        self.i_r = np.array([c[1] for c in curves], float)
        self.k = np.array([c[2] for c in curves], float)
        self.tau_drag = np.where(np.isfinite(self.kt), self.i_nl * np.nan_to_num(self.kt), 0.0)
        self.temp = self.t_amb.copy()  # first-order node (or the winding node of the two-node model)
        self.temp_h = self.t_amb.copy()  # housing node (two-node model)
        self.n = n

    def reset(self, temp_c: float | np.ndarray | None = None):
        self.temp = self.t_amb.copy() if temp_c is None else np.broadcast_to(np.asarray(temp_c, float), (self.n,)).copy()
        self.temp_h = self.temp.copy()

    def derate(self) -> np.ndarray:
        return np.clip((self.t_trip - self.temp) / np.maximum(self.t_trip - self.t_derate, 1e-6), 0.0, 1.0)

    def current(self, tau: np.ndarray) -> np.ndarray:
        return phase_current_rms(tau, self.kt, self.i_r, self.k)

    def losses(self, tau: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(phase current A rms, copper loss W, drag loss W) per motor at the present temperature."""
        i = np.nan_to_num(self.current(tau))
        r = self.r25 * (1 + ALPHA_CU * (self.temp - 25.0))
        p_cu = np.where(self.has, 3.0 * r * i * i, 0.0)
        p_drag = self.tau_drag * np.abs(w)
        return i, p_cu, p_drag

    def power(self, tau: np.ndarray, w: np.ndarray, bus_v: float) -> dict:
        i, p_cu, p_drag = self.losses(tau, w)
        mech = tau * w
        mech_in = np.where(mech >= 0, mech / self.eta_g, mech * self.eta_g)
        p_motor = mech_in + p_cu + p_drag
        p_elec = np.where(p_motor >= 0, p_motor / self.eta_d, p_motor * self.eta_d) + self.standby
        p_bus = float(p_elec.sum())
        return {"current": i, "p_cu": p_cu, "p_drag": p_drag, "p_mech": mech, "p_motor": p_elec,
                "bus_power": p_bus, "bus_current": p_bus / bus_v}

    def step(self, tau: np.ndarray, w: np.ndarray, dt: float) -> None:
        _, p_cu, p_drag = self.losses(tau, w)
        q = p_cu + p_drag
        if self.model == "two_node":
            r_ha = np.maximum(self.rth - self.r_wh, 1e-3)
            q_wh = (self.temp - self.temp_h) / self.r_wh
            self.temp = self.temp + dt * (q - q_wh) / self.c_w
            self.temp_h = self.temp_h + dt * (q_wh - (self.temp_h - self.t_amb) / r_ha) / self.c_h
        else:
            self.temp = self.temp + dt * (q - (self.temp - self.t_amb) / self.rth) / self.c
        self.temp = np.where(self.has, self.temp, self.t_amb)


def time_to_trip(spec: ActuatorSpec, tau: float, w: float = 0.0, model: str = "two_node", band: str = "nom",
                 t_start_c: float = 25.0, dt: float = 0.05, t_max: float = 3600.0) -> float:
    """Seconds from ``t_start_c`` until the winding reaches the trip temperature at constant torque and speed
    (inf if it never does within ``t_max``). Used to check the thermal model against the vendor overload table."""
    bank = MotorBank([spec], model=model, band=band)
    bank.t_amb[:] = t_start_c
    bank.reset(t_start_c)
    t = 0.0
    tau_a, w_a = np.array([tau]), np.array([w])
    while t < t_max:
        bank.step(tau_a, w_a, dt)
        t += dt
        if bank.temp[0] >= bank.t_trip[0]:
            return t
    return math.inf
