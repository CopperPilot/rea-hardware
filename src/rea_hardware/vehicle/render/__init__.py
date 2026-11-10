"""HDF5 replay -> 1080p MP4 in the BikeSim / CarSim animator style, with Adams-style explanatory overlays.

    python -m rea_hardware.vehicle.render RUN_DIR [--set phase1] [--config my.yaml] [--events ...]

* ``config``       RenderConfig dataclasses (YAML in / out) and per-event presets
* ``engine``       pyvista PBR renderer: HDR sky (CC0 Poly Haven, see $REA_ASSETS/LICENSES.md), sun shadows,
                   filmic tone mapping, mirrored reflections on studio / wet floors, ghosts, overlays, HUD, ffmpeg
* ``scene``        Indian road with markings and kerbs, IRC:99 hump, pothole, FS skidpad, studio grid
* ``vehicle_geom`` frame (structure export or rough_frame.yaml tubes), parts catalogue or stand-ins, panels
* ``dummy``        articulated 50th-percentile crash-test dummy (rider, pillion), posed from the replay
* ``telemetry``    matplotlib panel (blitted): plots with ghost bands, suspension bars, sensor readouts
* ``quality``      visual quality gate: machine checks + the critic's checklist (``*.quality.md`` per video)
* ``hooks``        data hooks for frame stress / strain / fatigue / temperature colouring and harness glow

Body poses in a replay are CoM position + quaternion; geometry drawn in reference chassis coordinates maps to the
world as X_world = r_b + R_b (X_ref - com_ref_b).
"""

from .config import RenderConfig, preset  # noqa: F401
from .engine import montage, render_replay  # noqa: F401
