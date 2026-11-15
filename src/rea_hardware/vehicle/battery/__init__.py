"""mushak-e-scooter traction battery: 16S14P Molicel P45B pack in the phase-1 frame floor bay (DESIGN.md phase 1).

    layout.py      cell placement (3 slabs of horizontal cells = 3 FS accumulator segments), holders, busbar and
                   fuse-tab plan, BMS / AIR / fuse / precharge / MSD / HV-connector envelopes, IP67 enclosure,
                   rubber mounts, clearance checks against the real phase-1 frame tubes and gusset plates
    components.py  bought electrical parts with their datasheet sources
    resistance.py  cell-to-terminal resistance budget
    thermal.py     per-cell thermal network (224 cells + busbars + enclosure + air), driven by the powertrain
                   co-simulation's battery power
    cad.py         OCP geometry (rea_hardware.vehicle.parts.occ): STEP / GLB / STL, mass properties
    render.py      exploded-view and thermal-map videos (pyvista + ffmpeg)

    python -m rea_hardware.vehicle.battery [--out DIR] [--no-video]

Units: mm, kg, vehicle axes (x forward from the rear contact patch, y left, z up, ground z = 0).
"""
