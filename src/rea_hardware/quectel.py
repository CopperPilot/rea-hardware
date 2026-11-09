"""Quectel SC200E smart module (LTE Cat 4 + Wi-Fi + Bluetooth + GNSS, Android): a verified KiCad part.

There is no KiCad or EasyEDA library part for the SC200E (LCSC lists it without one), and agents guessing a module's
pinout was the largest source of P0 findings on the CM5 builds. Quectel's "SC200E Series Hardware Design" (v1.0,
filed with the FCC as XMR2022SC200ENA) gives the facts this needs:

* Table 7 (pin description): every pin's name and I/O type, plus the GND and RESERVED pin lists;
* Figure 2 (pin assignment, top view): where each pin sits; the LGA pads are numbered in a spiral;
* Figures 40-42 (mechanical, recommended footprint): 40.5 x 40.5 x 2.85 mm; 146 LCC pads at 1.0 mm pitch
  (0.65 mm wide, 2.25 mm long on the board, 1.0 mm of it outside the module); 124 LGA pads 1.5 mm square on a
  3.0 mm grid; four 4.5 mm square ground pads at (+-3, +-3) mm.

The pin table lives in ``data/quectel_sc200e.json`` (interface facts only). ``from_pdf`` re-reads it from the PDF and
``verify`` checks the two agree, the pin map and the interface tables agree with Table 7, and the footprint has
exactly the drawing's pads; ``rea-hw ref sc200e --verify`` runs it.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

DATA = Path(__file__).parent / "data" / "quectel_sc200e.json"
SYMBOL = "Quectel-SC200E"
FOOTPRINT = "Quectel_SC200E_LCC-LGA-274_40.5x40.5mm"
MODEL = "Quectel_SC200E.step"
PDF_URL = "https://fccid.io/m/107c72a7fc4d3d9be64202e1c7e7226c918b23eda51fc417cae380e736a02286.pdf"
SOURCE = ("Quectel SC200E Series Hardware Design v1.0 (FCC ID XMR2022SC200ENA exhibit): Table 7 pin description, "
          "Figure 2 pin assignment, Figures 40-42 mechanical dimensions and recommended footprint")

BODY_MM = 40.5
HEIGHT_MM = 2.85
PCB_MM = 1.2  # the module's own board; the shield can sits on it
LCC_PITCH = 1.0
LCC_W, LCC_L = 0.65, 2.25
LCC_OUT = 1.0  # how far a footprint LCC pad runs past the module edge
LGA_PITCH, LGA_PAD = 3.0, 1.5
GND_PAD, GND_PAD_AT = 4.5, 3.0
# Pins per side, counter-clockwise from pin 1 (top view): left top->bottom, bottom left->right, right bottom->top,
# top right->left.
SIDES = (("left", 1, 37), ("bottom", 38, 73), ("right", 74, 110), ("top", 111, 146))
# The four big ground pads (Figure 2): 271 upper left, 274 upper right, 272 lower left, 273 lower right.
GND_PADS = {271: (-1, -1), 274: (1, -1), 272: (-1, 1), 273: (1, 1)}

ETYPE = {"PI": "power_in", "PO": "power_out", "PIO": "power_in", "AI": "input", "AO": "output",
         "AIO": "bidirectional", "DI": "input", "DO": "output", "DIO": "bidirectional", "OD": "open_collector",
         "GND": "power_in", "RESERVED": "no_connect"}

_TYPES = r"(PIO|PI|PO|AIO|AI|AO|DIO|DI|DO|OD)"


@dataclass(frozen=True)
class Pad:
    number: str
    x: float
    y: float
    w: float
    h: float
    shape: str  # "roundrect" (LCC) or "rect" (LGA, ground)


def load() -> dict:
    """The committed pin table: {"pins": {"1": ["VBAT", "PIO"], ...}, "lga_grid": [[...], ...], "source": ...}."""
    return json.loads(DATA.read_text())


def pins() -> dict[int, tuple[str, str]]:
    return {int(k): (v[0], v[1]) for k, v in load()["pins"].items()}


def pins_named(name: str) -> list[int]:
    return sorted(n for n, (nm, _) in pins().items() if nm == name)


# ---------------------------------------------------------------- reading the PDF

def _nums(text: str) -> list[int]:
    out: list[int] = []
    for a in re.findall(r"\d+(?:\s*[–-]\s*\d+)?", text):
        if re.search("[–-]", a):
            lo, hi = map(int, re.split(r"\s*[–-]\s*", a))
            out += range(lo, hi + 1)
        else:
            out.append(int(a))
    return out


def parse_pin_table(layout_text: str) -> dict[int, tuple[str, str]]:
    """Pin number -> (name, I/O type) from Table 7 of ``pdftotext -layout`` output.

    The table's rows come in three shapes: ``NAME  12, 13  DIO``; a name too long for its column, wrapped onto the
    lines above and below a row with an empty name cell (``SENSOR_I2C_`` / ``SCL``); and a pin list wrapped round
    the name line (VBAT: ``1, 2,`` above, ``145, 146`` below). The GND and RESERVED lists follow the table."""
    lines = layout_text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("Table 7: Pin Description")
                 and "...." not in ln)
    end = next(i for i, ln in enumerate(lines) if i > start and ln.startswith("RESERVED  ")) + 1
    rows = lines[start:end]
    found: dict[int, list[tuple[str, str]]] = {}
    row = re.compile(r"^([A-Z][A-Z0-9_/]*)?(\s+)(\d[\d, –-]*?)\s+" + _TYPES + r"(\s|$)")
    bare = re.compile(r"^([A-Z][A-Z0-9_/]*)\s+" + _TYPES + r"(\s|$)")
    numbers_only = re.compile(r"^(\s*)(\d+(?:,\s*\d+)*,?)(\s|$)")
    # Pass 1: rows whose pin list wraps round the name line (VBAT) claim those number lines first.
    claimed: set[int] = set()
    for i, ln in enumerate(rows):
        m2 = bare.match(ln)
        if not m2 or row.match(ln):
            continue
        for j in (i - 1, i + 1, i - 2, i + 2):
            mm = numbers_only.match(rows[j]) if 0 <= j < len(rows) else None
            if mm and 10 <= len(mm.group(1)) <= 20 and j not in claimed:
                claimed.add(j)
                for n in _nums(mm.group(2)):
                    found.setdefault(n, []).append((m2.group(1), m2.group(2)))
    # Pass 2: ordinary rows, plus pin numbers wrapped onto the line above or below in the pin column.
    for i, ln in enumerate(rows):
        m = row.match(ln)
        if not m:
            continue
        name, col, ns, typ = m.group(1), m.start(3), _nums(m.group(3)), m.group(4)
        if not name:  # the name wrapped onto the lines above and below
            up = rows[i - 1].split()[0] if i and rows[i - 1][:1].strip() else ""
            dn = rows[i + 1].split()[0] if i + 1 < len(rows) and rows[i + 1][:1].strip() else ""
            name = up + dn
            if not name:
                continue
        for j in (i - 1, i + 1):
            mm = numbers_only.match(rows[j]) if 0 <= j < len(rows) and j not in claimed else None
            if mm and abs(len(mm.group(1)) - col) <= 3:
                ns += _nums(mm.group(2))
        for n in ns:
            found.setdefault(n, []).append((name, typ))
    g = next(i for i, ln in enumerate(rows) if re.match(r"^GND\s{4,}\d", ln))
    for n in _nums(" ".join(rows[g - 1:g + 2]).replace("GND", "")):
        found.setdefault(n, []).append(("GND", "GND"))
    r = next(i for i, ln in enumerate(rows) if ln.startswith("RESERVED  "))
    for n in _nums(rows[r].replace("RESERVED", "")):
        found.setdefault(n, []).append(("RESERVED", "RESERVED"))
    clash = {n: v for n, v in found.items() if len({x[0] for x in v}) > 1}
    if clash:
        raise ValueError(f"pins named twice in Table 7: {clash}")
    return {n: v[0] for n, v in sorted(found.items())}


def interface_rows(layout_text: str) -> list[tuple[int, str]]:
    """(pin, name) from the per-interface tables after Table 7 (power, USB, SIM, antennas, ...): a second reading."""
    lines = layout_text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("Table 8: Power Description") and "...." not in ln)
    row = re.compile(r"^([A-Z][A-Z0-9_/]+)\s+(\d{1,3}(?:,\s*\d{1,3})*)\s+" + _TYPES + r"(\s|$)")
    out = []
    for ln in lines[start:]:
        m = row.match(ln)
        if m:
            out += [(n, m.group(1)) for n in map(int, re.findall(r"\d+", m.group(2))) if n <= 274]
    return out


def _words(bbox_html: str) -> list[tuple[float, float, str]]:
    return [((float(a) + float(c)) / 2, (float(b) + float(d)) / 2, t) for a, b, c, d, t in
            re.findall(r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]+)<', bbox_html)]


def _clusters(values: list[float], gap: float) -> list[float]:
    vs = sorted(values)
    groups = [[vs[0]]]
    for v in vs[1:]:
        (groups[-1].append(v) if v - groups[-1][-1] < gap else groups.append([v]))
    return [sum(g) / len(g) for g in groups]


def parse_lga_grid(bbox_html: str) -> list[list[int | None]]:
    """The 12 x 12 LGA grid (top view, row 0 at the top) from Figure 2's ``pdftotext -bbox`` words: each pad's
    number sits at the top of its cell, above its name (a name may contain digits, e.g. GPIO_100)."""
    words = [(x, y, int(t)) for x, y, t in _words(bbox_html) if re.fullmatch(r"\d{1,3}", t) and 147 <= int(t) <= 270]
    first: dict[int, tuple[float, float]] = {}
    for x, y, n in words:
        if n not in first or y < first[n][1]:
            first[n] = (x, y)
    cx = _clusters([p[0] for p in first.values()], 6)
    cy = _clusters([p[1] for p in first.values()], 6)
    if len(cx) != 12 or len(cy) != 12:
        raise ValueError(f"pin map: expected a 12 x 12 grid, found {len(cx)} x {len(cy)}")
    grid: list[list[int | None]] = [[None] * 12 for _ in range(12)]
    for n, (x, y) in first.items():
        c = min(range(12), key=lambda i: abs(cx[i] - x))
        r = min(range(12), key=lambda i: abs(cy[i] - y))
        if grid[r][c] is not None:
            raise ValueError(f"pin map: pins {grid[r][c]} and {n} in the same cell")
        grid[r][c] = n
    return grid


def lcc_label_order(bbox_html: str) -> dict[str, list[int]]:
    """LCC pin numbers along each side of Figure 2, in drawing order (left/right top->bottom, top/bottom
    left->right), to check the counter-clockwise numbering ``footprint_pads`` assumes. Only words outside the LGA
    grid count (pad names such as GPIO_86 carry digits too)."""
    lga = [(x, y) for x, y, t in _words(bbox_html) if re.fullmatch(r"\d{1,3}", t) and 147 <= int(t) <= 270]
    cx, cy = _clusters([p[0] for p in lga], 6), _clusters([p[1] for p in lga], 6)
    m = 0.6 * (cx[1] - cx[0])
    region = {"left": lambda x, y: x < cx[0] - m and cy[0] - 2 * m < y < cy[-1] + 2 * m,
              "right": lambda x, y: x > cx[-1] + m and cy[0] - 2 * m < y < cy[-1] + 2 * m,
              "top": lambda x, y: y < cy[0] - m and cx[0] - 2 * m < x < cx[-1] + 2 * m,
              "bottom": lambda x, y: y > cy[-1] + m and cx[0] - 2 * m < x < cx[-1] + 2 * m}
    out: dict[str, list[int]] = {}
    for side, lo, hi in SIDES:
        best: dict[int, float] = {}
        for x, y, t in _words(bbox_html):
            if re.fullmatch(r"\d{1,3}", t) and lo <= int(t) <= hi and region[side](x, y):
                k = y if side in ("left", "right") else x
                best.setdefault(int(t), k)
        out[side] = [n for n, _ in sorted(best.items(), key=lambda kv: kv[1])]
    return out


def _pdftotext(pdf: Path, *args: str) -> str:
    r = subprocess.run(["pdftotext", *args, str(pdf), "-"], capture_output=True, text=True, timeout=120, check=True)
    return r.stdout


def _pin_map_page(pdf: Path) -> int:
    text = _pdftotext(pdf, "-layout")
    pages = text.split("\f")
    for i, p in enumerate(pages, 1):
        if "Figure 2: Pin Assignment" in p and "...." not in p.split("Figure 2: Pin Assignment")[1][:20]:
            return i
    raise ValueError("Figure 2 (pin assignment) not found")


def from_pdf(pdf: str | Path) -> dict:
    """Read the pin table and the LGA grid from the hardware design PDF (needs poppler's pdftotext)."""
    pdf = Path(pdf)
    text = _pdftotext(pdf, "-layout")
    page = _pin_map_page(pdf)
    html = _pdftotext(pdf, "-f", str(page), "-l", str(page), "-bbox")
    return {"source": SOURCE, "pins": {str(n): list(v) for n, v in parse_pin_table(text).items()},
            "lga_grid": parse_lga_grid(html), "_text": text, "_html": html}


def verify(pdf: str | Path | None = None) -> list[str]:
    """Problems with the committed pin table and footprint (empty = verified). With a PDF, also re-read it and
    compare: Table 7, the interface tables, the pin map's LGA grid and the LCC numbering direction."""
    data = load()
    problems: list[str] = []
    table = {int(k): tuple(v) for k, v in data["pins"].items()}
    missing = [n for n in range(1, 275) if n not in table]
    if missing or len(table) != 274:
        problems.append(f"pin table: {len(table)} pins, missing {missing[:10]}")
    pads = {p.number: p for p in footprint_pads()}
    if sorted(map(int, pads)) != list(range(1, 275)):
        problems.append("footprint: pads are not exactly 1..274")
    if pdf is not None:
        got = from_pdf(pdf)
        fresh = {int(k): tuple(v) for k, v in got["pins"].items()}
        diff = [n for n in range(1, 275) if fresh.get(n) != table.get(n)]
        if diff:
            problems.append(f"Table 7 disagrees with the committed table on pins {diff[:10]}")
        for n, name in interface_rows(got["_text"]):
            if table.get(n, ("?",))[0] != name:
                problems.append(f"interface table names pin {n} {name}; Table 7 says {table.get(n)}")
        if got["lga_grid"] != data["lga_grid"]:
            problems.append("Figure 2's LGA grid disagrees with the committed grid")
        order = lcc_label_order(got["_html"])
        expect = {"left": list(range(1, 38)), "bottom": list(range(38, 74)),
                  "right": list(range(110, 73, -1)), "top": list(range(146, 110, -1))}
        for side, want in expect.items():
            have = order.get(side, [])
            if have and have != [n for n in want if n in have]:
                problems.append(f"Figure 2's {side} side runs {have[:5]}..., not {want[:5]}...")
    return problems


# ---------------------------------------------------------------- footprint

def footprint_pads() -> list[Pad]:
    """Every pad in footprint coordinates (mm, top view, origin at the module centre, +y down as in KiCad)."""
    half = BODY_MM / 2
    c = half + LCC_OUT - LCC_L / 2  # LCC pad centre, from the module centre
    out: list[Pad] = []
    for side, lo, hi in SIDES:
        n = hi - lo + 1
        span = (n - 1) * LCC_PITCH
        for i, num in enumerate(range(lo, hi + 1)):
            t = -span / 2 + i * LCC_PITCH
            if side == "left":
                out.append(Pad(str(num), -c, t, LCC_L, LCC_W, "roundrect"))
            elif side == "bottom":
                out.append(Pad(str(num), t, c, LCC_W, LCC_L, "roundrect"))
            elif side == "right":
                out.append(Pad(str(num), c, -t, LCC_L, LCC_W, "roundrect"))
            else:
                out.append(Pad(str(num), -t, -c, LCC_W, LCC_L, "roundrect"))
    grid = load()["lga_grid"]
    for r, row in enumerate(grid):
        for col, num in enumerate(row):
            if num is not None:
                out.append(Pad(str(num), (col - 5.5) * LGA_PITCH, (r - 5.5) * LGA_PITCH, LGA_PAD, LGA_PAD, "rect"))
    for num, (sx, sy) in GND_PADS.items():
        out.append(Pad(str(num), sx * GND_PAD_AT, sy * GND_PAD_AT, GND_PAD, GND_PAD, "rect"))
    return out


def _f(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".")


def footprint_text(model_path: str = f"${{KIPRJMOD}}/rea_refs.3dshapes/{MODEL}") -> str:
    half = BODY_MM / 2
    cy = half + LCC_OUT + 0.25  # courtyard just past the pad ends
    out = [f'(footprint "{FOOTPRINT}"', "  (version 20241229)", '  (generator "rea-hardware")', '  (layer "F.Cu")',
           f'  (descr "Quectel SC200E LTE smart module, LCC+LGA 274 pads, 40.5 x 40.5 x 2.85 mm. {SOURCE}")',
           '  (tags "Quectel SC200E LCC LGA smart module LTE")',
           f'  (property "Reference" "U**" (at 0 {_f(-cy - 1.2)} 0) (layer "F.SilkS") '
           '(effects (font (size 1 1) (thickness 0.15))))',
           f'  (property "Value" "SC200E" (at 0 {_f(cy + 1.2)} 0) (layer "F.Fab") '
           '(effects (font (size 1 1) (thickness 0.15))))',
           "  (attr smd)"]

    def line(x1, y1, x2, y2, layer, w):
        out.append(f'  (fp_line (start {_f(x1)} {_f(y1)}) (end {_f(x2)} {_f(y2)}) (stroke (width {w}) (type solid)) '
                   f'(layer "{layer}"))')

    def rect(h, layer, w):
        for a, b in (((-h, -h), (h, -h)), ((h, -h), (h, h)), ((h, h), (-h, h)), ((-h, h), (-h, -h))):
            line(*a, *b, layer, w)

    rect(half, "F.Fab", 0.1)
    rect(cy, "F.CrtYd", 0.05)
    s = half + LCC_OUT + 0.15  # silk: corner marks outside the pads
    for sx in (-1, 1):
        for sy in (-1, 1):
            line(sx * s, sy * s, sx * (s - 1.2), sy * s, "F.SilkS", 0.12)
            line(sx * s, sy * s, sx * s, sy * (s - 1.2), "F.SilkS", 0.12)
    out.append(f'  (fp_circle (center {_f(-s - 0.6)} {_f(-half + 2.25)}) (end {_f(-s - 0.35)} {_f(-half + 2.25)}) '
               '(stroke (width 0.5) (type solid)) (fill none) (layer "F.SilkS"))')  # pin 1 dot
    line(-half, -half + 1.5, -half + 1.5, -half, "F.Fab", 0.1)  # pin 1 chamfer on the body
    for p in footprint_pads():
        if p.shape == "roundrect":
            out.append(f'  (pad "{p.number}" smd roundrect (at {_f(p.x)} {_f(p.y)}) (size {_f(p.w)} {_f(p.h)}) '
                       '(layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25))')
        elif p.w > 2:  # the big ground pads: paste in four windows, not one slab
            out.append(f'  (pad "{p.number}" smd rect (at {_f(p.x)} {_f(p.y)}) (size {_f(p.w)} {_f(p.h)}) '
                       '(layers "F.Cu" "F.Mask") )')
            for dx in (-1, 1):
                for dy in (-1, 1):
                    out.append(f'  (pad "" smd rect (at {_f(p.x + dx * 1.1)} {_f(p.y + dy * 1.1)}) (size 1.6 1.6) '
                               '(layers "F.Paste"))')
        else:
            out.append(f'  (pad "{p.number}" smd rect (at {_f(p.x)} {_f(p.y)}) (size {_f(p.w)} {_f(p.h)}) '
                       '(layers "F.Cu" "F.Mask" "F.Paste"))')
    out.append(f'  (model "{model_path}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))')
    out.append(")")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- symbol

# Pin groups, in order, for the two sides of the symbol (name patterns).
LEFT = [r"^VBAT$", r"^VPH_PWR$", r"^VRTC$", r"^USB_VBUS$", r"^LDO", r"^VDD_2V8$", r"^SD_LDO", r"^BAT_", r"^CBL_PWR_N$",
        r"^CHG_LED$", r"^PWRKEY$", r"^RESET_N$", r"^USB_BOOT$", r"^VOL_", r"^USB_(DP|DM|CC)", r"^USB_SS",
        r"^USIM1", r"^USIM2", r"^SD_", r"^UART", r"^DBG_", r"^MIC", r"^EAR_", r"^LINEOUT", r"^HPH_", r"^HS_DET$"]
RIGHT = [r"^ANT_", r"^GRFC", r"^GNSS", r"^DSI_", r"^LCD_", r"^PWM$", r"^TP_", r"^CSI0", r"^CSI1", r"^CAM0", r"^CAM1",
         r"^CAM2", r"^FLASH_LED$", r"^SENSOR_", r"^VIB_", r"^ADC$", r"^NFC_CLK$", r"^PMU_GPIO", r"^GPIO_"]


def _order(names: dict[str, list[int]], pats: list[str], used: set[str]) -> list[str]:
    out = []
    for pat in pats:
        hits = sorted((n for n in names if n not in used and re.search(pat, n)),
                      key=lambda s: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)])
        out += hits
        used.update(hits)
    return out


def symbol_text() -> str:
    """One-unit symbol: power, USB, SIM, SD, UART and audio on the left; antennas, display, touch, cameras and
    GPIO on the right; all 86 GND pins stacked on one bottom pin; the 14 RESERVED pins (no_connect) at the foot of
    the left side, after a gap.
    Pins with one name and several numbers (VBAT x4, USB_VBUS x2) are stacked too."""
    table = pins()
    names: dict[str, list[int]] = {}
    for n, (nm, _) in sorted(table.items()):
        names.setdefault(nm, []).append(n)
    used = {"GND", "RESERVED"}
    left, right = _order(names, LEFT, used), _order(names, RIGHT, used)
    rest = [n for n in names if n not in used]
    right += sorted(rest)
    pitch, length = 2.54, 3.81
    reserved = names["RESERVED"]
    rows = max(len(left) + 1 + len(reserved), len(right))
    w = 40.64
    top = round((rows + 1) * pitch / 2 / pitch) * pitch
    pins_out: list[str] = []

    def pin(typ, x, y, ang, name, num, hidden=False):
        hide = " (hide yes)" if hidden else ""
        pins_out.append(f'    (pin {typ} line (at {_f(x)} {_f(y)} {ang}) (length {length}){hide} '
                        f'(name "{name}" (effects (font (size 1.27 1.27)))) '
                        f'(number "{num}" (effects (font (size 1.27 1.27)))))')

    def place(side_names, x, ang):
        for i, nm in enumerate(side_names):
            y = top - pitch * (i + 1)
            for k, num in enumerate(names[nm]):
                pin(ETYPE[table[num][1]], x, y, ang, nm, num, hidden=k > 0)

    place(left, -w / 2 - length, 0)
    place(right, w / 2 + length, 180)
    bottom = top - pitch * (rows + 1)
    for k, num in enumerate(names["GND"]):
        pin("power_in", 0, bottom - length, 90, "GND", num, hidden=k > 0)
    for i, num in enumerate(reserved):
        y = top - pitch * (len(left) + 2 + i)
        pin("no_connect", -w / 2 - length, y, 0, "RESERVED", num)
    body = (f'    (rectangle (start {_f(-w / 2)} {_f(top)}) (end {_f(w / 2)} {_f(bottom)}) '
            '(stroke (width 0.254) (type default)) (fill (type background)))')
    props = [
        f'  (property "Reference" "U" (at {_f(-w / 2)} {_f(top + 1.27)} 0) (effects (font (size 1.27 1.27)) '
        '(justify left)))',
        f'  (property "Value" "SC200E" (at {_f(w / 2)} {_f(top + 1.27)} 0) (effects (font (size 1.27 1.27)) '
        '(justify right)))',
        f'  (property "Footprint" "rea_refs:{FOOTPRINT}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'  (property "Datasheet" "{PDF_URL}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '  (property "Description" "Quectel SC200E LTE Cat 4 smart module (Qualcomm QCM2290, Android 12), Wi-Fi 5, '
        'Bluetooth 5.0, GNSS; order the -EM variant for India (LTE-FDD B1/2/3/4/5/7/8/20/28, LTE-TDD B38/40/41)" '
        '(at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '  (property "MPN" "SC200EEMNA-E56-UGNDA" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '  (property "LCSC" "C9900146308" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
    ]
    return "\n".join([f'(symbol "{SYMBOL}" (exclude_from_sim no) (in_bom yes) (on_board yes)', *props,
                      f'  (symbol "{SYMBOL}_0_1"', body, "  )", f'  (symbol "{SYMBOL}_1_1"', *pins_out, "  )",
                      "  (embedded_fonts no)", ")"])


# ---------------------------------------------------------------- 3D model and pinout

def write_step(path: Path) -> None:
    """The module as two boxes: its 1.2 mm board and the shield can on it (Figure 40), origin at the footprint
    centre, z up from the host board."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    h = BODY_MM / 2
    board = BRepPrimAPI_MakeBox(gp_Pnt(-h, -h, 0), gp_Pnt(h, h, PCB_MM)).Shape()
    s = h - 0.6
    can = BRepPrimAPI_MakeBox(gp_Pnt(-s, -s, PCB_MM - 0.01), gp_Pnt(s, s, HEIGHT_MM)).Shape()
    write_shape(BRepAlgoAPI_Fuse(board, can).Shape(), path)


def write_shape(shape, path: Path) -> None:
    """Write an OCP shape as STEP, keeping OCP's transfer statistics off stdout."""
    import os
    import sys

    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    sys.stdout.flush()
    saved = os.dup(1)
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)  # OCP prints its transfer statistics straight to fd 1 (it would corrupt `rea-hw ref` JSON)
    try:
        w = STEPControl_Writer()
        w.Transfer(shape, STEPControl_AsIs)
        ok = w.Write(str(path)) == IFSelect_RetDone
    finally:
        try:
            import ctypes

            ctypes.CDLL(None).fflush(None)  # OCP writes through C stdio: flush it while fd 1 is still /dev/null
        except (OSError, AttributeError):
            pass
        os.dup2(saved, 1)
        os.close(saved)
        os.close(devnull)
    if not ok:
        raise RuntimeError(f"could not write {path}")


NOTES = """## Design rules from the hardware design (read before wiring it)

* **VBAT (pins 1, 2, 145, 146)**: 3.5-4.4 V, 3.8 V typical; the supply must deliver up to 3 A (GSM bursts).
  Put bulk capacitance and a TVS close to the pins (Quectel section 3.4); a single-cell Li-ion battery can feed it
  directly. The module charges the battery itself (USB_VBUS, BAT_P/BAT_M sense, BAT_THERM, BAT_ID).
* **PWRKEY (114)**: pull low >= 1 s to turn on (wait until VBAT has been stable for 30 ms); drive it from the power
  button through an open-drain switch, never hold it low.
* **USB_VBUS (141, 142)**: charging input, 4.0-6.0 V (5 V nominal), also powers OTG devices (500 mA).
* **(U)SIM1 (USIM1_VDD/CLK/DATA/RST/DET)**: to the nano-SIM holder with ESD protection close to the holder;
  USIM1_DET reads the holder's card-detect switch.
* **SD card**: SD_LDO21 powers the card's I/O, SD_LDO4 the card; SD_DET to the socket's detect switch.
* **Antennas**: ANT_MAIN (87) and ANT_DRX (131) are the LTE main and receive-diversity ports, ANT_WIFI/BT (77) the
  2.4/5 GHz port, ANT_GNSS (121) the GNSS port. Each is a 50 ohm line with a pi-matching network to its antenna
  (or a coax connector to it); keep them short, on a ground-referenced layer, away from the display flex.
* **Display and cameras**: DSI 4-lane (DSI_*), LCD_RST/LCD_TE, PWM for the backlight; touch on TP_I2C/TP_INT/TP_RST;
  cameras on CSI0 / CSI1 with CAMx_MCLK/RST/PWDN and CAM0/CAM1 I2C; LDO15A_1V8 / VDD_2V8 / LDO_IOVDD power them.
* **Keep all RESERVED and unused pins unconnected; connect every GND pin to ground** (Table 7 notes).
* Keep 3 mm between the module and other parts (section 8.2) for soldering and rework.
"""


def pinout_markdown() -> str:
    table = pins()
    lines = ["# Quectel SC200E (LCC+LGA 274): verified pinout", "",
             f"Source: {SOURCE}.",
             f"Symbol `rea_refs:{SYMBOL}`, footprint `rea_refs:{FOOTPRINT}`. Use these: do not draw your own.",
             "Order the SC200E-EM variant (India: LTE-FDD B1/2/3/4/5/7/8/20/28, LTE-TDD B38/40/41).", "", NOTES,
             "## Pins", "", "| Pin | Name | Type |", "|---|---|---|"]
    lines += [f"| {n} | {nm} | {t} |" for n, (nm, t) in sorted(table.items())]
    return "\n".join(lines) + "\n"


def install_into(proj: Path, models_dir: Path) -> dict:
    """Write the footprint, the STEP model and the pinout into a KiCad project; returns what the symbol step needs."""
    fp_dir = proj / "rea_refs.pretty"
    fp_dir.mkdir(exist_ok=True)
    (fp_dir / f"{FOOTPRINT}.kicad_mod").write_text(footprint_text())
    models_dir.mkdir(exist_ok=True)
    try:
        write_step(models_dir / MODEL)
    except ImportError:
        pass
    return {"symbol_block": symbol_text(), "footprint": f"rea_refs:{FOOTPRINT}", "pinout": pinout_markdown()}
