"""HDF5 replay access for the renderer (body poses as 4x4 matrices, channels, expressions)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import yaml


def quat_to_R(qw):
    w, x, y, z = qw
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


class Replay:
    def __init__(self, path):
        import h5py

        self.path = Path(path)
        with h5py.File(self.path, "r") as f:
            a = dict(f.attrs)
            self.event = str(a["event"])
            self.scene = json.loads(a["scene"])
            self.variant = json.loads(a.get("variant", "{}"))
            self.model = yaml.safe_load(a["model_yaml"])
            self.hp = {k: np.array(v) for k, v in json.loads(a["hardpoints"]).items()}
            self.com_ref = {k: np.array(v) for k, v in json.loads(a["com_ref"]).items()}
            self.rider = json.loads(a.get("rider", "{}"))
            self.t = f["time"][:]
            self.ch = {k: f["channels"][k][:] for k in f["channels"]}
            self.pos = {b: f["bodies"][b]["pos"][:] for b in f["bodies"]}
            self.quat = {b: f["bodies"][b]["quat"][:] for b in f["bodies"]}
        self.has_rider_body = "rider" in self.pos
        self.pillion = bool(self.variant.get("pillion"))

    @property
    def name(self):
        return self.path.parent.name

    def index(self, tt):
        return int(np.clip(np.searchsorted(self.t, tt), 0, len(self.t) - 1))

    def matrix(self, body, i):
        """Reference chassis coordinates -> world for ``body`` at sample i."""
        if body not in self.pos:
            body = "chassis"
        R = quat_to_R(self.quat[body][i])
        M = np.eye(4)
        M[:3, :3] = R
        M[:3, 3] = self.pos[body][i] - R @ self.com_ref[body]
        return M

    def value(self, expr, i=None):
        """Channel or expression ("speed*3.6", "deg(roll)") over the whole run, or at sample i."""
        env = dict(self.ch)
        env.update({"deg": np.degrees, "abs": np.abs, "sqrt": np.sqrt, "hypot": np.hypot, "pi": math.pi,
                    "g": 9.81})
        v = eval(expr, {"__builtins__": {}}, env)  # noqa: S307 (expressions come from the render config)
        v = np.asarray(v, float)
        if v.ndim == 0:
            v = np.full(len(self.t), float(v))
        return v if i is None else float(v[i])
