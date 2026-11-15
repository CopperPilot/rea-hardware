"""Drive cycles.

Indian Driving Cycle (IDC) for two-wheelers, CMVR Annexure-II, used by AIS-040 (Rev.1) for the range of
L-category (two-wheeler) electric vehicles. Table reproduced in AIS-039 (Rev.1) slides
(https://www.slideshare.net/slideshow/ais-039rev1/229368352): 19 modes, 108 s, max 42 km/h, max acceleration
0.65 m/s^2. The slide text has transcription slips (step 17 reads "42-47", cumulative 103); the values below
are the ones consistent with the printed accelerations and durations (42 -> 27 km/h at -0.46 m/s^2 over 9 s,
then 27 -> 14 in 7 s and 14 -> 0 in 7 s, total 108 s).

AIS-040 runs the IDC back-to-back until the vehicle cannot follow it; we end the run when the speed error
exceeds 3 km/h for more than 2 s (ASSUMED tolerance), or the BMS stops discharge.

The MIDC (modified IDC = ECE-15 urban x4 + EUDC) is the M1/N1 car cycle; it does not apply to a two-wheeler
and is not modelled. Two-wheelers above 50 cc-equivalent use WMTC for emissions, not for EV range.
"""

from __future__ import annotations

import numpy as np

# (cumulative time s, speed km/h) breakpoints; linear between them.
IDC_BREAKPOINTS = [
    (0, 0), (16, 0), (22, 14), (26, 22), (30, 13), (32, 13), (37, 23), (42, 31), (45, 25), (49, 25), (51, 21),
    (59, 34), (66, 42), (69, 37), (76, 37), (78, 34), (85, 42), (94, 27), (101, 14), (108, 0),
]
IDC_PERIOD_S = 108.0


def idc_speed(t: np.ndarray | float) -> np.ndarray:
    """IDC speed [m/s] at time t [s] (cycle repeats)."""
    bp = np.array(IDC_BREAKPOINTS, dtype=float)
    return np.interp(np.mod(t, IDC_PERIOD_S), bp[:, 0], bp[:, 1]) / 3.6


def idc_accel(t: float) -> float:
    """Piecewise-constant acceleration of the trace [m/s^2]."""
    bp = np.array(IDC_BREAKPOINTS, dtype=float)
    tm = float(np.mod(t, IDC_PERIOD_S))
    k = int(np.searchsorted(bp[:, 0], tm, side="right")) - 1
    k = min(max(k, 0), len(bp) - 2)
    return (bp[k + 1, 1] - bp[k, 1]) / 3.6 / (bp[k + 1, 0] - bp[k, 0])


def idc_distance_km() -> float:
    t = np.linspace(0, IDC_PERIOD_S, 108_001)
    return float(np.trapezoid(idc_speed(t), t) / 1000.0)


class EnduranceProfile:
    """Aggressive endurance lap: WOT 0 -> 70 km/h, hold, brake at 0.4 g to rest, short stop; until ~22 km.

    ASSUMED shape (DESIGN.md D5 says "about 22 km"; this is a worst-case thermal duty, not a track).
    """

    def __init__(self, v_top_kmh: float = 70.0, hold_s: float = 10.0, decel: float = 4.0, stop_s: float = 3.0,
                 distance_km: float = 22.0, wot_timeout_s: float = 40.0):
        self.v_top = v_top_kmh / 3.6
        self.hold_s = hold_s
        self.decel = decel
        self.stop_s = stop_s
        self.distance_m = distance_km * 1000.0
        self.wot_timeout = wot_timeout_s
        self.phase = "wot"
        self.t_phase = 0.0
        self.laps = 0
        self.done = False

    def command(self, v: float, x: float, dt: float) -> tuple[str, float]:
        """Return (mode, value): ('wot', 0), ('speed', v_ref) or ('decel', a)."""
        self.t_phase += dt
        if self.phase == "wot" and (v >= self.v_top - 0.05 or self.t_phase > self.wot_timeout):
            self.phase, self.t_phase = "hold", 0.0
        elif self.phase == "hold" and self.t_phase >= self.hold_s:
            self.phase, self.t_phase = "brake", 0.0
        elif self.phase == "brake" and v <= 0.05:
            self.phase, self.t_phase = "stop", 0.0
            self.laps += 1
            if x >= self.distance_m:
                self.done = True
        elif self.phase == "stop" and self.t_phase >= self.stop_s:
            self.phase, self.t_phase = "wot", 0.0
        if self.phase == "wot":
            return "wot", 0.0
        if self.phase == "hold":
            return "speed", self.v_top
        if self.phase == "brake":
            return "decel", self.decel
        return "speed", 0.0
