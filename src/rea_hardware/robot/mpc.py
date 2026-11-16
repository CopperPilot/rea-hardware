"""Linear-inverted-pendulum model-predictive footstep and centre-of-mass planner (Herdt et al. 2010, "Online
walking motion generation with automatic footstep placement"), solved as a small QP with quadprog.

Model, per horizontal axis, sampling time T, constant COM height h:

    state  x = [c, c', c'']          input u = c'''  (jerk, piecewise constant)
    x_{k+1} = A x_k + B u_k          ZMP z = c - (h / g) c''

Over N samples: C' = Pvs x0 + Pvu U and Z = Pzs x0 + Pzu U.

Decision variables: the jerks of both axes (2N) and the positions of the next ``m`` footsteps (2m). Each sample
belongs to a support region: either a fixed one (the present stance foot, or the double-support rectangle at the
start) or a future footstep, whose yaw is fixed in advance from the commanded turn rate (keeps the problem linear).

    minimise   alpha |U|^2 + beta |C' - C'_ref|^2 + gamma |Z - Zc|^2 + delta |F - F_nom|^2
    subject to ZMP inside the (shrunk) support rectangle of its region, rotated by the region's yaw
               each footstep inside a kinematic box relative to the previous foot, in that foot's frame

Zc is the centre of each sample's region (fixed centre or the footstep variable). C'_ref is the commanded velocity
rotated by the planned heading at each sample. The first jerk is applied; the problem is re-solved every
``replan_dt`` from the measured COM state (that is the feedback). All weights and limits are proposals (Prop).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

G = 9.81


@dataclass
class Region:
    """Support region for a run of samples. ``fixed`` regions carry their centre; variable ones the footstep index
    (0-based) into F. ``half`` = (hx, hy) half-sizes of the allowed ZMP rectangle in the region frame."""

    t_end: float  # time from now when the region ends (s)
    yaw: float
    half: tuple[float, float]
    center: np.ndarray | None = None  # fixed region
    step: int | None = None  # variable footstep index


@dataclass
class StepLimit:
    """Footstep j relative to the previous foot (in the previous foot's frame): x in [x_lo, x_hi], y in [y_lo, y_hi].
    ``ref`` = (xy, yaw) of the previous foot when it is fixed, else None (previous footstep variable j-1)."""

    x: tuple[float, float]
    y: tuple[float, float]
    ref: tuple[np.ndarray, float] | None = None
    nominal: np.ndarray | None = None  # nominal footstep position (world), for the delta term


@dataclass
class MPCParams:
    T: float = 0.05
    N: int = 24
    h: float = 0.66
    alpha: float = 1e-6
    beta: float = 1.0
    gamma: float = 0.5
    delta: float = 0.05
    reach_x: float = 0.28  # > 0: COM within this distance (along the foot) of its support foot, every sample


@dataclass
class MPCResult:
    jerk: np.ndarray  # (2,) first-sample jerk x, y
    steps: np.ndarray  # (m, 2) footstep positions
    com: np.ndarray  # (N, 2) planned COM positions
    zmp: np.ndarray  # (N, 2)
    ok: bool
    info: dict = field(default_factory=dict)


class LIPMMPC:
    def __init__(self, p: MPCParams | None = None):
        self.p = p or MPCParams()
        self._build()

    def _build(self):
        p = self.p
        T, N = p.T, p.N
        self.A = np.array([[1, T, T * T / 2], [0, 1, T], [0, 0, 1]])
        self.Bv = np.array([T ** 3 / 6, T * T / 2, T])
        Ps = np.zeros((N, 3))
        Pvs = np.zeros((N, 3))
        Pas = np.zeros((N, 3))
        Pu = np.zeros((N, N))
        Pvu = np.zeros((N, N))
        Pau = np.zeros((N, N))
        Ak = np.eye(3)
        for k in range(N):
            Ak = self.A @ Ak
            Ps[k], Pvs[k], Pas[k] = Ak[0], Ak[1], Ak[2]
            for j in range(k + 1):
                Aj = np.linalg.matrix_power(self.A, k - j) @ self.Bv
                Pu[k, j], Pvu[k, j], Pau[k, j] = Aj[0], Aj[1], Aj[2]
        self.Ps, self.Pvs, self.Pas, self.Pu, self.Pvu, self.Pau = Ps, Pvs, Pas, Pu, Pvu, Pau
        self.set_height(p.h)

    def set_height(self, h: float):
        self.p.h = h
        self.Pzs = self.Ps - h / G * self.Pas
        self.Pzu = self.Pu - h / G * self.Pau

    def solve(self, x0: np.ndarray, y0: np.ndarray, regions: list[Region], limits: list[StepLimit],
              vref: np.ndarray, zmp_offset: np.ndarray | None = None) -> MPCResult:
        """x0, y0: COM state per axis [c, c', c'']; regions cover the horizon in order; limits[j] for footstep j;
        vref (N, 2) world velocity reference. ``zmp_offset`` (N, 2): known shift of the centre of pressure from the
        point-mass ZMP at each sample (multi-body term, -dL_y / (m g), +dL_x / (m g), from the planned limb motion):
        the constraints and the centring cost then hold for the true centre of pressure."""
        import quadprog

        p = self.p
        N, T = p.N, p.T
        m = len(limits)
        nv = 2 * N + 2 * m
        ix_u = np.arange(N)
        ix_f = 2 * N + np.arange(m)  # Fx
        iy_u = N + np.arange(N)
        iy_f = 2 * N + m + np.arange(m)  # Fy

        # per-sample region
        times = (np.arange(N) + 1) * T
        reg_of = np.zeros(N, int)
        r = 0
        for k, t in enumerate(times):
            while r < len(regions) - 1 and t > regions[r].t_end + 1e-9:
                r += 1
            reg_of[k] = r

        # Zc = Uc_const + Sel @ F  (per axis)
        zc_const = np.zeros((N, 2))
        sel = np.zeros((N, m))
        for k in range(N):
            R = regions[reg_of[k]]
            if R.center is not None:
                zc_const[k] = R.center
            else:
                sel[k, R.step] = 1.0

        # ---------------------------------------------------------------- cost
        H = np.zeros((nv, nv))
        g = np.zeros(nv)

        def add_ls(rows_idx_x, A_x, rows_idx_y, A_y, b_x, b_y, w):
            # w |A_x v[idx_x] - b_x|^2 + same for y
            for idx, Am, b in ((rows_idx_x, A_x, b_x), (rows_idx_y, A_y, b_y)):
                H[np.ix_(idx, idx)] += w * Am.T @ Am
                g[idx] += -w * Am.T @ b

        # jerk
        H[ix_u, ix_u] += p.alpha
        H[iy_u, iy_u] += p.alpha
        d = np.zeros((N, 2)) if zmp_offset is None else np.asarray(zmp_offset, float).reshape(N, 2)
        zx_s, zy_s = self.Pzs @ x0 + d[:, 0], self.Pzs @ y0 + d[:, 1]
        # velocity
        add_ls(ix_u, self.Pvu, iy_u, self.Pvu, vref[:, 0] - self.Pvs @ x0, vref[:, 1] - self.Pvs @ y0, p.beta)
        # ZMP centring: Pzu U - Sel F = zc_const - Pzs x0
        Ax = np.hstack([self.Pzu, -sel])
        idx_x = np.r_[ix_u, ix_f]
        idx_y = np.r_[iy_u, iy_f]
        add_ls(idx_x, Ax, idx_y, Ax, zc_const[:, 0] - zx_s, zc_const[:, 1] - zy_s, p.gamma)
        # footstep regularisation
        for j, L in enumerate(limits):
            if L.nominal is not None:
                H[ix_f[j], ix_f[j]] += p.delta
                H[iy_f[j], iy_f[j]] += p.delta
                g[ix_f[j]] -= p.delta * L.nominal[0]
                g[iy_f[j]] -= p.delta * L.nominal[1]
        H += 1e-9 * np.eye(nv)

        # ---------------------------------------------------------------- constraints  C v >= b
        rows, rhs = [], []
        for k in range(N):
            R = regions[reg_of[k]]
            c, s = np.cos(R.yaw), np.sin(R.yaw)
            # local = Rot^T (z - centre): lx = c dx + s dy, ly = -s dx + c dy
            for (ax, ay), half in (((c, s), R.half[0]), ((-s, c), R.half[1])):
                row = np.zeros(nv)
                row[ix_u] = ax * self.Pzu[k]
                row[iy_u] = ay * self.Pzu[k]
                const = ax * zx_s[k] + ay * zy_s[k]
                if R.center is not None:
                    const -= ax * R.center[0] + ay * R.center[1]
                else:
                    row[ix_f[R.step]] -= ax
                    row[iy_f[R.step]] -= ay
                # -half <= row v + const <= half
                rows.append(row.copy())
                rhs.append(-half - const)
                rows.append(-row)
                rhs.append(-half + const)
            # leg reach: the COM stays within reach_x (along the foot) of the region's foot
            if p.reach_x > 0:
                row = np.zeros(nv)
                row[ix_u] = c * self.Pu[k]
                row[iy_u] = s * self.Pu[k]
                const = c * (self.Ps[k] @ x0) + s * (self.Ps[k] @ y0)
                if R.center is not None:
                    const -= c * R.center[0] + s * R.center[1]
                else:
                    row[ix_f[R.step]] -= c
                    row[iy_f[R.step]] -= s
                rows.append(row.copy())
                rhs.append(-p.reach_x - const)
                rows.append(-row)
                rhs.append(-p.reach_x + const)
        n_zmp = len(rows)
        for j, L in enumerate(limits):
            if L.ref is not None:
                pxy, yaw = L.ref
                prev = None
            else:
                pxy, yaw, prev = np.zeros(2), regions_yaw_for_step(regions, j - 1), j - 1
            c, s = np.cos(yaw), np.sin(yaw)
            for (ax, ay), (lo, hi) in (((c, s), L.x), ((-s, c), L.y)):
                row = np.zeros(nv)
                row[ix_f[j]] = ax
                row[iy_f[j]] = ay
                const = -(ax * pxy[0] + ay * pxy[1])
                if prev is not None:
                    row[ix_f[prev]] -= ax
                    row[iy_f[prev]] -= ay
                rows.append(row.copy())
                rhs.append(lo - const)
                rows.append(-row)
                rhs.append(-hi + const)
        # infeasible (e.g. a hard push): keep the footstep kinematics hard and drop the ZMP / reach rows (the cost
        # still centres the ZMP); then drop everything
        ok, sol = False, None
        for keep in (slice(0, None), slice(n_zmp, None), slice(0, 0)):
            rr, bb = rows[keep], rhs[keep]
            Cm = np.array(rr).T if rr else np.zeros((nv, 0))
            bm = np.array(bb) if bb else np.zeros(0)
            try:
                sol = quadprog.solve_qp(H, -g, Cm, bm, 0)[0] if rr else np.linalg.solve(H, -g)
                ok = keep == slice(0, None)
                break
            except ValueError:
                continue
        Ux, Uy = sol[ix_u], sol[iy_u]
        F = np.stack([sol[ix_f], sol[iy_f]], 1) if m else np.zeros((0, 2))
        com = np.stack([self.Ps @ x0 + self.Pu @ Ux, self.Ps @ y0 + self.Pu @ Uy], 1)
        zmp = np.stack([zx_s + self.Pzu @ Ux, zy_s + self.Pzu @ Uy], 1)
        return MPCResult(np.array([Ux[0], Uy[0]]), F, com, zmp, ok)

    def integrate(self, x: np.ndarray, jerk: float, dt: float) -> np.ndarray:
        """Advance one axis state [c, c', c''] by dt under constant jerk."""
        c, v, a = x
        return np.array([c + v * dt + a * dt * dt / 2 + jerk * dt ** 3 / 6, v + a * dt + jerk * dt * dt / 2,
                         a + jerk * dt])


def regions_yaw_for_step(regions: list[Region], j: int) -> float:
    for R in regions:
        if R.step == j:
            return R.yaw
    return regions[-1].yaw
