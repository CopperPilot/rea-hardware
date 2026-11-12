"""Pinhole camera matching the pyvista / VTK camera, ellipse fitting and wheel-ellipse camera calibration.

Camera convention (same as ``pyvista.Plotter.camera``): ``position``, ``focal_point``, ``up`` (view-up hint) and
``fov`` = the VTK view angle, i.e. the VERTICAL field of view in degrees.  The principal point is the image centre.
Vehicle axes: x forward from the rear contact patch, y left, z up, metres.

Calibration (``calibrate``): the two wheels are the only geometry the reference and our model are guaranteed to
share (14"/12" tyres, wheelbase 1,352 mm), so the camera is fitted to them alone.  Each wheel's tyre outline in the
image is an ellipse (fitted to points picked on the tyre's outer edge, or to a mask); the camera is the one whose
projection of the two 3D tyre circles lies on those ellipses.  Unknowns: position (3), view yaw / pitch / roll (3)
and fov (1); each ellipse gives 5 constraints.  A weak prior on the fov (the lens class of the image) removes the
distance / fov trade-off of a near-orthographic side view.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np


@dataclass
class Camera:
    position: tuple
    focal_point: tuple
    up: tuple = (0.0, 0.0, 1.0)
    fov: float = 30.0  # vertical, degrees (VTK view angle)

    def as_dict(self) -> dict:
        return {k: [round(float(x), 4) for x in v] if isinstance(v, (tuple, list, np.ndarray)) else round(float(v), 3)
                for k, v in asdict(self).items()}

    @classmethod
    def from_dict(cls, d: dict) -> Camera:
        return cls(tuple(map(float, d["position"])), tuple(map(float, d["focal_point"])),
                   tuple(map(float, d.get("up", (0, 0, 1)))), float(d.get("fov", 30.0)))

    def basis(self):
        p, f = np.asarray(self.position, float), np.asarray(self.focal_point, float)
        fwd = f - p
        fwd /= np.linalg.norm(fwd)
        up = np.asarray(self.up, float)
        right = np.cross(fwd, up)
        n = np.linalg.norm(right)
        if n < 1e-9:  # looking along the up hint: pick any perpendicular
            right = np.cross(fwd, [1.0, 0.0, 0.0] if abs(fwd[0]) < 0.9 else [0.0, 1.0, 0.0])
            n = np.linalg.norm(right)
        right /= n
        true_up = np.cross(right, fwd)
        return p, fwd, right, true_up

    def project(self, pts, size) -> tuple[np.ndarray, np.ndarray]:
        """World points (N, 3) -> pixel coordinates (N, 2) (x right, y down) and depth (N,) for an image (W, H)."""
        W, H = size
        p, fwd, right, up = self.basis()
        d = np.atleast_2d(np.asarray(pts, float)) - p
        z = d @ fwd
        f = 0.5 * H / math.tan(math.radians(self.fov) / 2)
        zs = np.where(np.abs(z) < 1e-9, 1e-9, z)
        u = 0.5 * W + f * (d @ right) / zs
        v = 0.5 * H - f * (d @ up) / zs
        return np.c_[u, v], z


# ------------------------------------------------------------------------------------------------ ellipses
@dataclass
class Ellipse:
    cx: float
    cy: float
    a: float  # semi-major (px)
    b: float  # semi-minor (px)
    angle_deg: float  # of the major axis, from +x (image), y down

    def as_dict(self):
        return {k: round(float(v), 2) for k, v in asdict(self).items()}

    @classmethod
    def from_dict(cls, d):
        return cls(*(float(d[k]) for k in ("cx", "cy", "a", "b", "angle_deg")))

    def radial(self, pts) -> np.ndarray:
        """Normalised radius of points: 1 on the ellipse."""
        t = math.radians(self.angle_deg)
        c, s = math.cos(t), math.sin(t)
        q = np.atleast_2d(pts) - [self.cx, self.cy]
        u = q[:, 0] * c + q[:, 1] * s
        v = -q[:, 0] * s + q[:, 1] * c
        return np.sqrt((u / self.a) ** 2 + (v / self.b) ** 2)

    def points(self, n=72) -> np.ndarray:
        t = np.linspace(0, 2 * math.pi, n, endpoint=False)
        a = math.radians(self.angle_deg)
        x, y = self.a * np.cos(t), self.b * np.sin(t)
        return np.c_[self.cx + x * math.cos(a) - y * math.sin(a), self.cy + x * math.sin(a) + y * math.cos(a)]

    def bbox(self):
        p = self.points(180)
        return [float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max())]


def fit_ellipse(pts) -> Ellipse:
    """Direct least-squares ellipse fit (Fitzgibbon, Pilu & Fisher 1999, Halir & Flusser 1998 stable form)."""
    p = np.asarray(pts, float)
    if len(p) < 5:
        raise ValueError("an ellipse needs at least 5 points")
    m = p.mean(0)
    s = p.std() or 1.0
    x, y = ((p - m) / s).T
    D1 = np.c_[x * x, x * y, y * y]
    D2 = np.c_[x, y, np.ones_like(x)]
    S1, S2, S3 = D1.T @ D1, D1.T @ D2, D2.T @ D2
    T = -np.linalg.solve(S3, S2.T)
    M = S1 + S2 @ T
    M = np.array([M[2] / 2, -M[1], M[0] / 2])
    w, v = np.linalg.eig(M)
    v = np.real(v)
    cond = 4 * v[0] * v[2] - v[1] ** 2
    a1 = v[:, np.argmax(cond > 0) if (cond > 0).any() else np.argmax(cond)]
    A, B, C = a1
    Dd, Ee, F = T @ a1
    # conic A x^2 + B xy + C y^2 + D x + E y + F = 0 in normalised coords -> geometric parameters
    den = B * B - 4 * A * C
    x0 = (2 * C * Dd - B * Ee) / den
    y0 = (2 * A * Ee - B * Dd) / den
    num = 2 * (A * Ee * Ee + C * Dd * Dd - B * Dd * Ee + den * F)
    r = math.sqrt((A - C) ** 2 + B * B)
    ax1 = -math.sqrt(abs(num * (A + C + r))) / den
    ax2 = -math.sqrt(abs(num * (A + C - r))) / den
    ax1, ax2 = abs(ax1), abs(ax2)
    if B == 0:
        theta = 0.0 if A < C else math.pi / 2
    else:
        theta = math.atan2(C - A - r, B)
    a_, b_ = ax1, ax2
    if b_ > a_:
        a_, b_ = b_, a_
        theta += math.pi / 2
    deg = (math.degrees(theta) + 180) % 180
    return Ellipse(float(x0 * s + m[0]), float(y0 * s + m[1]), float(a_ * s), float(b_ * s), float(deg))


def mask_boundary(mask: np.ndarray) -> np.ndarray:
    """(x, y) of the boundary pixels of a boolean mask (4-neighbour)."""
    m = np.asarray(mask, bool)
    inner = m.copy()
    inner[1:-1, 1:-1] = m[1:-1, 1:-1] & m[:-2, 1:-1] & m[2:, 1:-1] & m[1:-1, :-2] & m[1:-1, 2:]
    ys, xs = np.nonzero(m & ~inner)
    return np.c_[xs, ys].astype(float)


def components(mask: np.ndarray, min_px: int = 200) -> list[np.ndarray]:
    """Connected components (8-neighbour) of a boolean mask, largest first, as boolean masks."""
    from scipy import ndimage

    lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
    sizes = ndimage.sum(mask, lab, range(1, n + 1))
    order = np.argsort(sizes)[::-1]
    return [lab == (k + 1) for k in order if sizes[k] >= min_px]


def ellipses_from_dark_mask(gray: np.ndarray, threshold: float, n: int = 2, min_px: int = 400) -> list[Ellipse]:
    """The ``n`` largest dark blobs of a grey image as ellipses fitted to their outer boundary (convex hull, so the
    spokes / hub holes do not matter), ordered left to right."""
    from scipy.spatial import ConvexHull

    comps = components(np.asarray(gray) < threshold, min_px)[:n]
    out = []
    for c in comps:
        b = mask_boundary(c)
        hull = b[ConvexHull(b).vertices]
        # densify the hull so the fit sees the whole outline, not just its corners
        dense = np.vstack([np.linspace(hull[i], hull[(i + 1) % len(hull)], 8, endpoint=False) for i in range(len(hull))])
        out.append(fit_ellipse(dense))
    return sorted(out, key=lambda e: e.cx)


# ------------------------------------------------------------------------------------------------ calibration
def tyre_circle(centre, radius, n=48) -> np.ndarray:
    """3D tyre outline (mid-plane circle in the x-z plane) around ``centre``."""
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    c = np.asarray(centre, float)
    return np.c_[c[0] + radius * np.cos(t), np.full(n, c[1]), c[2] + radius * np.sin(t)]


def camera_from_params(x) -> Camera:
    """x = (px, py, pz, yaw, pitch, roll [rad], fov [deg]); view direction from yaw (about z) and pitch."""
    px, py, pz, yaw, pitch, roll, fov = x
    fwd = np.array([math.cos(pitch) * math.cos(yaw), math.cos(pitch) * math.sin(yaw), math.sin(pitch)])
    right0 = np.cross(fwd, [0, 0, 1.0])
    right0 /= np.linalg.norm(right0)
    up0 = np.cross(right0, fwd)
    up = math.cos(roll) * up0 - math.sin(roll) * right0
    p = np.array([px, py, pz])
    return Camera(tuple(p), tuple(p + fwd), tuple(up), float(fov))


def params_from_camera(cam: Camera) -> np.ndarray:
    p, fwd, right, up = cam.basis()
    yaw = math.atan2(fwd[1], fwd[0])
    pitch = math.asin(np.clip(fwd[2], -1, 1))
    right0 = np.cross(fwd, [0, 0, 1.0])
    right0 /= np.linalg.norm(right0)
    up0 = np.cross(right0, fwd)
    roll = math.atan2(-(up @ right0), up @ up0)
    return np.array([*p, yaw, pitch, roll, cam.fov])


@dataclass
class Calibration:
    camera: Camera
    rms_px: float  # RMS distance of the projected tyre circles from the image ellipses
    max_px: float
    centre_err_px: list  # per wheel: projected wheel centre vs the centre of the ellipse through the points
    size_err: list  # per wheel: projected major axis / image major axis - 1
    method: str = "wheel-outline least squares (tyre circles through the picked tyre-edge points)"

    def as_dict(self):
        return {"camera": self.camera.as_dict(), "rms_px": round(self.rms_px, 2), "max_px": round(self.max_px, 2),
                "centre_err_px": [None if e != e else round(float(e), 1) for e in self.centre_err_px],
                "size_err": [None if e != e else round(float(e), 4) for e in self.size_err], "method": self.method}


def _obs_points(obs) -> np.ndarray:
    """Image observation of a tyre outline: an Ellipse (sampled) or picked edge points (N, 2)."""
    return obs.points(36) if isinstance(obs, Ellipse) else np.asarray(obs, float)


def _curve_dist(pts, curve) -> np.ndarray:
    """Distance of each point to a closed polyline (dense samples of a projected circle)."""
    dx = pts[:, None, 0] - curve[None, :, 0]
    dy = pts[:, None, 1] - curve[None, :, 1]
    return np.sqrt((dx * dx + dy * dy).min(1))


def _residuals(x, wheels, size, fov_prior, roll_prior):
    cam = camera_from_params(x)
    res = []
    for (centre, radius), obs in wheels:
        pts = obs if isinstance(obs, np.ndarray) else _obs_points(obs)
        ring3d = centre if isinstance(centre, np.ndarray) and centre.ndim == 2 else tyre_circle(centre, radius, 180)
        uv, z = cam.project(ring3d, size)
        if (z <= 0.05).any():
            res.append(np.full(len(pts), 1e3))
            continue
        res.append(_curve_dist(pts, uv))
    if fov_prior is not None:
        mu, sd = fov_prior
        res.append(np.array([(x[6] - mu) / sd * 2.0]))
    if roll_prior is not None:
        res.append(np.array([x[5] / math.radians(roll_prior)]))
    return np.concatenate(res)


def calibrate(wheels, size, init: Camera, fov_prior=(35.0, 20.0), roll_prior: float | None = 8.0) -> Calibration:
    """Fit a camera so the 3D tyre circles project through the observed tyre outlines.

    wheels: [((centre_xyz_m, tyre_radius_m), obs), ...] where obs is an Ellipse or picked outer-edge points (px);
    size: (W, H); init: starting camera (from the view class).  Several starts around ``init`` are tried and the best
    least-squares solution is kept.  Residual = distance of each observed point from the projected tyre circle."""
    from scipy.optimize import least_squares

    x0 = params_from_camera(init)
    lo = np.array([-50, -50, -5, -4 * math.pi, -1.5, -1.0, 3.0])
    hi = np.array([50, 50, 30, 4 * math.pi, 1.5, 1.0, 120.0])
    best = None
    c = np.asarray(init.focal_point, float)
    p = np.asarray(init.position, float)
    pre_wheels = [((tyre_circle(centre, radius, 180), radius), _obs_points(obs)) for (centre, radius), obs in wheels]
    for dyaw in (0.0, -0.25, 0.25):
        for dist in (1.0, 0.7, 1.4):
            xs = x0.copy()
            q = c + dist * (p - c)
            xs[:3] = q
            fwd = c - q
            xs[3] = math.atan2(fwd[1], fwd[0]) + dyaw
            xs = np.clip(xs, lo + 1e-6, hi - 1e-6)
            r = least_squares(_residuals, xs, args=(pre_wheels, size, fov_prior, roll_prior), bounds=(lo, hi),
                              x_scale=[0.5, 0.5, 0.5, 0.1, 0.1, 0.1, 5.0], ftol=1e-4, xtol=1e-4, max_nfev=600)
            if best is None or r.cost < best.cost:
                best = r
            if best.cost < 8.0:
                break
        if best is not None and best.cost < 8.0:
            break
    cam = camera_from_params(best.x)
    geo = _residuals(best.x, pre_wheels, size, None, None)  # the fit to the outlines alone (no priors)
    cen, sz = [], []
    for (centre, radius), obs in wheels:
        pts = _obs_points(obs)
        uv, _ = cam.project(np.atleast_2d(centre), size)
        ring, _ = cam.project(tyre_circle(centre, radius, 180), size)
        if len(pts) >= 5:
            e = fit_ellipse(pts)
            cen.append(float(np.hypot(*(uv[0] - [e.cx, e.cy]))))
            sz.append(fit_ellipse(ring).a / e.a - 1.0)
        else:
            cen.append(float("nan"))
            sz.append(float("nan"))
    # re-aim the focal point at the wheelbase middle so the stored camera is readable
    p, fwd, _, _ = cam.basis()
    mid = np.mean([np.asarray(c, float) for (c, _), _ in wheels], axis=0)
    d = max(float((mid - p) @ fwd), 0.5)
    cam = Camera(tuple(p), tuple(p + d * fwd), cam.up, cam.fov)
    return Calibration(cam, float(np.sqrt(np.mean(geo ** 2))), float(np.abs(geo).max()), cen, sz)


def view_init(view: str, wb: float = 1.352) -> Camera:
    """A starting camera for a view class (used to seed calibration and as the hand-fit default)."""
    mid = np.array([wb / 2, 0.0, 0.5])
    dirs = {
        "side-left": (0.0, 1.0, 0.05), "side-right": (0.0, -1.0, 0.05),
        "front-3/4-left": (0.75, 0.65, 0.2), "front-3/4-right": (0.75, -0.65, 0.2),
        "rear-3/4-left": (-0.75, 0.65, 0.3), "rear-3/4-right": (-0.75, -0.65, 0.3),
        "top-down": (0.0, 0.05, 1.0), "rear-section": (-1.0, 0.1, 0.35), "head-on": (1.0, 0.0, 0.15),
    }
    d = np.asarray(dirs[view], float)
    d /= np.linalg.norm(d)
    up = (1.0, 0.0, 0.0) if view == "top-down" else (0.0, 0.0, 1.0)
    return Camera(tuple(mid + 4.5 * d), tuple(mid), up, 30.0)


def calibrate_boxes(pairs, size, init: Camera, fov_prior=(50.0, 15.0), roll_prior: float | None = 4.0,
                    weights=None, pos_sigma: float = 0.4) -> Calibration:
    """Fit a camera so the image boxes of projected 3D point sets match labelled image boxes.

    pairs: [(points (N, 3) m, box [x0, y0, x1, y1] px), ...].  A box edge on the image border is the frame cutting the
    feature, not the feature's edge, so it is not used.  For references without two whole wheels: the features used
    are ones a reference and our design share by construction (wheels, bars, head tube, pack), never the ones
    under test (shock, frame members, motor).  A few boxes do not pin all 7 camera parameters, so the hand estimate
    ``init`` is a prior: position within ~``pos_sigma`` m, roll within ~``roll_prior`` deg, fov near ``fov_prior``."""
    from scipy.optimize import least_squares

    W, H = size
    weights = weights or [1.0] * len(pairs)

    def res(x, priors=True):
        cam = camera_from_params(x)
        out = []
        for (pts, box), w in zip(pairs, weights, strict=True):
            uv, z = cam.project(pts, size)
            if (z <= 0.05).any():
                out += [500.0] * 4
                continue
            lo_ = np.clip(uv.min(0), 0, [W, H])
            hi_ = np.clip(uv.max(0), 0, [W, H])
            for k, (p, b) in enumerate(zip([lo_[0], lo_[1], hi_[0], hi_[1]], box, strict=True)):
                border = (k in (0, 1) and b <= 3) or (k == 2 and b >= W - 3) or (k == 3 and b >= H - 3)
                if not border:
                    out.append(w * (p - b))
        out = np.asarray(out, float)
        if priors and fov_prior is not None:
            out = np.r_[out, (x[6] - fov_prior[0]) / fov_prior[1] * 10.0]
        if priors and roll_prior is not None:
            out = np.r_[out, x[5] / math.radians(roll_prior) * 10.0]
        if priors and pos_sigma:
            out = np.r_[out, (x[:3] - x0[:3]) / pos_sigma * 10.0]
        return out

    x0 = params_from_camera(init)
    lo = np.array([-50, -50, -5, -4 * math.pi, -1.5, -1.0, 8.0])
    hi = np.array([50, 50, 30, 4 * math.pi, 1.5, 1.0, 100.0])
    best = None
    c, p0 = np.asarray(init.focal_point, float), np.asarray(init.position, float)
    for dist in (1.0, 0.85, 1.15):
        xs = x0.copy()
        xs[:3] = c + dist * (p0 - c)
        xs = np.clip(xs, lo + 1e-6, hi - 1e-6)
        r = least_squares(res, xs, bounds=(lo, hi), x_scale=[0.3, 0.3, 0.3, 0.1, 0.1, 0.1, 5.0], max_nfev=2000,
                          diff_step=1e-4)
        if best is None or r.cost < best.cost:
            best = r
    geo = res(best.x, priors=False)
    cam = camera_from_params(best.x)
    p, fwd, _, _ = cam.basis()
    d = max(float((np.mean([q.mean(0) for q, _ in pairs], axis=0) - p) @ fwd), 0.3)
    cam = Camera(tuple(p), tuple(p + d * fwd), cam.up, cam.fov)
    rms = float(np.sqrt(np.mean(geo ** 2))) if len(geo) else 0.0
    mx = float(np.abs(geo).max()) if len(geo) else 0.0
    return Calibration(cam, rms, mx, [], [], "labelled-box least squares (box edges of shared features)")
