"""Powertrain, battery and thermal simulation for mushak-e-scooter (DESIGN.md phase 0).

Modules: cell (Molicel P45B 2-RC ECM), pack (16S14P, BMS, thermal, charger), motor (QS138-class PMSM),
drive (inverter + 10:1 gearbox), vehicle (longitudinal), cycles (IDC, endurance), sim (co-simulation),
events (D1/D5/D6/D11/D12 -> replay.h5 + metrics.json), dashboard (MP4).

Run everything:  python -m rea_hardware.vehicle.powertrain [--out DIR] [--events D6_range,...] [--no-video]
"""

from .events import EVENTS, efficiency_map  # noqa: F401
from .sim import Sim, SimConfig  # noqa: F401
