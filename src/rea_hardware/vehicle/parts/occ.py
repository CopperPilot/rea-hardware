"""Thin OpenCASCADE (OCP) layer for the bought-part models: primitives, booleans, mass properties, export.

Written straight on OCP (the CadQuery kernel, shipped as the `cad` extra: cadquery-ocp) so the parts build
wherever STEP export already works, without the full CadQuery package. Units are millimetres throughout.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from pathlib import Path

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_GTransform,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Transform,
)
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeRevol,
    BRepPrimAPI_MakeSphere,
)
from OCP.GeomAPI import GeomAPI_PointsToBSpline
from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Dir, gp_GTrsf, gp_Mat, gp_Pnt, gp_Trsf, gp_Vec

try:  # OCP >= 7.9 moved the NCollection arrays
    from OCP.OCP.collections import Array1_gp_Pnt as TColgp_Array1OfPnt
except ImportError:  # pragma: no cover
    from OCP.TColgp import TColgp_Array1OfPnt
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.StlAPI import StlAPI_Writer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_ON
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

try:
    from OCP.OCP.collections import List_TopoDS_Shape as TopTools_ListOfShape
except ImportError:  # pragma: no cover
    from OCP.TopTools import TopTools_ListOfShape

Vec3 = Sequence[float]

# OCP 7.7 exposes static downcasts as TopoDS.Face_s; OCP >= 7.9 as TopoDS.Face
_as_face = getattr(TopoDS, "Face_s", None) or TopoDS.Face
_as_edge = getattr(TopoDS, "Edge_s", None) or TopoDS.Edge


def _v(a: Vec3) -> np.ndarray:
    return np.asarray(a, dtype=float)


def _unit(a: Vec3) -> np.ndarray:
    a = _v(a)
    return a / np.linalg.norm(a)


def _perp(z: np.ndarray) -> np.ndarray:
    """Any unit vector perpendicular to z (deterministic)."""
    ref = np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0, 1.0, 0])
    x = ref - z * float(ref @ z)
    return x / np.linalg.norm(x)


def ax2(origin: Vec3 = (0, 0, 0), z: Vec3 = (0, 0, 1), x: Vec3 | None = None) -> gp_Ax2:
    zz = _unit(z)
    xx = _perp(zz) if x is None else _unit(_v(x) - zz * float(_v(x) @ zz))
    return gp_Ax2(gp_Pnt(*map(float, origin)), gp_Dir(*map(float, zz)), gp_Dir(*map(float, xx)))


# ---------------------------------------------------------------------------------------------- primitives


def cyl(r: float, h: float, base: Vec3 = (0, 0, 0), axis: Vec3 = (0, 0, 1)) -> TopoDS_Shape:
    return BRepPrimAPI_MakeCylinder(ax2(base, axis), float(r), float(h)).Shape()


def cyl_c(r: float, h: float, centre: Vec3, axis: Vec3) -> TopoDS_Shape:
    """Cylinder centred on `centre` along `axis`."""
    a = _unit(axis)
    return cyl(r, h, _v(centre) - a * h / 2, a)


def tube(ro: float, ri: float, h: float, base: Vec3 = (0, 0, 0), axis: Vec3 = (0, 0, 1)) -> TopoDS_Shape:
    if ri <= 0:
        return cyl(ro, h, base, axis)
    return cut(cyl(ro, h, base, axis), cyl(ri, h, base, axis))


def cone(r1: float, r2: float, h: float, base: Vec3 = (0, 0, 0), axis: Vec3 = (0, 0, 1)) -> TopoDS_Shape:
    return BRepPrimAPI_MakeCone(ax2(base, axis), float(r1), float(r2), float(h)).Shape()


def sphere(r: float, c: Vec3 = (0, 0, 0)) -> TopoDS_Shape:
    return BRepPrimAPI_MakeSphere(gp_Pnt(*map(float, c)), float(r)).Shape()


def box(lo: Vec3, hi: Vec3) -> TopoDS_Shape:
    lo, hi = _v(lo), _v(hi)
    d = hi - lo
    return BRepPrimAPI_MakeBox(gp_Pnt(*lo), float(d[0]), float(d[1]), float(d[2])).Shape()


def box_c(size: Vec3, centre: Vec3 = (0, 0, 0)) -> TopoDS_Shape:
    s, c = _v(size), _v(centre)
    return box(c - s / 2, c + s / 2)


def _face(pts3: Iterable[Vec3]) -> TopoDS_Shape:
    poly = BRepBuilderAPI_MakePolygon()
    for p in pts3:
        poly.Add(gp_Pnt(*map(float, p)))
    poly.Close()
    return BRepBuilderAPI_MakeFace(poly.Wire()).Face()


def prism(pts_uv: Sequence[Vec3], h: float, frame: gp_Ax2 | None = None) -> TopoDS_Shape:
    """Extrude a closed polygon (u, v) in the frame's XY plane by h along the frame's Z."""
    f = _face([(u, v, 0.0) for u, v in pts_uv])
    s = BRepPrimAPI_MakePrism(f, gp_Vec(0, 0, float(h))).Shape()
    return s if frame is None else place(s, frame)


def revolve(pts_ra: Sequence[Vec3], origin: Vec3 = (0, 0, 0), axis: Vec3 = (0, 0, 1)) -> TopoDS_Shape:
    """Revolve a closed polygon given as (radius, axial) pairs 360 degrees about `axis` through `origin`."""
    f = _face([(r, 0.0, a) for r, a in pts_ra])
    s = BRepPrimAPI_MakeRevol(f, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))).Shape()
    return place(s, ax2(origin, axis))


def pipe(points: Sequence[Vec3], ro: float, ri: float = 0.0) -> TopoDS_Shape:
    """Round tube along a polyline: straight segments plus spherical knuckles at the bends."""
    pts = [_v(p) for p in points]
    out = None
    for a, b in zip(pts[:-1], pts[1:], strict=True):
        seg = cyl(ro, float(np.linalg.norm(b - a)), a, b - a)
        out = seg if out is None else fuse(out, seg)
    for p in pts[1:-1]:
        out = fuse(out, sphere(ro, p))
    if ri > 0:
        for a, b in zip(pts[:-1], pts[1:], strict=True):
            out = cut(out, cyl(ri, float(np.linalg.norm(b - a)), a, b - a))
        for p in pts[1:-1]:
            out = cut(out, sphere(ri, p))
    return out


# ---------------------------------------------------------------------------------------------- operations


def _simplify(op) -> None:
    """Merge coplanar faces after a boolean; OCC sometimes refuses (non-joining curves), which is harmless."""
    try:
        op.SimplifyResult()
    except Exception:  # noqa: BLE001 - Standard_Failure
        pass


def fuse(*shapes: TopoDS_Shape) -> TopoDS_Shape:
    out = shapes[0]
    for s in shapes[1:]:
        op = BRepAlgoAPI_Fuse(out, s)
        _simplify(op)
        out = op.Shape()
    return out


def cut(a: TopoDS_Shape, *tools: TopoDS_Shape) -> TopoDS_Shape:
    for t in tools:
        a = BRepAlgoAPI_Cut(a, t).Shape()
    return a


def common(a: TopoDS_Shape, b: TopoDS_Shape) -> TopoDS_Shape:
    return BRepAlgoAPI_Common(a, b).Shape()


def place(shape: TopoDS_Shape, frame: gp_Ax2) -> TopoDS_Shape:
    """Map a shape modelled in the global frame onto `frame` (local XYZ -> frame axes)."""
    t = gp_Trsf()
    t.SetTransformation(gp_Ax3(frame), gp_Ax3())
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


def transform(shape: TopoDS_Shape, R: np.ndarray, t: Vec3 = (0, 0, 0)) -> TopoDS_Shape:
    """Apply x' = R x + t (R a proper rotation)."""
    tr = gp_Trsf()
    R = np.asarray(R, float)
    tt = _v(t)
    tr.SetValues(*R[0], tt[0], *R[1], tt[1], *R[2], tt[2])
    return BRepBuilderAPI_Transform(shape, tr, True).Shape()


def translate(shape: TopoDS_Shape, d: Vec3) -> TopoDS_Shape:
    return transform(shape, np.eye(3), d)


def rot(axis: Vec3, deg: float) -> np.ndarray:
    """Rotation matrix about a unit axis (right hand)."""
    k = _unit(axis)
    a = math.radians(deg)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


def mirror_y(shape: TopoDS_Shape) -> TopoDS_Shape:
    t = gp_Trsf()
    t.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)))
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


def compound(shapes: Iterable[TopoDS_Shape]) -> TopoDS_Compound:
    c = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(c)
    for s in shapes:
        b.Add(c, s)
    return c


# ---------------------------------------------------------------------------------------------- queries


def volume_props(shape: TopoDS_Shape) -> GProp_GProps:
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p)
    return p


def surface_props(shape: TopoDS_Shape) -> GProp_GProps:
    p = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, p)
    return p


def volume(shape: TopoDS_Shape) -> float:
    return volume_props(shape).Mass()


def props_arrays(p: GProp_GProps) -> tuple[float, np.ndarray, np.ndarray]:
    """(measure, centroid, inertia about the centroid per unit density) in mm units."""
    c = p.CentreOfMass()
    m = p.MatrixOfInertia()
    return (
        p.Mass(),
        np.array([c.X(), c.Y(), c.Z()]),
        np.array([[m.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)]),
    )


def bbox(shape: TopoDS_Shape) -> tuple[np.ndarray, np.ndarray]:
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    lo, hi = b.CornerMin(), b.CornerMax()
    x0, y0, z0, x1, y1, z1 = lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z()
    return np.array([x0, y0, z0]), np.array([x1, y1, z1])


def inside(shape: TopoDS_Shape, p: Vec3, tol: float = 1e-4) -> bool:
    """True if the point is inside (or on) the solid."""
    c = BRepClass3d_SolidClassifier(shape, gp_Pnt(*map(float, p)), tol)
    return c.State() in (TopAbs_IN, TopAbs_ON)


# ---------------------------------------------------------------------------------------------- export


def write_step(shapes: Sequence[TopoDS_Shape], path: Path) -> Path:
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w = STEPControl_Writer()
    if w.Transfer(compound(shapes), STEPControl_AsIs) != IFSelect_RetDone:
        raise RuntimeError(f"STEP transfer failed: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if w.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"STEP write failed: {path}")
    return path


def _mesh(shape: TopoDS_Shape, tol: float) -> None:
    BRepMesh_IncrementalMesh(shape, tol, False, 0.35, True)


def write_stl(shapes: Sequence[TopoDS_Shape], path: Path, tol: float = 0.2) -> Path:
    c = compound(shapes)
    _mesh(c, tol)
    path.parent.mkdir(parents=True, exist_ok=True)
    w = StlAPI_Writer()
    w.ASCIIMode = False
    if not w.Write(c, str(path)):
        raise RuntimeError(f"STL write failed: {path}")
    return path


def triangles(shape: TopoDS_Shape, tol: float = 0.3) -> tuple[np.ndarray, np.ndarray]:
    """Vertices (N, 3) and triangle indices (M, 3) of a meshed shape (for pyvista)."""
    _mesh(shape, tol)
    verts, tris, off = [], [], 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        face = _as_face(ex.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None:
            trsf = loc.Transformation()
            n = tri.NbNodes()
            for i in range(1, n + 1):
                p = tri.Node(i).Transformed(trsf)
                verts.append((p.X(), p.Y(), p.Z()))
            rev = face.Orientation().name == "TopAbs_REVERSED"
            for i in range(1, tri.NbTriangles() + 1):
                a, b, c = tri.Triangle(i).Get()
                tris.append((off + a - 1, off + c - 1, off + b - 1) if rev else (off + a - 1, off + b - 1, off + c - 1))
            off += n
        ex.Next()
    return np.array(verts, float).reshape(-1, 3), np.array(tris, int).reshape(-1, 3)


# ---------------------------------------------------------------------------------------------- extras


def _bspline_edge(pts: Sequence[Vec3]):
    arr = TColgp_Array1OfPnt(1, len(pts))
    for i, p in enumerate(pts, 1):
        arr.SetValue(i, gp_Pnt(*map(float, p)))
    curve = GeomAPI_PointsToBSpline(arr, 3, 8).Curve()
    return BRepBuilderAPI_MakeEdge(curve).Edge()


def spline_face(segments: Sequence[tuple[str, Sequence[Vec3]]]) -> TopoDS_Shape:
    """Planar face bounded by a closed chain of ('line'|'spline', points) segments (3D points; consecutive
    segments share end points and the last one ends on the first point)."""
    w = BRepBuilderAPI_MakeWire()
    for kind, pts in segments:
        if kind == "line":
            for a, b in zip(pts[:-1], pts[1:], strict=True):
                w.Add(BRepBuilderAPI_MakeEdge(gp_Pnt(*map(float, a)), gp_Pnt(*map(float, b))).Edge())
        else:
            w.Add(_bspline_edge(pts))
    return BRepBuilderAPI_MakeFace(w.Wire()).Face()


def revolve_profile(segments: Sequence[tuple[str, Sequence[tuple[float, float]]]], origin: Vec3 = (0, 0, 0),
                    axis: Vec3 = (0, 0, 1)) -> TopoDS_Shape:
    """Revolve a closed (radius, axial) profile made of line / spline segments 360 degrees about `axis`."""
    segs3 = [(k, [(r, 0.0, a) for r, a in pts]) for k, pts in segments]
    f = spline_face(segs3)
    s = BRepPrimAPI_MakeRevol(f, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))).Shape()
    return place(s, ax2(origin, axis))


def _bool_many(op, a: TopoDS_Shape, tools: Sequence[TopoDS_Shape]) -> TopoDS_Shape:
    args, tl = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(a)
    for t in tools:
        tl.Append(t)
    op.SetArguments(args)
    op.SetTools(tl)
    op.SetRunParallel(True)
    op.Build()
    if not op.IsDone():
        raise RuntimeError("boolean failed")
    _simplify(op)
    return op.Shape()


def cut_many(a: TopoDS_Shape, tools: Sequence[TopoDS_Shape]) -> TopoDS_Shape:
    """One boolean cut with many tools (much faster than chained cuts)."""
    return _bool_many(BRepAlgoAPI_Cut(), a, tools) if tools else a


def fuse_many(shapes: Sequence[TopoDS_Shape]) -> TopoDS_Shape:
    """One boolean fuse of many shapes."""
    return shapes[0] if len(shapes) == 1 else _bool_many(BRepAlgoAPI_Fuse(), shapes[0], shapes[1:])


def loft(sections: Sequence[Sequence[Vec3]], ruled: bool = False) -> TopoDS_Shape:
    """Solid through closed polygon sections (each a list of 3D points, same count per section)."""
    th = BRepOffsetAPI_ThruSections(True, ruled)
    for pts in sections:
        poly = BRepBuilderAPI_MakePolygon()
        for p in pts:
            poly.Add(gp_Pnt(*map(float, p)))
        poly.Close()
        th.AddWire(poly.Wire())
    th.Build()
    return th.Shape()


def scale_xyz(shape: TopoDS_Shape, sx: float, sy: float, sz: float) -> TopoDS_Shape:
    """Non-uniform scale about the origin (turns spheres into ellipsoids)."""
    g = gp_GTrsf()
    g.SetVectorialPart(gp_Mat(sx, 0, 0, 0, sy, 0, 0, 0, sz))
    return BRepBuilderAPI_GTransform(shape, g, True).Shape()


def ellipsoid(a: float, b: float, c: float, centre: Vec3 = (0, 0, 0)) -> TopoDS_Shape:
    return translate(scale_xyz(sphere(1.0), a, b, c), centre)


def fillet_all(shape: TopoDS_Shape, r: float) -> TopoDS_Shape:
    """Fillet every edge; returns the input unchanged if the kernel refuses."""
    try:
        mk = BRepFilletAPI_MakeFillet(shape)
        ex = TopExp_Explorer(shape, TopAbs_EDGE)
        while ex.More():
            mk.Add(float(r), _as_edge(ex.Current()))
            ex.Next()
        mk.Build()
        return mk.Shape() if mk.IsDone() else shape
    except Exception:  # noqa: BLE001 - OCC raises Standard_Failure subclasses
        return shape


def is_valid(shape: TopoDS_Shape) -> bool:
    from OCP.BRepCheck import BRepCheck_Analyzer

    return BRepCheck_Analyzer(shape).IsValid()


def write_step_coloured(bodies: Sequence[tuple[str, TopoDS_Shape, Sequence[float]]], path: Path,
                        name: str = "part") -> Path:
    """STEP AP214 with one named, coloured solid per body (XCAF), so CAD viewers keep the appearance."""
    from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

    doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    asm = st.NewShape()
    TDataStd_Name.Set_s(asm, TCollection_ExtendedString(name))
    for bname, shape, rgb in bodies:
        lab = st.AddShape(shape, False)
        TDataStd_Name.Set_s(lab, TCollection_ExtendedString(bname))
        col = Quantity_Color(*map(float, rgb[:3]), Quantity_TypeOfColor.Quantity_TOC_RGB)
        ct.SetColor(lab, col, XCAFDoc_ColorType.XCAFDoc_ColorSurf)
        comp = st.AddComponent(asm, lab, TopLoc_Location())
        TDataStd_Name.Set_s(comp, TCollection_ExtendedString(bname))
    st.UpdateAssemblies()
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w = STEPCAFControl_Writer()
    w.SetColorMode(True)
    w.SetNameMode(True)
    if not w.Transfer(doc, STEPControl_AsIs):
        raise RuntimeError(f"STEP transfer failed: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if w.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"STEP write failed: {path}")
    return path
