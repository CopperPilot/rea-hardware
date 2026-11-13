"""Road surfaces.

Flat road everywhere, plus 2D features (humps, potholes) that vary along global x and are uniform across y.
A tyre does not follow a sharp road profile point by point: it envelops it.  We use the tandem-cam enveloping
model of Schmeitz (2004, PhD thesis TU Delft; Pacejka 2012 "Tire and Vehicle Dynamics" 3rd ed. sec. 10.2): two
elliptical cams of half-length a_e, height b_e and exponent c_e, a distance l_s apart, slide over the raw profile;
their mean height is the effective road height w and their height difference / l_s the effective slope.  The
car-tyre ratios a_e/r0 = 1.0275, b_e/r0 = 0.52, c_e = 1.81, l_s = 0.8 x contact length are scaled to each wheel's
radius (not refitted for motorcycle tyres: a phase-0 assumption).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Hump:
    """Circular-segment speed breaker.  IRC:99-1988: radius 17 m, chord 3.7 m, height 0.10 m."""

    x0: float  # start of the hump
    chord: float = 3.7
    height: float = 0.10

    @property
    def radius(self) -> float:
        return (self.chord**2 / 4 + self.height**2) / (2 * self.height)

    @property
    def span(self) -> tuple[float, float]:
        return self.x0, self.x0 + self.chord

    def h(self, x):
        xc = self.x0 + self.chord / 2
        R = self.radius
        d = np.clip(np.abs(x - xc), 0, self.chord / 2)
        out = np.sqrt(R**2 - d**2) - (R - self.height)
        return np.where(np.abs(x - xc) <= self.chord / 2, np.maximum(out, 0.0), 0.0)


@dataclass
class Pothole:
    x0: float
    width: float = 0.5
    depth: float = 0.10

    @property
    def span(self) -> tuple[float, float]:
        return self.x0, self.x0 + self.width

    def h(self, x):
        return np.where((x >= self.x0) & (x <= self.x0 + self.width), -self.depth, 0.0)


@dataclass
class Iso8608Patch:
    """Random road elevation patch (ISO 8608 class A-E) with raised-cosine entry/exit tapers."""

    x0: float = 5.0
    length: float = 80.0
    cls: str = "B"
    seed: int = 0
    dx: float = 0.02
    _x: np.ndarray = field(init=False, repr=False)
    _z: np.ndarray = field(init=False, repr=False)

    def __post_init__(self):
        from ..structure.fatigue import iso8608_profile

        xs, zs = iso8608_profile(self.length, self.cls, dx=self.dx, seed=self.seed)
        taper = np.ones_like(xs)
        w = xs < 4.0
        taper[w] = 0.5 * (1.0 - np.cos(math.pi * xs[w] / 4.0))
        w2 = xs > (self.length - 4.0)
        taper[w2] = 0.5 * (1.0 - np.cos(math.pi * (self.length - xs[w2]) / 4.0))
        self._x = self.x0 + xs
        self._z = zs * taper

    @property
    def span(self) -> tuple[float, float]:
        return self.x0, self.x0 + self.length

    def h(self, x):
        return np.interp(np.asarray(x, float), self._x, self._z, left=0.0, right=0.0)


@dataclass
class Road:
    features: list = field(default_factory=list)
    dx: float = 0.002
    _eff: dict = field(default_factory=dict, repr=False)

    def height(self, x):
        x = np.asarray(x, float)
        out = np.zeros_like(x)
        for f in self.features:
            out = out + f.h(x)
        return out

    def extent(self):
        if not self.features:
            return None
        lo = min(f.span[0] for f in self.features)
        hi = max(f.span[1] for f in self.features)
        return lo, hi

    def prepare(self, key: str, r0: float, contact_len: float = 0.13):
        """Precompute the effective (enveloped) road for a tyre of free radius r0."""
        ext = self.extent()
        if ext is None:
            self._eff[key] = None
            return
        ae, be, ce = 1.0275 * r0, 0.52 * r0, 1.81
        ls = 0.8 * contact_len
        lo, hi = ext[0] - ae - ls - 0.2, ext[1] + ae + ls + 0.2
        xs = np.arange(lo, hi + self.dx, self.dx)
        s = np.arange(-ae, ae + self.dx / 2, self.dx)
        cam = be - be * np.power(np.clip(1 - np.abs(s / ae) ** ce, 0, 1), 1 / ce)
        pad = len(s)
        xr = np.arange(lo - (pad + 1) * self.dx - ls, hi + (pad + 1) * self.dx + ls, self.dx)
        hr = self.height(xr)

        def cam_height(xq):
            idx0 = np.searchsorted(xr, xq + s[0])
            win = np.lib.stride_tricks.sliding_window_view(hr, len(s))
            return np.max(win[idx0] - cam[None, :], axis=1)

        hf = cam_height(xs + ls / 2)
        hb = cam_height(xs - ls / 2)
        w = 0.5 * (hf + hb)
        slope = (hf - hb) / ls
        self._eff[key] = (lo, self.dx, w, slope)

    def effective(self, key: str, x: float):
        """(height, slope dz/dx) of the effective road under a tyre centred at x."""
        e = self._eff.get(key)
        if e is None:
            return 0.0, 0.0
        lo, dx, w, sl = e
        f = (x - lo) / dx
        i = int(math.floor(f))
        if i < 0 or i >= len(w) - 1:
            return 0.0, 0.0
        a = f - i
        return w[i] * (1 - a) + w[i + 1] * a, sl[i] * (1 - a) + sl[i + 1] * a


FLAT = Road()
