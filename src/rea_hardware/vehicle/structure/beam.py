"""3D Timoshenko / Euler-Bernoulli beam FEM (numpy + scipy).

Six DOF per node: ux, uy, uz, rx, ry, rz (SI units: m, N, kg, Pa).

Features:
- 2-node beam elements with Timoshenko shear flexibility (or Euler-Bernoulli with ``shear=False``),
  consistent mass (Euler-Bernoulli shape functions, with torsional polar inertia);
- circular and rectangular tube sections (and solid bars), steel / aluminium materials;
- point masses (with optional rotary inertia), nodal loads, distributed (per length) element loads,
  body-force (acceleration) loads on all mass;
- 2-node springs (6x6 diagonal stiffness in a chosen frame) or springs to ground, and axial-only
  springs between non-coincident nodes (shock absorbers);
- rigid links (master/slave elimination, like an RBE2);
- static solve with fixed supports or with inertia relief (free-free bodies under balanced loads);
- modal solve via scipy.linalg.eigh on the generalized problem;
- element end forces and stresses (axial + biaxial bending + torsion + transverse shear) with von Mises
  evaluated around the section perimeter at both element ends.

Validated against closed-form cases in tests/vehicle/test_structure_beam.py and cross-checked against
CalculiX B32 beams (ccx.py) when ccx is installed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import scipy.linalg as sla
import scipy.sparse as sp
import scipy.sparse.linalg as spla

DOF = 6
G0 = 9.80665


# ----------------------------------------------------------------------------------------------- materials
@dataclass(frozen=True)
class Material:
    name: str
    E: float  # Pa
    nu: float
    rho: float  # kg/m^3
    fy: float  # yield (Pa), minimum spec
    fu: float = 0.0  # ultimate (Pa)

    @property
    def G(self) -> float:
        return self.E / (2.0 * (1.0 + self.nu))


MATERIALS: dict[str, Material] = {
    # JIS G 3445 STKM 13A: carbon steel tube for machine structural use. Min yield 215 MPa, UTS 370 MPa.
    "STKM13A": Material("STKM13A", 205e9, 0.29, 7850.0, 215e6, 370e6),
    # JIS G 3445 STKM 13C (cold-drawn): min yield 380 MPa, UTS 510 MPa.
    "STKM13C": Material("STKM13C", 205e9, 0.29, 7850.0, 380e6, 510e6),
    # Plate for brackets: JIS G 3101 SS400 (min yield 245 MPa for t <= 16 mm).
    "SS400": Material("SS400", 205e9, 0.29, 7850.0, 245e6, 400e6),
    # JIS G 4051 S45C: normalised (N) and quenched + tempered (H) minimum properties. Axles, steering stem.
    "S45C_N": Material("S45C_N", 205e9, 0.29, 7850.0, 345e6, 570e6),
    "S45C_QT": Material("S45C_QT", 205e9, 0.29, 7850.0, 490e6, 690e6),
    # Aluminium 6061-T6 parent metal (welded HAZ drops to ~110 MPa; use AL6061_HAZ near welds).
    "AL6061T6": Material("AL6061T6", 68.9e9, 0.33, 2700.0, 276e6, 310e6),
    "AL6061_HAZ": Material("AL6061_HAZ", 68.9e9, 0.33, 2700.0, 110e6, 165e6),
    # Cast A356-T6 (swingarm / gearbox case class).
    "A356T6": Material("A356T6", 72.4e9, 0.33, 2680.0, 165e6, 230e6),
    # Generic test steel used by the validation tests.
    "STEEL": Material("STEEL", 210e9, 0.3, 7850.0, 250e6, 400e6),
}


# ----------------------------------------------------------------------------------------------- sections
@dataclass(frozen=True)
class Section:
    """Beam cross-section. Local y / z are the principal axes; ``h`` is the depth along local z."""

    name: str
    kind: str  # circ_tube, rect_tube, circ_solid, rect_solid
    A: float
    Iy: float  # second moment about local y (bending in x-z plane, resisted by depth along z)
    Iz: float  # about local z
    J: float  # torsion constant
    Asy: float  # shear area for shear force along local y
    Asz: float  # shear area along local z
    dims: tuple  # (od, t) or (b, h, t) or (d,) or (b, h)

    @property
    def Ip(self) -> float:
        return self.Iy + self.Iz

    @property
    def outer_radius(self) -> float:
        """Rendering / clearance radius."""
        if self.kind in ("circ_tube", "circ_solid"):
            return self.dims[0] / 2.0
        return 0.5 * max(self.dims[0], self.dims[1])

    def perimeter_points(self, n: int = 24) -> np.ndarray:
        """Stress recovery points (y, z) on the outer fibre."""
        if self.kind in ("circ_tube", "circ_solid"):
            r = self.dims[0] / 2.0
            th = np.linspace(0.0, 2 * np.pi, n, endpoint=False)
            return np.column_stack([r * np.cos(th), r * np.sin(th)])
        b, h = self.dims[0], self.dims[1]
        pts = []
        for sy in (-1, 0, 1):
            for sz in (-1, 0, 1):
                if sy == 0 and sz == 0:
                    continue
                pts.append((0.5 * b * sy, 0.5 * h * sz))
        return np.array(pts, float)

    def shear_stress(self, pts: np.ndarray, Vy: float, Vz: float, T: float) -> np.ndarray:
        """Tangential shear stress at the perimeter points from torsion and transverse shear."""
        y, z = pts[:, 0], pts[:, 1]
        if self.kind == "circ_tube":
            od, t = self.dims
            rm = (od - t) / 2.0
            r = od / 2.0
            tau_t = T * r / self.J
            th = np.arctan2(z, y)
            # thin-tube shear flow; max 2V/A at the neutral axis
            tau_v = (-Vy * np.sin(th) + Vz * np.cos(th)) / (np.pi * rm * t)
            return tau_t + tau_v
        if self.kind == "circ_solid":
            r = self.dims[0] / 2.0
            tau_t = T * r / self.J
            th = np.arctan2(z, y)
            # Surface shear from V is zero for a solid section; the 4V/3A peak is at the centre (ignored).
            return np.full(len(th), tau_t)
        if self.kind == "rect_tube":
            b, h, t = self.dims
            Am = (b - t) * (h - t)
            tau_t = T / (2.0 * Am * t)  # Bredt
            # webs (|y| = b/2) carry Vz, flanges (|z| = h/2) carry Vy; peak at mid-side
            tau = np.full(len(y), tau_t)
            web_mid = (np.abs(np.abs(y) - b / 2) < 1e-12) & (np.abs(z) < 1e-12)
            fl_mid = (np.abs(np.abs(z) - h / 2) < 1e-12) & (np.abs(y) < 1e-12)
            # Approximate peak shear: V / (2 * web depth * t) * 1.5 (parabolic-ish distribution in the webs)
            tau = tau + np.where(web_mid, 1.5 * np.abs(Vz) / (2 * (h - t) * t), 0.0)
            tau = tau + np.where(fl_mid, 1.5 * np.abs(Vy) / (2 * (b - t) * t), 0.0)
            return tau
        if self.kind == "rect_solid":
            b, h = self.dims
            a_, c_ = max(b, h), min(b, h)
            # Roark: tau_max = T / (alpha a c^2) at the middle of the long side; approx alpha from beta series
            alpha = 1.0 / (3.0 + 1.8 * c_ / a_)
            tau_t = T / (alpha * a_ * c_ * c_)
            tau = np.zeros(len(y))
            mid_long = (np.abs(y) < 1e-12) if b >= h else (np.abs(z) < 1e-12)
            # transverse shear is zero at the outer fibre of a solid section; torsion peaks mid long side
            return tau + np.where(mid_long, np.abs(tau_t), 0.0)
        raise ValueError(self.kind)


def circ_tube(od: float, t: float, name: str | None = None, nu: float = 0.3) -> Section:
    ri = od / 2 - t
    ro = od / 2
    A = np.pi * (ro**2 - ri**2)
    I2 = np.pi / 4 * (ro**4 - ri**4)
    J = 2 * I2
    # Cowper shear coefficient for a thin circular tube
    m = ri / ro
    kappa = 6 * (1 + nu) * (1 + m * m) ** 2 / ((7 + 6 * nu) * (1 + m * m) ** 2 + (20 + 12 * nu) * m * m)
    return Section(name or f"CHS {od*1e3:.1f}x{t*1e3:.1f}", "circ_tube", A, I2, I2, J, kappa * A, kappa * A, (od, t))


def circ_solid(d: float, name: str | None = None, nu: float = 0.3) -> Section:
    A = np.pi * d * d / 4
    I2 = np.pi * d**4 / 64
    kappa = 6 * (1 + nu) / (7 + 6 * nu)
    return Section(name or f"ROD {d*1e3:.1f}", "circ_solid", A, I2, I2, 2 * I2, kappa * A, kappa * A, (d,))


def rect_tube(b: float, h: float, t: float, name: str | None = None) -> Section:
    """Hollow rectangle: width b along local y, depth h along local z, wall t (sharp corners)."""
    bi, hi = b - 2 * t, h - 2 * t
    A = b * h - bi * hi
    Iy = (b * h**3 - bi * hi**3) / 12.0
    Iz = (h * b**3 - hi * bi**3) / 12.0
    Am = (b - t) * (h - t)
    J = 4 * Am**2 * t / (2 * ((b - t) + (h - t)))  # Bredt, uniform wall
    Asz = 2 * h * t  # webs carry Vz
    Asy = 2 * b * t
    return Section(name or f"RHS {b*1e3:.0f}x{h*1e3:.0f}x{t*1e3:.1f}", "rect_tube", A, Iy, Iz, J, Asy, Asz, (b, h, t))


def rect_solid(b: float, h: float, name: str | None = None) -> Section:
    A = b * h
    Iy = b * h**3 / 12
    Iz = h * b**3 / 12
    a_, c_ = max(b, h), min(b, h)
    J = a_ * c_**3 * (1 / 3 - 0.21 * c_ / a_ * (1 - c_**4 / (12 * a_**4)))
    return Section(name or f"FLAT {b*1e3:.0f}x{h*1e3:.0f}", "rect_solid", A, Iy, Iz, J, 5 / 6 * A, 5 / 6 * A, (b, h))


def section_from_spec(spec: dict) -> Section:
    """{'shape': 'circ_tube', 'od': mm, 't': mm} etc. (mm in, m out)."""
    s = spec["shape"]
    mm = 1e-3
    if s == "circ_tube":
        return circ_tube(spec["od"] * mm, spec["t"] * mm)
    if s == "rect_tube":
        return rect_tube(spec["b"] * mm, spec["h"] * mm, spec["t"] * mm)
    if s == "circ_solid":
        return circ_solid(spec["d"] * mm)
    if s == "rect_solid":
        return rect_solid(spec["b"] * mm, spec["h"] * mm)
    raise ValueError(f"unknown section shape {s}")


# ----------------------------------------------------------------------------------------------- elements
def _local_frame(xi: np.ndarray, xj: np.ndarray, ref: np.ndarray | None) -> tuple[np.ndarray, float]:
    """Rotation matrix rows = local x, y, z axes; local z is ``ref`` projected normal to the axis."""
    d = xj - xi
    L = float(np.linalg.norm(d))
    if L <= 0:
        raise ValueError("zero-length element")
    ex = d / L
    if ref is None:
        ref = np.array([0.0, 0.0, 1.0])
        if abs(ex @ ref) > 0.95:
            ref = np.array([1.0, 0.0, 0.0])
    ref = np.asarray(ref, float)
    ez = ref - (ref @ ex) * ex
    nz = np.linalg.norm(ez)
    if nz < 1e-8:
        raise ValueError("element reference vector parallel to its axis")
    ez /= nz
    ey = np.cross(ez, ex)
    return np.vstack([ex, ey, ez]), L


def beam_stiffness_local(E, G, sec: Section, L: float, shear: bool = True, kflex: float = 1.0) -> np.ndarray:
    """kflex: bending flexibility factor (> 1 on tube bends: ovalisation, ASME B31.3 Appendix D / Karman);
    divides the bending stiffness only. Stress recovery keeps the section's I (nominal stress)."""
    A, Iy, Iz, J = sec.A, sec.Iy / kflex, sec.Iz / kflex, sec.J
    phy = 12 * E * Iz / (G * sec.Asy * L * L) if shear else 0.0  # bending in x-y plane (v, rz)
    phz = 12 * E * Iy / (G * sec.Asz * L * L) if shear else 0.0  # bending in x-z plane (w, ry)
    k = np.zeros((12, 12))
    ea = E * A / L
    gj = G * J / L
    k[0, 0] = k[6, 6] = ea
    k[0, 6] = k[6, 0] = -ea
    k[3, 3] = k[9, 9] = gj
    k[3, 9] = k[9, 3] = -gj
    # x-y plane: v (1,7), rz (5,11)
    c = E * Iz / (1 + phy)
    a1, a2, a3, a4 = 12 * c / L**3, 6 * c / L**2, (4 + phy) * c / L, (2 - phy) * c / L
    for (i, j, v) in [(1, 1, a1), (1, 5, a2), (1, 7, -a1), (1, 11, a2), (5, 5, a3), (5, 7, -a2), (5, 11, a4),
                      (7, 7, a1), (7, 11, -a2), (11, 11, a3)]:
        k[i, j] = k[j, i] = v
    # x-z plane: w (2,8), ry (4,10)
    c = E * Iy / (1 + phz)
    b1, b2, b3, b4 = 12 * c / L**3, 6 * c / L**2, (4 + phz) * c / L, (2 - phz) * c / L
    for (i, j, v) in [(2, 2, b1), (2, 4, -b2), (2, 8, -b1), (2, 10, -b2), (4, 4, b3), (4, 8, b2), (4, 10, b4),
                      (8, 8, b1), (8, 10, b2), (10, 10, b3)]:
        k[i, j] = k[j, i] = v
    return k


def beam_mass_local(rho, sec: Section, L: float, lumped: bool = False) -> np.ndarray:
    m = rho * sec.A * L
    M = np.zeros((12, 12))
    if lumped:
        for i in (0, 1, 2, 6, 7, 8):
            M[i, i] = m / 2
        M[3, 3] = M[9, 9] = rho * sec.Ip * L / 2
        return M
    M[0, 0] = M[6, 6] = 2 * m / 6
    M[0, 6] = M[6, 0] = m / 6
    jm = rho * sec.Ip * L
    M[3, 3] = M[9, 9] = 2 * jm / 6
    M[3, 9] = M[9, 3] = jm / 6
    q = m / 420.0
    # v, rz
    for (i, j, v) in [(1, 1, 156), (1, 5, 22 * L), (1, 7, 54), (1, 11, -13 * L), (5, 5, 4 * L * L),
                      (5, 7, 13 * L), (5, 11, -3 * L * L), (7, 7, 156), (7, 11, -22 * L), (11, 11, 4 * L * L)]:
        M[i, j] = M[j, i] = q * v
    # w, ry
    for (i, j, v) in [(2, 2, 156), (2, 4, -22 * L), (2, 8, 54), (2, 10, 13 * L), (4, 4, 4 * L * L),
                      (4, 8, -13 * L), (4, 10, -3 * L * L), (8, 8, 156), (8, 10, 22 * L), (10, 10, 4 * L * L)]:
        M[i, j] = M[j, i] = q * v
    return M


def _T12(R: np.ndarray) -> np.ndarray:
    T = np.zeros((12, 12))
    for b in range(4):
        T[3 * b:3 * b + 3, 3 * b:3 * b + 3] = R
    return T


def _fixed_end_udl(wl: np.ndarray, L: float) -> np.ndarray:
    """Consistent nodal loads (local) for a uniform load per length wl = (wx, wy, wz)."""
    wx, wy, wz = wl
    f = np.zeros(12)
    f[0] = f[6] = wx * L / 2
    f[1] = f[7] = wy * L / 2
    f[5] = wy * L * L / 12
    f[11] = -wy * L * L / 12
    f[2] = f[8] = wz * L / 2
    f[4] = -wz * L * L / 12
    f[10] = wz * L * L / 12
    return f


# ----------------------------------------------------------------------------------------------- model
@dataclass
class Element:
    i: int
    j: int
    sec: Section
    mat: Material
    ref: np.ndarray | None = None
    member: str = ""
    shear: bool = True
    mass: bool = True  # include self-mass (rigid-ish massless helpers set False)
    kflex: float = 1.0  # bending flexibility factor (tube bends)


@dataclass
class Spring:
    i: int
    j: int | None  # None = to ground
    k: np.ndarray  # 6 stiffnesses (3 translational N/m, 3 rotational Nm/rad) in frame R
    R: np.ndarray  # 3x3, rows = spring axes in global coords
    name: str = ""
    axial_only: bool = False  # for non-coincident nodes: k[0] along i->j, nothing else


@dataclass
class Model:
    nodes: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    elements: list[Element] = field(default_factory=list)
    springs: list[Spring] = field(default_factory=list)
    point_masses: list[tuple[int, float, np.ndarray]] = field(default_factory=list)  # node, m, I(3)
    rigid: dict[int, int] = field(default_factory=dict)  # slave -> master
    node_tags: dict[str, int] = field(default_factory=dict)
    node_group: list[str] = field(default_factory=list)

    # ---- building
    def add_node(self, xyz, tag: str | None = None, group: str = "") -> int:
        self.nodes = np.vstack([self.nodes, np.asarray(xyz, float).reshape(1, 3)])
        n = len(self.nodes) - 1
        if tag:
            self.node_tags[tag] = n
        self.node_group.append(group)
        return n

    def add_element(self, i, j, sec, mat, ref=None, member="", shear=True, mass=True, kflex=1.0) -> int:
        self.elements.append(Element(i, j, sec, mat, None if ref is None else np.asarray(ref, float), member,
                                     shear, mass, kflex))
        return len(self.elements) - 1

    def mesh_polyline(self, pts, sec, mat, max_len=0.04, ref=None, member="", group="", start_node=None,
                      end_node=None, shear=True, kflex=1.0) -> list[int]:
        pts = np.asarray(pts, float)
        coords = [pts[0]]
        for s in range(len(pts) - 1):
            a, b = pts[s], pts[s + 1]
            n = max(1, int(np.ceil(np.linalg.norm(b - a) / max_len)))
            for k in range(1, n + 1):
                coords.append(a + (b - a) * k / n)
        ids = []
        for idx, x in enumerate(coords):
            if idx == 0 and start_node is not None:
                ids.append(start_node)
            elif idx == len(coords) - 1 and end_node is not None:
                ids.append(end_node)
            else:
                ids.append(self.add_node(x, group=group))
        for a, b in zip(ids[:-1], ids[1:], strict=True):
            self.add_element(a, b, sec, mat, ref=ref, member=member, shear=shear, kflex=kflex)
        return ids

    def add_point_mass(self, node: int, m: float, inertia=(0.0, 0.0, 0.0)):
        self.point_masses.append((node, float(m), np.asarray(inertia, float)))

    def add_spring(self, i, j, k6, R=None, name="", axial_only=False):
        R = np.eye(3) if R is None else np.asarray(R, float)
        self.springs.append(Spring(i, j, np.asarray(k6, float), R, name, axial_only))

    def add_rigid(self, master: int, slave: int):
        if slave in self.rigid:
            raise ValueError(f"node {slave} already a slave")
        self.rigid[slave] = master

    @property
    def ndof(self) -> int:
        return DOF * len(self.nodes)

    # ---- assembly
    def _elem_data(self, e: Element):
        R, L = _local_frame(self.nodes[e.i], self.nodes[e.j], e.ref)
        return R, L

    def assemble(self, lumped: bool = False):
        n = self.ndof
        rows, cols, kv, mv = [], [], [], []
        for e in self.elements:
            R, L = self._elem_data(e)
            T = _T12(R)
            kl = beam_stiffness_local(e.mat.E, e.mat.G, e.sec, L, e.shear, e.kflex)
            kg = T.T @ kl @ T
            if e.mass:
                mg = T.T @ beam_mass_local(e.mat.rho, e.sec, L, lumped) @ T
            else:
                mg = np.zeros((12, 12))
            dofs = np.r_[DOF * e.i:DOF * e.i + 6, DOF * e.j:DOF * e.j + 6]
            rr, cc = np.meshgrid(dofs, dofs, indexing="ij")
            rows.append(rr.ravel())
            cols.append(cc.ravel())
            kv.append(kg.ravel())
            mv.append(mg.ravel())
        for s in self.springs:
            ks = self._spring_matrix(s)
            if s.j is None:
                dofs = np.r_[DOF * s.i:DOF * s.i + 6]
                ks = ks[:6, :6]
            else:
                dofs = np.r_[DOF * s.i:DOF * s.i + 6, DOF * s.j:DOF * s.j + 6]
            rr, cc = np.meshgrid(dofs, dofs, indexing="ij")
            rows.append(rr.ravel())
            cols.append(cc.ravel())
            kv.append(ks.ravel())
            mv.append(np.zeros(ks.size))
        for (nd, m, rot) in self.point_masses:
            dofs = np.r_[DOF * nd:DOF * nd + 6]
            mg = np.diag([m, m, m, rot[0], rot[1], rot[2]])
            rr, cc = np.meshgrid(dofs, dofs, indexing="ij")
            rows.append(rr.ravel())
            cols.append(cc.ravel())
            kv.append(np.zeros(36))
            mv.append(mg.ravel())
        r = np.concatenate(rows)
        c = np.concatenate(cols)
        K = sp.coo_matrix((np.concatenate(kv), (r, c)), shape=(n, n)).tocsr()
        M = sp.coo_matrix((np.concatenate(mv), (r, c)), shape=(n, n)).tocsr()
        return K, M

    def _spring_matrix(self, s: Spring) -> np.ndarray:
        if s.axial_only:
            d = self.nodes[s.j] - self.nodes[s.i]
            e = d / np.linalg.norm(d)
            kk = s.k[0] * np.outer(e, e)
            K = np.zeros((12, 12))
            K[0:3, 0:3] = kk
            K[6:9, 6:9] = kk
            K[0:3, 6:9] = -kk
            K[6:9, 0:3] = -kk
            return K
        Kt = s.R.T @ np.diag(s.k[:3]) @ s.R
        Kr = s.R.T @ np.diag(s.k[3:]) @ s.R
        K6 = np.zeros((6, 6))
        K6[:3, :3] = Kt
        K6[3:, 3:] = Kr
        K = np.zeros((12, 12))
        K[:6, :6] = K6
        K[6:, 6:] = K6
        K[:6, 6:] = -K6
        K[6:, :6] = -K6
        return K

    # ---- constraints
    def _resolve_master(self, s: int) -> int:
        m = self.rigid[s]
        seen = {s}
        while m in self.rigid:
            if m in seen:
                raise ValueError("rigid link cycle")
            seen.add(m)
            m = self.rigid[m]
        return m

    def transformation(self, fixed: np.ndarray | None = None):
        """Full u = T @ u_r. Retained dofs: all dofs of non-slave nodes minus fixed dofs."""
        n = self.ndof
        fixed_set = set() if fixed is None else set(int(x) for x in np.atleast_1d(fixed))
        slaves = set(self.rigid)
        for f in fixed_set:
            if f // DOF in slaves:
                raise ValueError("cannot fix a dof of a rigid-link slave node")
        retained = [d for d in range(n) if d // DOF not in slaves and d not in fixed_set]
        col = {d: k for k, d in enumerate(retained)}
        rows, cols, vals = [], [], []
        for d in retained:
            rows.append(d)
            cols.append(col[d])
            vals.append(1.0)
        for s in slaves:
            m = self._resolve_master(s)
            r = self.nodes[s] - self.nodes[m]
            # u_s = u_m + theta_m x r ; theta_s = theta_m
            # theta x r = [ty*rz - tz*ry, tz*rx - tx*rz, tx*ry - ty*rx]
            C = np.zeros((6, 6))
            C[:3, :3] = np.eye(3)
            C[:3, 3:] = np.array([[0, r[2], -r[1]], [-r[2], 0, r[0]], [r[1], -r[0], 0]])
            C[3:, 3:] = np.eye(3)
            for a in range(6):
                for b in range(6):
                    if C[a, b] != 0.0:
                        dm = DOF * m + b
                        if dm in col:
                            rows.append(DOF * s + a)
                            cols.append(col[dm])
                            vals.append(C[a, b])
        T = sp.coo_matrix((vals, (rows, cols)), shape=(n, len(retained))).tocsr()
        return T, np.array(retained)

    # ---- loads
    def body_force(self, M: sp.spmatrix, accel: np.ndarray) -> np.ndarray:
        """Nodal loads from a uniform acceleration field of the *supports* (inertial load = -m a ... caller
        passes the load acceleration directly, e.g. gravity (0, 0, -g))."""
        u = np.zeros(self.ndof)
        for k in range(3):
            u[k::DOF] = accel[k]
        return M @ u

    def rigid_body_modes(self) -> np.ndarray:
        """6 rigid-body displacement fields (ndof x 6) about the origin."""
        Rb = np.zeros((self.ndof, 6))
        for k in range(3):
            Rb[k::DOF, k] = 1.0
        x, y, z = self.nodes[:, 0], self.nodes[:, 1], self.nodes[:, 2]
        # rotation about x: (0, -z, y); about y: (z, 0, -x); about z: (-y, x, 0)
        Rb[1::DOF, 3] = -z
        Rb[2::DOF, 3] = y
        Rb[3::DOF, 3] = 1
        Rb[0::DOF, 4] = z
        Rb[2::DOF, 4] = -x
        Rb[4::DOF, 4] = 1
        Rb[0::DOF, 5] = -y
        Rb[1::DOF, 5] = x
        Rb[5::DOF, 5] = 1
        return Rb

    # ---- solves
    def solve_static(self, F: np.ndarray, fixed=None, elem_udl: dict[int, np.ndarray] | None = None,
                     inertia_relief: bool = False, ir_supports=None, K=None, M=None):
        """Static solve.

        F: full nodal load vector (ndof). elem_udl: element -> global distributed load (N/m, 3-vector),
        added as consistent loads and used for fixed-end corrections in stress recovery.
        inertia_relief: the model is free; loads are balanced by d'Alembert inertia of the whole mass
        (rigid-body acceleration a = (Rb' M Rb)^-1 Rb' F), then solved with the minimal ``ir_supports``
        (6 dofs giving a statically determinate support). Returns dict with u, rigid accel, reactions.
        """
        if K is None or M is None:
            K, M = self.assemble()
        F = np.array(F, float).copy()
        fe_local = {}
        if elem_udl:
            for ei, w in elem_udl.items():
                e = self.elements[ei]
                R, L = self._elem_data(e)
                fl = _fixed_end_udl(R @ np.asarray(w, float), L)
                fe_local[ei] = fl
                fg = _T12(R).T @ fl
                F[DOF * e.i:DOF * e.i + 6] += fg[:6]
                F[DOF * e.j:DOF * e.j + 6] += fg[6:]
        accel = None
        if inertia_relief:
            Rb = self.rigid_body_modes()
            Mrb = Rb.T @ (M @ Rb)
            accel = np.linalg.solve(Mrb, Rb.T @ F)  # [ax, ay, az, alpha_x, alpha_y, alpha_z] about origin
            F_in = -(M @ (Rb @ accel))
            F = F + F_in
            # inertial loads on beam self-mass are distributed; fold them into fixed-end corrections
            if ir_supports is None:
                raise ValueError("inertia relief needs ir_supports (6 dofs)")
            fixed = np.atleast_1d(ir_supports)
            for ei, e in enumerate(self.elements):
                if not e.mass:
                    continue
                R, L = self._elem_data(e)
                ai = (Rb @ accel)[DOF * e.i:DOF * e.i + 3]
                aj = (Rb @ accel)[DOF * e.j:DOF * e.j + 3]
                w = -e.mat.rho * e.sec.A * 0.5 * (ai + aj)
                fe_local[ei] = fe_local.get(ei, np.zeros(12)) + _fixed_end_udl(R @ w, L)
        T, ret = self.transformation(fixed)
        Kr = (T.T @ K @ T).tocsc()
        Fr = T.T @ F
        ur = spla.spsolve(Kr, Fr)
        u = T @ ur
        react = K @ u - F
        return {"u": u, "accel": accel, "reactions": react, "fe_local": fe_local, "F": F}

    def solve_modal(self, n_modes: int = 10, fixed=None, shift_hz: float = 0.5, K=None, M=None):
        """Generalized eigenproblem K phi = w^2 M phi (scipy.linalg.eigh). Handles free-free models and
        massless dofs through a spectral shift: solve M phi = mu (K + s M) phi, w^2 = 1/mu - s."""
        if K is None or M is None:
            K, M = self.assemble()
        T, ret = self.transformation(fixed)
        Kr = (T.T @ K @ T).toarray()
        Mr = (T.T @ M @ T).toarray()
        Kr = 0.5 * (Kr + Kr.T)
        Mr = 0.5 * (Mr + Mr.T)
        s = (2 * np.pi * shift_hz) ** 2
        nr = Kr.shape[0]
        k = min(n_modes, nr)
        mu, vec = sla.eigh(Mr, Kr + s * Mr, subset_by_index=[nr - k, nr - 1])
        order = np.argsort(mu)[::-1]
        mu, vec = mu[order], vec[:, order]
        w2 = 1.0 / mu - s
        w2 = np.where(np.abs(w2) < 1e-6 * s, 0.0, w2)
        f = np.sign(w2) * np.sqrt(np.abs(w2)) / (2 * np.pi)
        phi = T @ vec
        # mass-normalise
        for c in range(phi.shape[1]):
            mm = phi[:, c] @ (M @ phi[:, c])
            if mm > 0:
                phi[:, c] /= np.sqrt(mm)
        return f, phi

    # ---- results
    def element_forces(self, u: np.ndarray, fe_local: dict | None = None) -> np.ndarray:
        """Local end forces per element (n_el x 12), sign as nodal forces on the element."""
        out = np.zeros((len(self.elements), 12))
        for ei, e in enumerate(self.elements):
            R, L = self._elem_data(e)
            T = _T12(R)
            ue = np.r_[u[DOF * e.i:DOF * e.i + 6], u[DOF * e.j:DOF * e.j + 6]]
            f = beam_stiffness_local(e.mat.E, e.mat.G, e.sec, L, e.shear, e.kflex) @ (T @ ue)
            if fe_local and ei in fe_local:
                f = f - fe_local[ei]
            out[ei] = f
        return out

    def element_stresses(self, u: np.ndarray, fe_local: dict | None = None):
        """Returns dict with per-element arrays (n_el x 2 ends):
        vm (max von Mises around the perimeter), sigma_max / sigma_min (normal stress extremes),
        tau_max, and internal forces N, Vy, Vz, T, My, Mz per end."""
        fl = self.element_forces(u, fe_local)
        ne = len(self.elements)
        vm = np.zeros((ne, 2))
        smax = np.zeros((ne, 2))
        smin = np.zeros((ne, 2))
        taum = np.zeros((ne, 2))
        internal = np.zeros((ne, 2, 6))
        for ei, e in enumerate(self.elements):
            sec = e.sec
            pts = sec.perimeter_points()
            for end in (0, 1):
                f = fl[ei, 6 * end:6 * end + 6]
                sgn = -1.0 if end == 0 else 1.0
                N, Vy, Vz, Tq, My, Mz = sgn * f
                internal[ei, end] = (N, Vy, Vz, Tq, My, Mz)
                sig = N / sec.A + My * pts[:, 1] / sec.Iy - Mz * pts[:, 0] / sec.Iz
                tau = sec.shear_stress(pts, Vy, Vz, Tq)
                v = np.sqrt(sig**2 + 3 * tau**2)
                vm[ei, end] = v.max()
                smax[ei, end] = sig.max()
                smin[ei, end] = sig.min()
                taum[ei, end] = np.abs(tau).max()
        return {"vm": vm, "sigma_max": smax, "sigma_min": smin, "tau_max": taum, "internal": internal}

    def element_normal_stress_points(self, u: np.ndarray, fe_local: dict | None = None):
        """Signed normal stress at every perimeter point of both ends: list per element of (2, npts)."""
        fl = self.element_forces(u, fe_local)
        out = []
        for ei, e in enumerate(self.elements):
            pts = e.sec.perimeter_points()
            arr = np.zeros((2, len(pts)))
            for end in (0, 1):
                sgn = -1.0 if end == 0 else 1.0
                N, Vy, Vz, Tq, My, Mz = sgn * fl[ei, 6 * end:6 * end + 6]
                arr[end] = N / e.sec.A + My * pts[:, 1] / e.sec.Iy - Mz * pts[:, 0] / e.sec.Iz
            out.append(arr)
        return out

    def total_mass(self, M=None) -> float:
        if M is None:
            _, M = self.assemble()
        u = np.zeros(self.ndof)
        u[0::DOF] = 1.0
        return float(u @ (M @ u))
