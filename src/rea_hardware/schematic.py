"""Is the schematic a drawing an engineer can read, or a netlist with symbols scattered on it?

ERC proves the connections are consistent. It says nothing about whether anyone can follow them: a sheet where every
pin ends in a net label passes ERC and reads like a parts list (pendant and band on Builder, 18 Nov). This module
reads the schematic files and measures the drawing itself:

- which pins are joined to another part by a wire, and which only by a label's name (`analyze`);
- whether the parts of each planned block sit together, apart from the other blocks, under a title (`check_plan`);
- pictures of each sheet and of each block, for the reviewer that looks at the drawing (`render`).

The plan (`rea/schematic-plan.yaml`) is written by the electrical agent before it places a symbol: the blocks, what
each is for, which sheet and where on it. The gates in `gates/schematic.py` hold the drawing to that plan.

Reading only; nothing here edits a KiCad file.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import sexpr as sx

PLAN = "rea/schematic-plan.yaml"
PAPER_MM = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594),
            "A0": (1189, 841), "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8), "D": (863.6, 558.8),
            "USLetter": (279.4, 215.9), "USLegal": (355.6, 215.9), "USLedger": (431.8, 279.4)}
TOL = 0.02  # mm: KiCad snaps to a grid, two points this close are the same point
# rotation -> (x1, y1, x2, y2): library coordinates (y up) to sheet coordinates (y down)
_ROT = {0: (1, 0, 0, -1), 90: (0, -1, -1, 0), 180: (-1, 0, 0, 1), 270: (0, 1, 1, 0)}


@dataclass
class Pin:
    ref: str
    number: str
    name: str
    xy: tuple[float, float]
    how: str = "open"  # wired | label | power | nc | open


@dataclass
class Part:
    ref: str
    value: str
    lib_id: str
    xy: tuple[float, float]
    sheet: str
    pins: list[Pin] = field(default_factory=list)
    box: tuple[float, float, float, float] = (0, 0, 0, 0)

    @property
    def power(self) -> bool:
        return self.ref.startswith("#") or self.lib_id.startswith("power:")


@dataclass
class Sheet:
    file: str
    path: Path
    paper: tuple[float, float]
    parts: list[Part] = field(default_factory=list)
    wires: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    labels: list[tuple[str, tuple[float, float]]] = field(default_factory=list)
    texts: list[tuple[str, tuple[float, float]]] = field(default_factory=list)
    no_connects: list[tuple[float, float]] = field(default_factory=list)
    boxes: int = 0  # rectangles drawn on the sheet (block frames)


def _xy(node) -> tuple[float, float]:
    return (round(sx.num(node, 1), 3), round(sx.num(node, 2), 3))


def _lib_pins(lib_symbols) -> dict[str, list[tuple[int, str, str, float, float]]]:
    """lib id -> [(unit, number, name, x, y)] with unit 0 for pins every unit has."""
    out: dict[str, list] = {}
    for sym in sx.children(lib_symbols, "symbol") if lib_symbols else []:
        pins = []
        for sub in sx.children(sym, "symbol"):
            name = str(sx.value(sub, 1, ""))
            bits = name.rsplit("_", 2)
            unit = int(bits[1]) if len(bits) == 3 and bits[1].isdigit() else 0
            for p in sx.children(sub, "pin"):
                at = sx.child(p, "at")
                pins.append((unit, str(sx.value(sx.child(p, "number"), 1, "")), str(sx.value(sx.child(p, "name"), 1, "")),
                             sx.num(at, 1), sx.num(at, 2)))
        for p in sx.children(sym, "pin"):  # pins directly on the symbol (hand-written libraries)
            at = sx.child(p, "at")
            pins.append((0, str(sx.value(sx.child(p, "number"), 1, "")), str(sx.value(sx.child(p, "name"), 1, "")),
                         sx.num(at, 1), sx.num(at, 2)))
        out[str(sx.value(sym, 1, ""))] = pins
    return out


def _place(px: float, py: float, at: tuple[float, float], rot: int, mirror: str) -> tuple[float, float]:
    x1, y1, x2, y2 = _ROT.get(int(rot) % 360, _ROT[0])
    if mirror == "x":  # flipped top to bottom
        x2, y2 = -x2, -y2
    elif mirror == "y":  # flipped left to right
        x1, y1 = -x1, -y1
    return (round(at[0] + x1 * px + y1 * py, 3), round(at[1] + x2 * px + y2 * py, 3))


def load_sheet(path: Path) -> tuple[Sheet, list[Path]]:
    root = sx.load(path)
    paper_node = sx.child(root, "paper")
    name = str(sx.value(paper_node, 1, "A4"))
    paper = (sx.num(paper_node, 2), sx.num(paper_node, 3)) if name == "User" else PAPER_MM.get(name, PAPER_MM["A4"])
    if paper_node is not None and "portrait" in [str(x) for x in paper_node[2:]]:
        paper = (paper[1], paper[0])
    sheet = Sheet(file=path.name, path=path, paper=paper)
    lib = _lib_pins(sx.child(root, "lib_symbols"))
    for sym in sx.children(root, "symbol"):
        fields = {str(p[1]): str(p[2]) for p in sx.children(sym, "property") if len(p) > 2}
        at_node = sx.child(sym, "at")
        at, rot = _xy(at_node), int(sx.num(at_node, 3))
        mirror = str(sx.value(sx.child(sym, "mirror"), 1, ""))
        unit = int(sx.num(sx.child(sym, "unit"), 1, 1))
        lib_id = str(sx.value(sx.child(sym, "lib_name"), 1, "") or sx.value(sx.child(sym, "lib_id"), 1, ""))
        part = Part(ref=fields.get("Reference", ""), value=fields.get("Value", ""),
                    lib_id=str(sx.value(sx.child(sym, "lib_id"), 1, "")), xy=at, sheet=path.name)
        for u, number, pname, px, py in lib.get(lib_id, []):
            if u in (0, unit):
                part.pins.append(Pin(part.ref, number, pname, _place(px, py, at, rot, mirror)))
        xs = [p.xy[0] for p in part.pins] + [at[0]]
        ys = [p.xy[1] for p in part.pins] + [at[1]]
        part.box = (min(xs), min(ys), max(xs), max(ys))
        sheet.parts.append(part)
    for w in sx.children(root, "wire"):
        pts = [_xy(p) for p in sx.children(sx.child(w, "pts") or [], "xy")]
        sheet.wires += list(zip(pts, pts[1:], strict=False))
    for kind in ("label", "global_label", "hierarchical_label"):
        for lab in sx.children(root, kind):
            sheet.labels.append((str(sx.value(lab, 1, "")), _xy(sx.child(lab, "at"))))
    for t in sx.children(root, "text"):
        sheet.texts.append((str(sx.value(t, 1, "")), _xy(sx.child(t, "at"))))
    for t in sx.children(root, "text_box"):
        sheet.texts.append((str(sx.value(t, 1, "")), _xy(sx.child(t, "at"))))
        sheet.boxes += 1
    sheet.boxes += sum(1 for _ in sx.children(root, "rectangle"))
    sheet.no_connects = [_xy(sx.child(n, "at")) for n in sx.children(root, "no_connect")]
    subs = []
    for sh in sx.children(root, "sheet"):
        for p in sx.children(sh, "property"):
            if len(p) > 2 and p[1] in ("Sheetfile", "Sheet file"):
                subs.append(path.parent / str(p[2]))
        for pin in sx.children(sh, "pin"):  # a sheet pin is where a wire enters the block: it counts as a label
            sheet.labels.append((str(sx.value(pin, 1, "")), _xy(sx.child(pin, "at"))))
    return sheet, subs


def load(sch: Path) -> list[Sheet]:
    """The root sheet and every sheet file under it, once each."""
    out, seen, todo = [], set(), [Path(sch)]
    while todo:
        p = todo.pop(0).resolve()
        if p in seen or not p.exists():
            continue
        seen.add(p)
        sheet, subs = load_sheet(p)
        out.append(sheet)
        todo += subs
    return out


def digest(sch: Path) -> str:
    """Changes when any sheet of the schematic changes (a review of an older drawing says nothing about this one)."""
    h = hashlib.sha256()
    for s in load(sch):
        h.update(s.path.read_bytes())
    return h.hexdigest()[:16]


def _on_segment(p, a, b) -> bool:
    (px, py), (ax, ay), (bx, by) = p, a, b
    if abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) > TOL * max(1.0, abs(bx - ax) + abs(by - ay)):
        return False
    return min(ax, bx) - TOL <= px <= max(ax, bx) + TOL and min(ay, by) - TOL <= py <= max(ay, by) + TOL


def _wire_groups(sheet: Sheet) -> tuple[list[int], int]:
    """Wires that touch, as one group each: group id per wire, and how many groups."""
    parent = list(range(len(sheet.wires)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (a, b) in enumerate(sheet.wires):
        for j in range(i):
            c, d = sheet.wires[j]
            if _on_segment(a, c, d) or _on_segment(b, c, d) or _on_segment(c, a, b) or _on_segment(d, a, b):
                parent[find(i)] = find(j)
    roots = [find(i) for i in range(len(sheet.wires))]
    return roots, len(set(roots))


def classify(sheet: Sheet) -> None:
    """Set every pin's `how`: joined to another part by a wire (or pin to pin), only by a label, only to a power
    symbol, marked not connected, or left open."""
    groups, _ = _wire_groups(sheet)

    def group_at(p) -> int | None:
        for i, (a, b) in enumerate(sheet.wires):
            if _on_segment(p, a, b):
                return groups[i]
        return None

    def same(p, q) -> bool:
        return abs(p[0] - q[0]) <= TOL and abs(p[1] - q[1]) <= TOL

    members: dict[int, dict] = {}
    direct: list[tuple[Pin, Part]] = []
    for part in sheet.parts:
        for pin in part.pins:
            g = group_at(pin.xy)
            if g is None:
                direct.append((pin, part))
                continue
            m = members.setdefault(g, {"parts": set(), "power": False, "label": False})
            (m["parts"].add(part.ref) if not part.power else m.__setitem__("power", True))
    for _name, at in sheet.labels:
        g = group_at(at)
        if g is not None:
            members.setdefault(g, {"parts": set(), "power": False, "label": False})["label"] = True
    for part in sheet.parts:
        if part.power:
            continue
        for pin in part.pins:
            g = group_at(pin.xy)
            if g is not None:
                m = members[g]
                pin.how = "wired" if len(m["parts"]) > 1 else "label" if m["label"] else "power" if m["power"] else "open"
                continue
            # no wire at the pin: something sits right on it
            touching = [o for o, op in direct if o is not pin and same(o.xy, pin.xy) and op.ref != part.ref]
            if any(not op.power for o, op in direct if o in touching):
                pin.how = "wired"
            elif any(same(at, pin.xy) for _n, at in sheet.labels):
                pin.how = "label"
            elif touching:
                pin.how = "power"
            elif any(same(at, pin.xy) for at in sheet.no_connects):
                pin.how = "nc"


def analyze(sch: Path) -> dict:
    """What the drawing looks like, in numbers. `located` is the share of pins this reader could tie to a wire, label,
    power symbol or no-connect: below ~0.85 the reader does not understand the file and its numbers mean nothing."""
    sheets = load(sch)
    out: dict = {"sheets": [], "parts": 0, "pins": {"wired": 0, "label": 0, "power": 0, "nc": 0, "open": 0},
                 "islands": [], "label_parts": []}
    for s in sheets:
        classify(s)
        parts = [p for p in s.parts if not p.power and p.pins]
        out["sheets"].append({"file": s.file, "parts": len(parts), "wires": len(s.wires), "labels": len(s.labels),
                              "texts": len(s.texts), "frames": s.boxes})
        out["parts"] += len(parts)
        for p in parts:
            hows = [pin.how for pin in p.pins]
            for h in hows:
                out["pins"][h] += 1
            joined = [h for h in hows if h in ("wired", "label", "power")]
            if len(joined) >= 2 and "wired" not in hows:
                out["islands"].append(p.ref)  # drawn on its own: nothing on the sheet shows what it belongs to
            if len(joined) >= 2 and all(h == "label" for h in joined):
                out["label_parts"].append(p.ref)
    pins = out["pins"]
    total = sum(pins.values())
    out["located"] = round(1 - pins["open"] / total, 3) if total else 1.0
    named = pins["wired"] + pins["label"]
    out["wired_share"] = round(pins["wired"] / named, 3) if named else 1.0
    out["island_share"] = round(len(out["islands"]) / out["parts"], 3) if out["parts"] else 0.0
    return out


# ---------------------------------------------------------------------------------------------------- the plan
def plan_path(workspace: Path) -> Path:
    return Path(workspace) / PLAN


def load_plan(workspace: Path, board: str = "main") -> dict | None:
    """The plan for one board: `{signal_flow, sheets, blocks}`. A product with several boards keeps one plan per
    board under `boards: {<id>: {...}}`; a single board may write its plan at the top level."""
    p = plan_path(workspace)
    if not p.exists():
        return None
    data = yaml.safe_load(p.read_text()) or {}
    if not isinstance(data, dict):
        return {}
    boards = data.get("boards")
    if isinstance(boards, dict):
        return boards.get(board) if isinstance(boards.get(board), dict) else ({} if board != "main" or not data.get("blocks") else data)
    return data


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(w, 0) * max(h, 0)


def block_boxes(sheets: list[Sheet], plan: dict) -> dict[str, tuple[str, tuple[float, float, float, float]]]:
    """Where each planned block really is: block id -> (sheet file, box around its parts)."""
    where = {p.ref: p for s in sheets for p in s.parts if not p.power}
    out = {}
    for b in plan.get("blocks") or []:
        parts = [where[r] for r in b.get("refs") or [] if r in where]
        if not parts:
            continue
        by_sheet: dict[str, list[Part]] = {}
        for p in parts:
            by_sheet.setdefault(p.sheet, []).append(p)
        sheet, ps = max(by_sheet.items(), key=lambda kv: len(kv[1]))
        out[str(b.get("id"))] = (sheet, (min(p.box[0] for p in ps), min(p.box[1] for p in ps),
                                         max(p.box[2] for p in ps), max(p.box[3] for p in ps)))
    return out


def check_plan(sch: Path, plan: dict | None) -> tuple[list[str], list[str], dict]:
    """(errors, warnings, metrics) for the drawing against its plan."""
    errors: list[str] = []
    warnings: list[str] = []
    if plan is None:
        return [f"no {PLAN}: plan the blocks before drawing (which blocks, what each is for, which sheet, where on it)"], [], {}
    blocks = plan.get("blocks") or []
    if not blocks:
        return [f"{PLAN} lists no blocks for this board"], [], {}
    sheets = load(sch)
    files = {s.file for s in sheets}
    parts = {p.ref: p for s in sheets for p in s.parts if not p.power and p.pins}
    owner: dict[str, str] = {}
    for b in blocks:
        bid = str(b.get("id") or "")
        for key in ("id", "title", "purpose", "sheet"):
            if not str(b.get(key) or "").strip():
                errors.append(f"block {bid or '?'}: `{key}` is missing")
        if b.get("sheet") and str(b["sheet"]) not in files:
            errors.append(f"block {bid}: sheet {b['sheet']} is not a sheet of this schematic ({', '.join(sorted(files))})")
        for r in b.get("refs") or []:
            if r in owner:
                errors.append(f"{r} is in two blocks ({owner[r]} and {bid})")
            owner[r] = bid
    missing = sorted(set(parts) - set(owner))
    if missing:
        errors.append(f"{len(missing)} parts are in no block of the plan: {', '.join(missing[:15])}"
                      + (" ..." if len(missing) > 15 else ""))
    gone = sorted(set(owner) - set(parts))
    if gone:
        warnings.append(f"the plan lists parts that are not on the schematic: {', '.join(gone[:12])}")
    boxes = block_boxes(sheets, plan)
    for b in blocks:
        bid = str(b.get("id") or "")
        refs = [r for r in b.get("refs") or [] if r in parts]
        if not refs:
            continue
        on = {parts[r].sheet for r in refs}
        if len(on) > 1:
            errors.append(f"block {bid} is spread over {len(on)} sheets ({', '.join(sorted(on))}): a block is drawn in one place")
        sheet = next(s for s in sheets if s.file == boxes[bid][0])
        title = str(b.get("title") or "").strip().lower()
        if title and not any(title in t.lower() for t, _ in sheet.texts):
            errors.append(f"block {bid}: its title \"{b.get('title')}\" is not written on {sheet.file} (add it as text above the block)")
    ids = list(boxes)
    for i, a in enumerate(ids):
        for c in ids[i + 1:]:
            if boxes[a][0] != boxes[c][0]:
                continue
            ba, bc = boxes[a][1], boxes[c][1]
            small = min((ba[2] - ba[0]) * (ba[3] - ba[1]), (bc[2] - bc[0]) * (bc[3] - bc[1]))
            if small > 1 and _overlap(ba, bc) / small > 0.25:
                errors.append(f"blocks {a} and {c} are drawn on top of each other on {boxes[a][0]}: give each block its own "
                              "area of the sheet")
    return errors, warnings, {"blocks": len(blocks), "sheets": len(files), "parts_in_blocks": len(set(owner) & set(parts))}


# ---------------------------------------------------------------------------------------------------- pictures
def _png(svg: Path, png: Path, width: int) -> bool:
    for cmd in (["rsvg-convert", "-w", str(width), "-b", "white", "-o", str(png), str(svg)],
                ["magick", "-density", "200", "-background", "white", str(svg), "-resize", f"{width}x", str(png)],
                ["inkscape", str(svg), "-w", str(width), "-b", "white", "-o", str(png)]):
        if shutil.which(cmd[0]):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if r.returncode == 0 and png.exists():
                return True
    return False


def render(project, out_dir: Path, plan: dict | None = None, width: int = 3600, limit: int = 14) -> list[dict]:
    """One picture of each sheet and one close-up of each planned block (or four quarters of a sheet with no plan).
    Returns `[{file, sheet, what}]`. Needs kicad-cli and an SVG rasteriser (rsvg-convert, in the build image)."""
    from PIL import Image

    from . import kicad

    Image.MAX_IMAGE_PIXELS = None
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    sheets = load(project.sch)
    shots: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        proc = kicad.run_cli("sch", "export", "svg", "--output", tmp, "--no-background-color", "--exclude-drawing-sheet",
                             str(project.sch), timeout=300)
        svgs = sorted(Path(tmp).glob("*.svg"))
        if not svgs:
            raise RuntimeError(f"kicad-cli exported no sheet: {(proc.stderr or proc.stdout)[-300:]}")
        boxes = block_boxes(sheets, plan) if plan else {}
        titles = {str(b.get("id")): str(b.get("title") or b.get("id")) for b in (plan or {}).get("blocks") or []}
        for i, s in enumerate(sheets):
            # kicad-cli names the root sheet after the project and the others "<project>-<sheet name>"
            svg = next((f for f in svgs if f.stem == s.path.stem or f.stem.endswith("-" + s.path.stem)), None)
            svg = svg or (svgs[i] if i < len(svgs) else None)
            if svg is None:
                continue
            full = Path(tmp) / f"full-{i}.png"
            if not _png(svg, full, width):
                raise RuntimeError("no SVG rasteriser found (rsvg-convert, magick or inkscape)")
            img = Image.open(full).convert("RGB")
            k = img.width / s.paper[0]  # pixels per mm
            used = [p.box for p in s.parts] or [(0, 0, *s.paper)]
            x0, y0 = min(b[0] for b in used) - 20, min(b[1] for b in used) - 20
            x1, y1 = max(b[2] for b in used) + 20, max(b[3] for b in used) + 20
            area = (max(int(x0 * k), 0), max(int(y0 * k), 0), min(int(x1 * k), img.width), min(int(y1 * k), img.height))
            sheet_img = img.crop(area)
            name = f"sheet{i + 1}-{s.path.stem}.png"
            small = sheet_img.copy()
            small.thumbnail((2200, 2200))
            small.save(out_dir / name)
            shots.append({"file": str(out_dir / name), "sheet": s.file, "what": f"the whole sheet {s.file}"})
            here = [(bid, box) for bid, (sf, box) in boxes.items() if sf == s.file]
            if here:
                for bid, (bx0, by0, bx1, by1) in here:
                    c = (max(int((bx0 - 18) * k), 0), max(int((by0 - 18) * k), 0),
                         min(int((bx1 + 18) * k), img.width), min(int((by1 + 18) * k), img.height))
                    if c[2] - c[0] < 20 or c[3] - c[1] < 20:
                        continue
                    crop = img.crop(c)
                    crop.thumbnail((1800, 1800))
                    fn = f"sheet{i + 1}-block-{''.join(ch if ch.isalnum() else '_' for ch in bid)}.png"
                    crop.save(out_dir / fn)
                    shots.append({"file": str(out_dir / fn), "sheet": s.file, "what": f"block {bid} ({titles.get(bid, bid)})"})
            else:
                w, h = sheet_img.size
                for qi, (qx, qy) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
                    crop = sheet_img.crop((int(qx * w * 0.45), int(qy * h * 0.45), int(w * (0.55 + qx * 0.45)), int(h * (0.55 + qy * 0.45))))
                    crop.thumbnail((1800, 1800))
                    fn = f"sheet{i + 1}-part{qi + 1}.png"
                    crop.save(out_dir / fn)
                    shots.append({"file": str(out_dir / fn), "sheet": s.file,
                                  "what": f"{('top', 'bottom')[qy]} {('left', 'right')[qx]} of {s.file}"})
    # every sheet first, then the close-ups, within the limit a reviewer turn can take
    shots.sort(key=lambda x: (not x["what"].startswith("the whole sheet"),))
    return shots[:limit]
