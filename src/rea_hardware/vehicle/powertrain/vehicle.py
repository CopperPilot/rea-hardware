"""Longitudinal vehicle model for phase 0 (point mass + reflected rotating inertia, no tyre slip).

Sources:
  [DES]  docs/vehicle/DESIGN.md section 3: kerb 129 kg, 75 kg rider, GVW ~280 kg, 100/90-12 rear tyre.
  [COS]  V. Cossalter, "Motorcycle Dynamics", 2nd ed. (2006), section 1.x rolling resistance:
         f = 0.0085 + 0.018/p + 1.59e-6 v^2/p  (p tyre pressure in bar, v in km/h).
  Aero CdA is ASSUMED 0.65 m^2: an upright rider on a step-through scooter (Cd ~0.9-1.0 on ~0.65-0.7 m^2
  frontal area; Cossalter gives Cd*A ~0.6-0.7 m^2 for touring/upright machines). Replace with CFD or a
  coast-down fit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

G = 9.81


def tyre_radius_m(width_mm: float, aspect_pct: float, rim_in: float) -> float:
    return (rim_in * 25.4 + 2 * width_mm * aspect_pct / 100.0) / 2000.0


@dataclass(frozen=True)
class VehicleParams:
    m_kerb_kg: float = 132.43  # [DES] rev-7 mass budget with CHS 76.3 x 2.3 floor_loop (132.43 kg)
    m_rider_kg: float = 75.0  # [DES]
    m_pillion_kg: float = 76.0  # [DES] GVW about 280 kg
    two_up: bool = False
    r_rear_unloaded_m: float = tyre_radius_m(100, 90, 12)  # 0.2424 m
    r_front_unloaded_m: float = tyre_radius_m(90, 90, 14)  # 0.2588 m
    rolling_radius_factor: float = 0.97  # ASSUMED effective rolling radius / unloaded radius
    cda_m2: float = 0.65  # ASSUMED (see module doc)
    tyre_pressure_bar: float = 2.25  # ASSUMED, scooter rear tyre ~32 psi
    j_front_wheel: float = 0.09  # kg m^2 wheel + tyre + disc, ASSUMED
    j_rear_wheel: float = 0.12  # kg m^2 wheel + tyre + drum + hub, ASSUMED
    regen_fade_kmh: tuple = (3.0, 8.0)  # regen ramps in between these speeds, ASSUMED
    regen_motor_torque_max_nm: float = 8.0  # ASSUMED regen strength (50 % of peak motoring torque)

    @property
    def mass(self) -> float:
        return self.m_kerb_kg + self.m_rider_kg + (self.m_pillion_kg if self.two_up else 0.0)

    @property
    def r_rear(self) -> float:
        return self.r_rear_unloaded_m * self.rolling_radius_factor

    @property
    def r_front(self) -> float:
        return self.r_front_unloaded_m * self.rolling_radius_factor


def air_density(t_c: float, p_pa: float = 101_325.0) -> float:
    return p_pa / (287.05 * (t_c + 273.15))


def rolling_coeff(p: VehicleParams, v: float) -> float:
    """[COS] rolling resistance coefficient at speed v [m/s]."""
    kmh = abs(v) * 3.6
    return 0.0085 + 0.018 / p.tyre_pressure_bar + 1.59e-6 * kmh * kmh / p.tyre_pressure_bar


def effective_mass(p: VehicleParams, j_motor: float, j_inter: float, ratio: float, ratio1: float) -> float:
    rr = p.r_rear
    return (p.mass + p.j_front_wheel / p.r_front ** 2 + p.j_rear_wheel / rr ** 2
            + j_motor * (ratio / rr) ** 2 + j_inter * (ratio / ratio1 / rr) ** 2)


def resist_forces(p: VehicleParams, v: float, t_amb_c: float, grade_rad: float = 0.0) -> tuple[float, float, float]:
    """(rolling, aero, grade) forces [N], positive opposing forward motion (grade positive uphill)."""
    m = p.mass
    f_roll = rolling_coeff(p, v) * m * G * math.cos(grade_rad)
    f_aero = 0.5 * air_density(t_amb_c) * p.cda_m2 * v * abs(v)
    f_grade = m * G * math.sin(grade_rad)
    return f_roll, f_aero, f_grade
