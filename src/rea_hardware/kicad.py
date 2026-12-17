"""kicad-cli wrappers and read-only board/schematic models."""

from __future__ import annotations

import math

import json
import tempfile
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import sexpr as sx


class KiCadError(RuntimeError):
    pass


def kicad_cli() -> str:
    exe = os.environ.get("REA_HW_KICAD_CLI") or shutil.which("kicad-cli")
    if not exe:
        mac = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
        if Path(mac).exists():
            return mac
        raise KiCadError("kicad-cli not found; install KiCad 10 or set REA_HW_KICAD_CLI")
    return exe


def kicad_version() -> str:
    out = subprocess.run([kicad_cli(), "--version"], capture_output=True, text=True, timeout=60)
    return out.stdout.strip()


def run_cli(*args: str, timeout: int = 900, cwd: str | Path | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run([kicad_cli(), *args], capture_output=True, text=True, timeout=timeout, cwd=cwd)
    return proc


@dataclass
class Project:
    root: Path
    pro: Path
    sch: Path
    pcb: Path

    @property
    def name(self) -> str:
        return self.pro.stem


def find_project(workspace: str | Path) -> Project:
    ws = Path(workspace)
    candidates = sorted(
        p for p in (ws / "hardware" if (ws / "hardware").exists() else ws).rglob("*.kicad_pro")
        if not any(part.startswith(".") or part in {"build", "runs", "node_modules"} for part in p.relative_to(ws).parts)
    )
    if not candidates:
        raise KiCadError(f"no .kicad_pro under {ws}")
    pro = min(candidates, key=lambda p: len(p.parts))
    return Project(ws, pro, pro.with_suffix(".kicad_sch"), pro.with_suffix(".kicad_pcb"))


def find_projects(workspace: str | Path, slug: str | None = None, sub_ids: list[str] | None = None) -> dict[str, Project]:
    """Main board project (shallowest .kicad_pro, or hardware/<slug>.kicad_pro) plus sub-board projects in
    hardware/<id>/."""
    ws = Path(workspace)
    out: dict[str, Project] = {}
    main = ws / "hardware" / f"{slug}.kicad_pro" if slug else None
    if main and main.exists():
        out["main"] = Project(ws, main, main.with_suffix(".kicad_sch"), main.with_suffix(".kicad_pcb"))
    else:
        try:
            out["main"] = find_project(ws)
        except KiCadError:
            pass
    for sid in sub_ids or []:
        d = ws / "hardware" / sid
        pros = sorted(d.glob("*.kicad_pro")) if d.exists() else []
        if pros:
            out[sid] = Project(ws, pros[0], pros[0].with_suffix(".kicad_sch"), pros[0].with_suffix(".kicad_pcb"))
    return out


def raw_newline_strings(path: Path) -> list[int]:
    """Line numbers where a quoted string runs on past the end of the line. KiCad writes a line break inside a
    string as \\n; a literal one makes KiCad 10 refuse the whole file ("Failed to load schematic")."""
    bad = []
    try:
        lines = Path(path).read_text().split("\n")
    except OSError:
        return bad
    for i, line in enumerate(lines, 1):
        q, k = False, 0
        while k < len(line):
            c = line[k]
            if c == "\\" and q:
                k += 2
                continue
            if c == '"':
                q = not q
            k += 1
        if q:
            bad.append(i)
    return bad


def load_hint(path: Path) -> str:
    bad = raw_newline_strings(path)
    if not bad:
        return ""
    return (f" -- {Path(path).name} has a quoted string that runs over a line break at line(s) "
            f"{', '.join(map(str, bad[:5]))}: write line breaks inside text as \\n (a literal newline makes KiCad "
            "refuse the file)")


def erc(project: Project, out: Path) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)  # desktop i18: a stale erc.json passed a mouse schematic KiCad could not load
    proc = run_cli("sch", "erc", "--format", "json", "--severity-all", "-o", str(out), str(project.sch))
    if not out.exists():
        raise KiCadError(f"ERC failed: {proc.stderr[-2000:]}{load_hint(project.sch)}")
    return json.loads(out.read_text())


def drc(project: Project, out: Path, parity: bool = True, refill: bool = True) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    args = ["pcb", "drc", "--format", "json", "--severity-all", "-o", str(out)]
    if parity:
        args.append("--schematic-parity")
    if refill:
        args.append("--refill-zones")
    proc = run_cli(*args, str(project.pcb))
    if not out.exists():
        raise KiCadError(f"DRC failed: {proc.stderr[-2000:]}")
    return json.loads(out.read_text())


def refill_zones(project: Project) -> None:
    """Refill every zone and save the fills into the .kicad_pcb (v184). The plotters (Gerbers, renders) draw the fills
    stored in the file; DRC with --refill-zones checks fresh ones. tau-zero, 16 Dec: a cleanup pass removed tracks
    after the last fill, DRC (refilled) said 0/0, the published file and its Gerbers carried the stale pours: 15
    unconnected and 723 clearance errors when opened, copper shorts in the fab zip."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "refill.json"
        proc = run_cli("pcb", "drc", "--refill-zones", "--save-board", "--format", "json", "-o", str(out),
                       str(project.pcb))
        if not out.exists():
            raise KiCadError(f"zone refill failed: {proc.stderr[-2000:]}")


def gerber_body(text: str) -> str:
    """A Gerber file without its comments and file attributes (dates, versions): two plots of the same copper
    compare equal."""
    return "\n".join(ln for ln in text.splitlines()
                     if not ln.startswith(("G04", "%TF", "%TA", "%TD", "%TO")) and ln.strip())


# The world/mesh frame puts the outline's top-left at (0, 0). kicad-cli's 3D exports use absolute file coordinates
# unless told otherwise; boards sit in the middle of their sheet (v155) with the auxiliary (drill) origin on the
# outline's top-left, so every 3D export is made relative to it. A board still at (0, 0) exports the same either way.
ORIGIN_3D = ("--drill-origin",)


def export_3d(project: Project, out: Path, fmt: str = "stl", extra: list[str] | None = None) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    args = ["pcb", "export", fmt, "-f", "-o", str(out), *ORIGIN_3D]
    if fmt in {"stl", "glb", "step", "ply"}:
        args += ["--subst-models"]
    args += list(extra or [])
    proc = run_cli(*args, str(project.pcb))
    if not out.exists():
        raise KiCadError(f"3D export {fmt} failed: {proc.stderr[-2000:]}")
    return out


def render(project: Project, out: Path, side: str = "top", width: int = 1600, height: int = 1200,
           quality: str = "basic", extra: list[str] | None = None) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    args = ["pcb", "render", "-o", str(out), "--side", side, "--width", str(width), "--height", str(height),
            "--quality", quality, *(extra or []), str(project.pcb)]
    proc = run_cli(*args)
    if not out.exists():
        raise KiCadError(f"render failed: {proc.stderr[-2000:]}")
    return out


# ----------------------------------------------------------------------------- board model


def _pad_xy(fp, x: float, y: float, rot: float) -> dict[str, tuple[float, float]]:
    """Board coordinates of a footprint's numbered pads (KiCad: y down, rotation counter-clockwise on screen)."""
    t = math.radians(rot)
    out: dict[str, tuple[float, float]] = {}
    for pad in sx.children(fp, "pad"):
        num = str(pad[1]) if len(pad) > 1 else ""
        pat = sx.child(pad, "at")
        if not num or pat is None:
            continue
        px, py = sx.num(pat, 1), sx.num(pat, 2)
        out.setdefault(num, (x + px * math.cos(t) + py * math.sin(t), y - px * math.sin(t) + py * math.cos(t)))
    return out


@dataclass
class Footprint:
    ref: str
    value: str
    lib_id: str
    x: float
    y: float
    rot: float
    layer: str
    fields: dict[str, str] = field(default_factory=dict)
    models: list[str] = field(default_factory=list)
    # (path, offset xyz, scale xyz, rotate xyz) for each model, as placed on the board
    model_xforms: list[tuple] = field(default_factory=list)
    attrs: list[str] = field(default_factory=list)
    pads: int = 0
    pad_xy: dict[str, tuple[float, float]] = field(default_factory=dict)  # numbered pads, board coordinates

    @property
    def side(self) -> str:
        return "bottom" if self.layer.startswith("B.") else "top"

    @property
    def dnp(self) -> bool:
        return "dnp" in self.attrs or self.fields.get("DNP", "").lower() in {"1", "yes", "true", "dnp"}

    @property
    def mount(self) -> str:
        if "smd" in self.attrs:
            return "smd"
        if "through_hole" in self.attrs:
            return "tht"
        return "other"

    def field_ci(self, *names: str) -> str | None:
        low = {k.lower(): v for k, v in self.fields.items()}
        for n in names:
            v = low.get(n.lower())
            if v not in (None, "", "~"):
                return v
        return None


@dataclass
class Board:
    path: Path
    footprints: list[Footprint]
    copper_layers: list[str]
    outline_bbox: tuple[float, float, float, float] | None  # xmin, ymin, xmax, ymax (KiCad coords, y down)
    thickness: float
    tracks: int
    vias: int
    zones: list[dict]
    via_sizes: list[tuple[float, float]]  # (diameter, drill)
    track_widths: list[float]
    # v185: vias that do not go F.Cu to B.Cu (blind, buried, micro): the board needs an HDI / sequential build
    partial_vias: int = 0
    sheet_mm: tuple[float, float] = (297.0, 210.0)  # the drawing sheet (paper) the board is drawn on, width x height
    aux_origin: tuple[float, float] = (0.0, 0.0)  # the auxiliary (drill/place) origin: 3D exports are made from it

    @property
    def centre(self) -> tuple[float, float] | None:
        """Centre of the board outline's bounding box, in the file's coordinates."""
        if not self.outline_bbox:
            return None
        x0, y0, x1, y1 = self.outline_bbox
        return ((x0 + x1) / 2, (y0 + y1) / 2)

    @property
    def sheet_centre(self) -> tuple[float, float]:
        return (self.sheet_mm[0] / 2, self.sheet_mm[1] / 2)

    def by_ref(self) -> dict[str, Footprint]:
        return {f.ref: f for f in self.footprints}

    @property
    def size(self) -> tuple[float, float]:
        if not self.outline_bbox:
            return (0.0, 0.0)
        x0, y0, x1, y1 = self.outline_bbox
        return (x1 - x0, y1 - y0)


PAPER_MM = {"A5": (210.0, 148.0), "A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0),
            "A1": (841.0, 594.0), "A0": (1189.0, 841.0), "A": (279.4, 215.9), "B": (431.8, 279.4),
            "C": (558.8, 431.8), "D": (863.6, 558.8), "E": (1117.6, 863.6), "USLetter": (279.4, 215.9),
            "USLegal": (355.6, 215.9), "USLedger": (431.8, 279.4)}


def paper_mm(node) -> tuple[float, float]:
    """The sheet size of a `(paper ...)` node: `(paper "A4")`, `(paper "A4" portrait)`, `(paper "User" 300 200)`."""
    if not node:
        return PAPER_MM["A4"]
    name = str(node[1]) if len(node) > 1 else "A4"
    if name == "User" and len(node) > 3:
        return (float(node[2]), float(node[3]))
    w, h = PAPER_MM.get(name, PAPER_MM["A4"])
    return (h, w) if any(str(x) == "portrait" for x in node[2:]) else (w, h)


def _xy(node) -> tuple[float, float]:
    return sx.num(node, 1), sx.num(node, 2)


def load_board(pcb: str | Path) -> Board:
    root = sx.load(pcb)
    fps: list[Footprint] = []
    for fp in sx.children(root, "footprint"):
        at = sx.child(fp, "at")
        ref = sx.prop(fp, "Reference") or ""
        fields = {}
        for p in sx.children(fp, "property"):
            if len(p) > 2:
                fields[str(p[1])] = str(p[2])
        attr = sx.child(fp, "attr")
        attrs = [str(a) for a in attr[1:]] if attr else []
        if sx.child(fp, "dnp") is not None and sx.value(sx.child(fp, "dnp")) in ("yes", None):
            attrs.append("dnp")
        models = [str(m[1]) for m in sx.children(fp, "model") if len(m) > 1]
        xforms = [(str(m[1]), *(_xyz(m, k, d) for k, d in (("offset", 0.0), ("scale", 1.0), ("rotate", 0.0))))
                  for m in sx.children(fp, "model") if len(m) > 1]
        fps.append(
            Footprint(
                ref=ref,
                value=sx.prop(fp, "Value") or "",
                lib_id=str(sx.value(fp, 1, "")),
                x=sx.num(at, 1),
                y=sx.num(at, 2),
                rot=sx.num(at, 3, 0.0),
                layer=str(sx.value(sx.child(fp, "layer"), 1, "F.Cu")),
                fields=fields,
                models=models,
                model_xforms=xforms,
                attrs=attrs,
                pads=sum(1 for _ in sx.children(fp, "pad")),
                pad_xy=_pad_xy(fp, sx.num(at, 1), sx.num(at, 2), sx.num(at, 3, 0.0)),
            )
        )

    layers = []
    layers_node = sx.child(root, "layers")
    if layers_node:
        for item in layers_node[1:]:
            if isinstance(item, list) and len(item) > 2 and str(item[1]).endswith(".Cu"):
                layers.append(str(item[1]))

    thickness = sx.num(sx.child(sx.child(root, "general") or [], "thickness"), 1, 1.6)

    xs, ys = [], []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly"):
        for g in sx.children(root, kind):
            if sx.value(sx.child(g, "layer"), 1) != "Edge.Cuts":
                continue
            for key in ("start", "end", "mid", "center"):
                n = sx.child(g, key)
                if n:
                    x, y = _xy(n)
                    xs.append(x)
                    ys.append(y)
            if kind == "gr_circle":
                c, e = sx.child(g, "center"), sx.child(g, "end")
                if c and e:
                    cx, cy = _xy(c)
                    r = ((cx - sx.num(e, 1)) ** 2 + (cy - sx.num(e, 2)) ** 2) ** 0.5
                    xs += [cx - r, cx + r]
                    ys += [cy - r, cy + r]
            pts = sx.child(g, "pts")
            if pts:
                for xy in sx.children(pts, "xy"):
                    x, y = _xy(xy)
                    xs.append(x)
                    ys.append(y)
    bbox = (min(xs), min(ys), max(xs), max(ys)) if xs else None

    vias = list(sx.children(root, "via"))
    segs = list(sx.children(root, "segment")) + list(sx.children(root, "arc"))
    zones = []
    for z in sx.children(root, "zone"):
        layer = sx.child(z, "layer")
        layers_z = sx.child(z, "layers")
        zl = [str(layer[1])] if layer else [str(x) for x in (layers_z[1:] if layers_z else [])]
        zones.append({"net": sx.zone_net(z), "layers": zl})
    return Board(
        path=Path(pcb),
        footprints=fps,
        copper_layers=layers,
        outline_bbox=bbox,
        sheet_mm=paper_mm(sx.child(root, "paper")),
        aux_origin=_xy(sx.child(sx.child(root, "setup") or [], "aux_axis_origin")) if sx.child(sx.child(root, "setup") or [], "aux_axis_origin") else (0.0, 0.0),
        thickness=thickness,
        tracks=len(segs),
        vias=len(vias),
        zones=zones,
        via_sizes=[(sx.num(sx.child(v, "size")), sx.num(sx.child(v, "drill"))) for v in vias],
        track_widths=[sx.num(sx.child(s, "width")) for s in segs],
        partial_vias=sum(1 for v in vias if _partial_via(v)),
    )


def _partial_via(v) -> bool:
    """A blind, buried or micro via: marked so, or its layers are not the two outer copper layers."""
    if any(str(x) in ("blind", "micro") for x in v[1:3]):
        return True
    lay = sx.child(v, "layers")
    names = [str(x) for x in lay[1:]] if lay is not None else ["F.Cu", "B.Cu"]
    return sorted(names[:1] + names[-1:]) != ["B.Cu", "F.Cu"]


@dataclass
class SchSymbol:
    ref: str
    value: str
    lib_id: str
    fields: dict[str, str]
    in_bom: bool
    dnp: bool


def load_schematic_symbols(sch: str | Path) -> list[SchSymbol]:
    """All placed symbols across the hierarchy (follows sheet files)."""
    seen: set[Path] = set()
    out: list[SchSymbol] = []

    def visit(path: Path):
        path = path.resolve()
        if path in seen or not path.exists():
            return
        seen.add(path)
        root = sx.load(path)
        for sym in sx.children(root, "symbol"):
            fields = {str(p[1]): str(p[2]) for p in sx.children(sym, "property") if len(p) > 2}
            ref = fields.get("Reference", "")
            if ref.startswith("#"):
                continue
            out.append(
                SchSymbol(
                    ref=ref,
                    value=fields.get("Value", ""),
                    lib_id=str(sx.value(sx.child(sym, "lib_id"), 1, "")),
                    fields=fields,
                    in_bom=str(sx.value(sx.child(sym, "in_bom"), 1, "yes")) == "yes",
                    dnp=str(sx.value(sx.child(sym, "dnp"), 1, "no")) == "yes",
                )
            )
        for sheet in sx.children(root, "sheet"):
            fn = None
            for p in sx.children(sheet, "property"):
                if len(p) > 2 and p[1] in ("Sheetfile", "Sheet file"):
                    fn = p[2]
            if fn:
                visit(path.parent / fn)

    visit(Path(sch))
    return out


def project_rules(pro: str | Path) -> tuple[dict, dict]:
    data = json.loads(Path(pro).read_text())
    ds = data.get("board", {}).get("design_settings", {})
    return ds.get("rules", {}), ds.get("rule_severities", {})


def resolve_model_path(model: str, project_dir: Path) -> Path | None:
    """Expand ${KICADn_3DMODEL_DIR}/${KIPRJMOD} style paths to a file on disk."""
    env = dict(os.environ)
    env.setdefault("KIPRJMOD", str(project_dir))
    for d in ("/usr/share/kicad/3dmodels", "/Applications/KiCad/KiCad.app/Contents/SharedSupport/3dmodels"):
        if Path(d).exists():
            for v in range(6, 12):
                env.setdefault(f"KICAD{v}_3DMODEL_DIR", d)
            break
    expanded = re.sub(r"\$\{([^}]+)\}", lambda m: env.get(m.group(1), m.group(0)), model)
    p = Path(expanded)
    if not p.is_absolute():
        p = project_dir / p
    if p.exists():
        return p
    for alt in (p.with_suffix(".step"), p.with_suffix(".wrl"), p.with_suffix(".stp")):
        if alt.exists():
            return alt
    return None


def _xyz(model_node, key: str, default: float) -> tuple[float, float, float]:
    node = sx.child(model_node, key)
    xyz = sx.child(node, "xyz") if node is not None else None
    if xyz is None:
        return (default, default, default)
    return tuple(sx.num(xyz, i, default) for i in (1, 2, 3))


def _footprint_file_models(f: Path) -> list[tuple]:
    node = sx.load(f)
    return [(str(m[1]), *(_xyz(m, k, d) for k, d in (("offset", 0.0), ("scale", 1.0), ("rotate", 0.0))))
            for m in sx.children(node, "model") if len(m) > 1]


def lcsc_footprint_models(lib_id: str, project_dir: Path | None = None) -> list[tuple] | None:
    """The model transforms an LCSC/EasyEDA footprint (project library ``lcsc``) ships with: from the untouched
    download cache when present (an agent can edit the project copy), else the project's lcsc.pretty."""
    if not lib_id.startswith("lcsc:"):
        return None
    name = lib_id.split(":", 1)[1]
    cache = Path.home() / ".cache" / "rea-hardware" / "easyeda"
    for f in sorted(cache.glob(f"*/lib.pretty/{name}.kicad_mod")) if cache.exists() else []:
        return _footprint_file_models(f)
    if project_dir is not None:
        f = Path(project_dir) / "lcsc.pretty" / f"{name}.kicad_mod"
        if f.exists():
            return _footprint_file_models(f)
    return None


def stock_footprint_models(lib_id: str) -> list[tuple] | None:
    """The model transforms a stock KiCad library footprint ships with, or None if it is not a stock footprint."""
    if ":" not in lib_id:
        return None
    lib, name = lib_id.split(":", 1)
    for root in ("/usr/share/kicad/footprints", "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints"):
        f = Path(root) / f"{lib}.pretty" / f"{name}.kicad_mod"
        if f.exists():
            node = sx.load(f)
            return [(str(m[1]), *(_xyz(m, k, d) for k, d in (("offset", 0.0), ("scale", 1.0), ("rotate", 0.0))))
                    for m in sx.children(node, "model") if len(m) > 1]
    return None
