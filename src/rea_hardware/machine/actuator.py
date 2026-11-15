"""Bought-in actuator (motor + reduction + driver) as a torque-speed envelope on a DC bus.

Used by the robot for the RobStride joint actuators; usable by any machine that buys integrated actuators.

Envelope (all quantities at the output shaft):

    no-load speed   w0(V) = no_load_rpm * 2 pi / 60 * V / V_rated     (linear in bus voltage, at no load)
    torque limit    |tau| <= peak                                     for |w| <= knee_fraction * w0(V)
                    |tau| <= peak * (w0 - |w|) / (w0 - w_knee)        above the knee, 0 at w0  (motoring)
                    |tau| <= peak                                     when tau opposes w (braking / regen)

Vendors publish peak, rated and no-load speed only; the torque-speed curve itself is not published for the
RobStride parts (SPEC section 3: "torque-speed curves are not in the research"), so ``knee_fraction`` is an
inferred parameter (I) and is reported with every result that depends on it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

RPM = 2 * math.pi / 60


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
    peak_current_a: float | None = None
    rated_current_a: float | None = None
    phase_resistance_ohm: float | None = None  # None: not published -> copper loss not modelled
    knee_fraction: float = 0.5  # I: fraction of no-load speed up to which peak torque is available
    tags: dict = field(default_factory=dict)  # field -> C / P / I tag
    source: str = ""

    def no_load_speed(self, bus_v: float) -> float:
        """rad/s at the output, linear in bus voltage (I: no-load scaling, SPEC section 3)."""
        return self.no_load_rpm * RPM * bus_v / self.rated_voltage

    def torque_limit(self, omega: float, bus_v: float, tau_sign: float = 1.0) -> float:
        """Largest |tau| available at output speed ``omega`` when the torque has sign ``tau_sign``."""
        if tau_sign * omega < 0:  # torque opposes motion: braking, not limited by back-EMF
            return self.peak_torque
        w0 = self.no_load_speed(bus_v)
        wk = self.knee_fraction * w0
        w = abs(omega)
        if w <= wk:
            return self.peak_torque
        if w >= w0:
            return 0.0
        return self.peak_torque * (w0 - w) / (w0 - wk)

    def clamp(self, tau: float, omega: float, bus_v: float) -> float:
        lim = self.torque_limit(omega, bus_v, 1.0 if tau >= 0 else -1.0)
        return max(-lim, min(lim, tau))

    def phase_current(self, tau: float) -> float | None:
        """A rms for output torque ``tau`` (linear Kt, no saturation), if Kt is published."""
        return abs(tau) / self.kt_nm_per_arms if self.kt_nm_per_arms else None

    def capability(self, bus_v: float) -> dict:
        return {"actuator": self.name, "peak_nm": self.peak_torque, "rated_nm": self.rated_torque,
                "no_load_rad_s": round(self.no_load_speed(bus_v), 2), "bus_v": bus_v,
                "knee_fraction": self.knee_fraction}
