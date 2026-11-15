"""Place catalogue parts relative to each other through their interfaces (used by the tests and close-ups).

Only the bought-part sub-assemblies whose interfaces are fully defined by the catalogue live here:
the front corner (fork + front wheel + tyre + disc + caliper) in the steer frame.
"""

from __future__ import annotations

import math

import numpy as np

from . import catalogue as C


def wheel_to_steer(rake_deg: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(R, t) so that p_steer = R @ p_wheel + t for front-wheel-frame points (wheel frame: vehicle axes at the
    axle; steer frame: z along the steer axis, tilted back by the rake)."""
    r = math.radians(C._load("catalogue.yaml")["nominal_rake_deg"] if rake_deg is None else rake_deg)
    # columns of R_ws (steer axes in vehicle coords): x_s = (cos r, 0, sin r), z_s = (-sin r, 0, cos r)
    R_vs = np.array([[math.cos(r), 0, -math.sin(r)], [0, 1, 0], [math.sin(r), 0, math.cos(r)]])
    return R_vs.T, C.point("front_fork", "axle")


def front_corner() -> list[tuple[str, object]]:
    """(part key, PartModel with shapes already moved into the steer frame)."""
    from . import occ
    from .build import build

    R, t = wheel_to_steer()
    out = [("front_fork", build("front_fork"))]
    for k in ("front_wheel", "front_tyre", "front_disc", "front_caliper"):
        m = build(k)
        for b in m.bodies:
            b.shape = occ.transform(b.shape, R, t)
        out.append((k, m))
    return out
