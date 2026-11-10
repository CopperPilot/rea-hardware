"""Rockchip RK3588 application processor (FCBGA-1088, 23 x 23 mm, 0.65 mm pitch): a verified KiCad part.

1088 balls are too many for an agent to draw by hand, and one swapped ball on a BGA is a scrapped board. Rockchip's
"RK3588 Datasheet" (v1.5, 2022-08-02; v1.3 of 2022-03-28 has the same table) gives the facts this needs:

* Table 2-1 "Pin Number Order Information" (pages 19-27): every ball's name (A1..AP34); a ball's name lists its
  mux functions, last the GPIO and its reset pull (``..._GPIO1_A0_d``: d = pull-down, u = pull-up, z = none);
* Fig. 2-2 / 2-3 (top / bottom view): ball A1 at the top-left of the top view; rows A..AP (no I, O, Q, S, X, Z),
  columns 1..34;
* Fig. 2-5 (package dimension table, an image, read by eye): D = E = 23.00 mm, D1 = E1 = 21.45 mm (33 pitches),
  e = 0.65 mm, ball b = 0.36 mm (0.31-0.41), A = 1.885 mm (max 2.043), A1 = 0.25 mm, MD/ME = 34/34;
* Features: "FCBGA1088L (body: 23mm x 23mm; ball size: 0.36mm; ball pitch: 0.65mm)".

The datasheet gives no per-ball I/O type or power domain: the types here are derived from the names (``classify``)
and the IO power domains are listed per domain in the Hardware Design Guide (Table 2-7), not per ball.

The ball table lives in ``data/rockchip_rk3588.json``. ``from_pdf`` re-reads it from the datasheet (``pdftotext
-bbox``: names wrap inside their cell, and one cell runs across a page break), ``verify`` checks the two agree, checks
a second reading (``pdftotext -layout``), the grid, the ground/power counts and spot balls the Hardware Design Guide
and Rockchip's reference schematic name too; ``rea-hw ref rk3588 --verify [PDF]`` runs it.

Land pattern: the datasheet and the Hardware Design Guide give none, so IPC-7351B for a collapsing 0.36 mm ball
(land ~ 80 % of the ball): 0.30 mm round copper, non-solder-mask-defined, mask opening 0.40 mm (0.05 mm margin),
paste 1:1. That leaves 0.35 mm copper-to-copper and 0.25 mm mask web at 0.65 mm pitch.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

DATA = Path(__file__).parent / "data" / "rockchip_rk3588.json"
SYMBOL = "Rockchip-RK3588"
FOOTPRINT = "Rockchip_RK3588_FCBGA-1088_23x23mm_P0.65mm"
MODEL = "Rockchip_RK3588_FCBGA-1088.step"
PDF_URL = ("https://raw.githubusercontent.com/mfkiwl/RK3588-custom/HEAD/RK3588%E7%A1%AC%E4%BB%B6%E8%AE%BE%E8%AE%A1"
           "%E8%B5%84%E6%96%99/RK3588%20%26%20RK3588S/RK3588/01_Official%20Release/01_Common%20Document/"
           "Rockchip%20RK3588%20Datasheet%20V1.5-20220802.pdf")
SOURCE = ("Rockchip RK3588 Datasheet Rev 1.5 (2022-08-02): Table 2-1 Pin Number Order Information (pp. 19-27), "
          "Fig. 2-2/2-3 package top/bottom view (p. 17-18), Fig. 2-5 package dimension (p. 19); Rev 1.3 (2022-03-28) "
          "has the same ball table")

ROWS = ("A", "B", "C", "D", "E", "F", "G", "H", "J", "K", "L", "M", "N", "P", "R", "T", "U", "V", "W", "Y",
        "AA", "AB", "AC", "AD", "AE", "AF", "AG", "AH", "AJ", "AK", "AL", "AM", "AN", "AP")
COLS = 34
BALLS = 1088
BODY_MM = 23.0
PITCH = 0.65
SPAN = (COLS - 1) * PITCH  # D1 = E1 = 21.45 mm
BALL_MM = 0.36
HEIGHT_MM = 1.885  # A, nominal (max 2.043)
STANDOFF_MM = 0.25  # A1, nominal
SUBSTRATE_MM = 0.66  # c
PAD_MM = 0.30  # NSMD copper, IPC-7351B for a 0.36 mm collapsing ball
MASK_MARGIN = 0.05  # mask opening 0.40 mm
PACKAGE_TEXT = "FCBGA1088L (body: 23mm x 23mm; ball size: 0.36mm; ball pitch: 0.65mm)"

# Ball types derived from the names; KiCad electrical type for each.
ETYPE = {"GND": "power_in", "PWR": "power_in", "NC": "no_connect", "IO": "bidirectional", "I": "input",
         "O": "output", "AI": "input", "AO": "output", "AIO": "bidirectional", "A": "passive"}
# Counts the committed table must have (from Table 2-1).
COUNTS = {"GND": 421, "PWR": 165, "NC": 1, "GPIO": 149}
# Balls read by eye from Table 2-1, and named again by the Hardware Design Guide (M31, AM16, AA7, Y7, P31) or the
# AIoT reference schematic v1.4 (R34, M29): DDR, HDMI, USB, PCIe, clock, reset, PMIC.
SPOT = {"A1": "VSS_1", "A2": "DDR_CH1_DQ10_C", "N2": "DDR_CH0_CK_A", "U1": "DDR_CH0_DQ0_A",
        "AJ2": "HDMI_TX0_D0P/eDP_TX0_D0P", "AF6": "HDMI_RX_CLKP", "AK6": "USB20_HOST0_DP",
        "AL12": "TYPEC0_USB20_OTG_DP", "AP14": "TYPEC0_SSTX1P/DP0_TX1P", "D32": "PCIE30_PORT0_TX0P",
        "A28": "PCIE30_PORT1_REF_CLKP", "R34": "XIN_24M", "T34": "XOUT_24M", "M31": "NPOR_u", "M29": "TVSS_d",
        "M30": "PMIC_INT_L/GPIO0_A7_u", "R32": "PMIC_SLEEP1/GPIO0_A2_d", "AM16": "SARADC_IN0_BOOT",
        "AA7": "VCCIO2_1V8", "Y7": "VCCIO2", "AD4": "NC"}

_BALL = re.compile(r"^(A[A-HJ-NP]|[A-HJ-NPRTUVWY])([1-9]|[12]\d|3[0-4])$")
_GPIO = re.compile(r"GPIO(\d)_([A-D])(\d)_+[udz]$")


@dataclass(frozen=True)
class Pad:
    number: str
    x: float
    y: float


def load() -> dict:
    """The committed table: {"pins": {"A1": ["VSS_1", "GND"], ...}, "package": {...}, "source": ...}."""
    return json.loads(DATA.read_text())


def pins() -> dict[str, tuple[str, str]]:
    return {k: (v[0], v[1]) for k, v in load()["pins"].items()}


def pins_named(name: str) -> list[str]:
    """Balls with exactly this datasheet name (e.g. "XIN_24M"), in grid order."""
    return sorted((b for b, (nm, _) in pins().items() if nm == name), key=ball_index)


def ball_index(ball: str) -> tuple[int, int]:
    """(row, column), both from 0: A1 -> (0, 0), AP34 -> (33, 33)."""
    m = _BALL.match(ball)
    if not m:
        raise ValueError(f"not an RK3588 ball id: {ball!r}")
    return ROWS.index(m.group(1)), int(m.group(2)) - 1


def ball_xy(ball: str) -> tuple[float, float]:
    """Pad centre in footprint coordinates (mm, top view, origin at the package centre, +y down as in KiCad)."""
    r, c = ball_index(ball)
    return round(c * PITCH - SPAN / 2, 4), round(r * PITCH - SPAN / 2, 4)


def classify(name: str) -> str:
    """A ball's type from its datasheet name (the datasheet lists no I/O types for the RK3588)."""
    if name == "NC":
        return "NC"
    if re.fullmatch(r"A?VSS_\d+|PLL_AVSS|DDR_CH\d_PLL_AVSS", name):
        return "GND"
    if name == "TVSS_d":
        return "I"  # test-mode input; Rockchip's reference schematic ties it to ground
    if _GPIO.search(name):
        return "IO"
    if re.search(r"(^|_|/)[AD]?V(DD|CC|PH)", name) or re.match(r"(PMUIO|EMMCIO|OSC_1V8$|PMU_0V75$)", name):
        return "PWR"
    if name.endswith("VREG") or re.search(r"REXT$|RESREF$|_ZQ_", name):
        return "A"
    if name.startswith("DDR_"):
        return "IO" if re.search(r"_(DQ\d+|DQS\d+[NP]|DM\d+)_", name) else "O"
    if name in ("XIN_24M", "NPOR_u") or name.endswith(("VBUSDET", "OTG_ID")):
        return "I"
    if name == "XOUT_24M":
        return "O"
    if name.startswith("SARADC_IN"):
        return "AI"
    if re.match(r"TYPEC\d_SS(RX|TX)", name):
        return "AO" if "_SSTX" in name else "AIO"  # SSRX lanes double as DP transmit lanes
    if re.search(r"(HDMI_TX\d_D\d|_TX_(D\d|CLK)|_TX\d?[NP]$|_TXN/|_TXP/)", name):
        return "AO"
    if re.search(r"(HDMI_RX_(CLK|D\d)|_RX_(D\d|CLK)|MIPI_CSI\d_(CLK|D)\d|_RX\d?[NP]$|_RXN/|_RXP/)", name):
        return "AI"
    return "AIO"


# ---------------------------------------------------------------- reading the PDF

def _pdftotext(pdf: Path, *args: str) -> str:
    r = subprocess.run(["pdftotext", *args, str(pdf), "-"], capture_output=True, text=True, timeout=120, check=True)
    return r.stdout


def _words(bbox_html: str) -> list[tuple[float, float, str]]:
    return [(float(a), float(b), t) for a, b, t in
            re.findall(r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="[\d.]+" yMax="[\d.]+">([^<]+)<', bbox_html)]


def _table_pages(layout_text: str) -> list[int]:
    pages = layout_text.split("\f")
    return [i for i, p in enumerate(pages, 1) if re.search(r"^\s*Pin Name\s+Pin\s+Pin Name\s+Pin\s*$", p, re.M)]


def parse_ball_table(pages_html: list[str]) -> dict[str, str]:
    """Ball -> name from Table 2-1, one ``pdftotext -bbox`` page per entry, in page order.

    The table has two (name, ball) column pairs per page under a "Pin Name Pin Pin Name Pin" header. A cell's name
    wraps onto the lines below its ball id (top-aligned), split mid-word, so a ball's name is every word in its name
    column from its own line down to the next ball's line, joined without spaces. Words above a page's first ball
    finish the last cell of the page before. The table ends at "Chapter 3"; the page footer is not part of it."""
    out: dict[str, str] = {}
    last: dict[int, str | None] = {0: None, 1: None}
    for html in pages_html:
        words = _words(html)
        rows: dict[int, list[float]] = {}
        for x, y, t in words:
            if t == "Pin":
                rows.setdefault(round(y), []).append(x)
        hy = min((y for y, xs in rows.items() if len(xs) == 4), default=None)
        if hy is None:
            raise ValueError("Table 2-1 header (Pin Name / Pin / Pin Name / Pin) not found on a table page")
        cols = sorted(rows[hy])
        stop = min([y for x, y, t in words if y > hy and (t == "Chapter" or t.startswith(("©", "Copyright")))]
                   + [1e9])
        body = [(x, y, t) for x, y, t in words if hy + 2 < y < stop - 1]
        for c in range(2):
            name_x, ball_x = cols[2 * c], cols[2 * c + 1]
            balls = sorted(((x, y, t) for x, y, t in body if abs(x - ball_x) < 3), key=lambda w: w[1])
            if not balls:
                continue

            def name_words(y0, y1, body=body, name_x=name_x, ball_x=ball_x):
                ws = [(x, y, t) for x, y, t in body if name_x - 2 <= x < ball_x - 3 and y0 <= y < y1]
                return "".join(t for _, _, t in sorted(ws, key=lambda w: (round(w[1]), w[0])))

            lead = name_words(-1, balls[0][1] - 2)
            if lead:
                if last[c] is None:
                    raise ValueError(f"text above the first ball of the table: {lead!r}")
                out[last[c]] += lead
            for i, (_, y, ball) in enumerate(balls):
                if not _BALL.match(ball):
                    raise ValueError(f"{ball!r} in the ball column is not a ball id")
                if ball in out:
                    raise ValueError(f"ball {ball} listed twice")
                nxt = balls[i + 1][1] - 2 if i + 1 < len(balls) else stop
                out[ball] = name_words(y - 2, nxt)
                if not out[ball]:
                    raise ValueError(f"ball {ball} has no name")
            last[c] = balls[-1][2]
    return out


def layout_rows(layout_text: str) -> list[tuple[str, str]]:
    """(ball, first line of its name) from ``pdftotext -layout``: a second, independent reading of Table 2-1."""
    pages = layout_text.split("\f")
    out = []
    for i in _table_pages(layout_text):
        text = pages[i - 1].split("Chapter 3")[0]
        for ln in text.splitlines():
            for m in re.finditer(r"(\S+)\s+([A-Z]{1,2}\d{1,2})(?=\s|$)", ln):
                if _BALL.match(m.group(2)) and m.group(1) not in ("Pin",):
                    out.append((m.group(2), m.group(1)))
    return out


def from_pdf(pdf: str | Path) -> dict:
    """Read Table 2-1 from the datasheet PDF (needs poppler's pdftotext)."""
    pdf = Path(pdf)
    text = _pdftotext(pdf, "-layout")
    pages = _table_pages(text)
    if not pages:
        raise ValueError("Table 2-1 (Pin Number Order Information) not found")
    html = [_pdftotext(pdf, "-f", str(p), "-l", str(p), "-bbox") for p in pages]
    names = parse_ball_table(html)
    return {"source": SOURCE, "pins": {b: [n, classify(n)] for b, n in sorted(names.items(), key=lambda kv:
                                                                                ball_index(kv[0]))},
            "_text": text, "_pages": pages}


def verify(pdf: str | Path | None = None) -> list[str]:
    """Problems with the committed ball table and footprint (empty = verified). With the datasheet PDF, also
    re-read Table 2-1 two ways and compare, and check the package line of the features list."""
    problems: list[str] = []
    table = pins()
    if len(table) != BALLS:
        problems.append(f"ball table: {len(table)} balls, not {BALLS}")
    bad = [b for b in table if not _BALL.match(b)]
    if bad:
        problems.append(f"ball table: ids off the A..AP x 1..34 grid: {bad[:10]}")
    for b, (nm, typ) in table.items():
        if classify(nm) != typ:
            problems.append(f"{b} {nm}: type {typ}, classify says {classify(nm)}")
    names = [nm for nm, _ in table.values()]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        problems.append(f"names on more than one ball: {dup[:10]}")
    types = [t for _, t in table.values()]
    have = {"GND": types.count("GND"), "PWR": types.count("PWR"), "NC": types.count("NC"),
            "GPIO": sum(1 for n in names if _GPIO.search(n))}
    for k, want in COUNTS.items():
        if have[k] != want:
            problems.append(f"{k}: {have[k]} balls, Table 2-1 has {want}")
    gpios = [_GPIO.search(n).groups() for n in names if _GPIO.search(n)]
    if len(set(gpios)) != len(gpios):
        problems.append("a GPIO appears on two balls")
    for b, want in SPOT.items():
        if table.get(b, ("?",))[0] != want:
            problems.append(f"{b} is {table.get(b, ('missing',))[0]}, the datasheet says {want}")
    pads = footprint_pads()
    xy = {(p.x, p.y) for p in pads}
    if len(pads) != BALLS or {p.number for p in pads} != set(table) or len(xy) != BALLS:
        problems.append("footprint: pads are not exactly the table's balls, one per grid point")
    lim = SPAN / 2 + 1e-6
    if any(abs(p.x) > lim or abs(p.y) > lim for p in pads):
        problems.append("footprint: a pad outside the 21.45 mm ball field")
    if {round((p.x + SPAN / 2) / PITCH, 6) % 1 for p in pads} != {0.0}:
        problems.append("footprint: a pad off the 0.65 mm grid")
    if pdf is not None:
        got = from_pdf(pdf)
        fresh = {b: tuple(v) for b, v in got["pins"].items()}
        diff = sorted(set(fresh) ^ set(table)) + [b for b in table if b in fresh and fresh[b] != table[b]]
        if diff:
            problems.append(f"Table 2-1 disagrees with the committed table on balls {diff[:10]}")
        for b, frag in layout_rows(got["_text"]):
            if not table.get(b, ("",))[0].startswith(frag):
                problems.append(f"pdftotext -layout reads {b} as {frag}...; the table says {table.get(b)}")
        if PACKAGE_TEXT not in re.sub(r"\s+", " ", got["_text"]):
            problems.append(f"the datasheet no longer says {PACKAGE_TEXT!r}")
    return problems


# ---------------------------------------------------------------- footprint

def footprint_pads() -> list[Pad]:
    return [Pad(b, *ball_xy(b)) for b in sorted(pins(), key=ball_index)]


def _f(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".")


def footprint_text(model_path: str = f"${{KIPRJMOD}}/rea_refs.3dshapes/{MODEL}") -> str:
    half = BODY_MM / 2
    cy = half + 1.0  # IPC-7351B BGA courtyard excess
    out = [f'(footprint "{FOOTPRINT}"', "  (version 20240108)", '  (generator "rea-hardware")', '  (layer "F.Cu")',
           f'  (descr "Rockchip RK3588 FCBGA-1088, 23 x 23 x 1.885 mm body, 34 x 34 grid at 0.65 mm, 0.36 mm balls; '
           f'0.30 mm NSMD pads (IPC-7351B), mask 0.40 mm. {SOURCE}")',
           '  (tags "Rockchip RK3588 FCBGA BGA 1088 0.65mm")',
           f'  (property "Reference" "U**" (at 0 {_f(-cy - 1.2)} 0) (layer "F.SilkS") '
           '(effects (font (size 1 1) (thickness 0.15))))',
           f'  (property "Value" "RK3588" (at 0 {_f(cy + 1.2)} 0) (layer "F.Fab") '
           '(effects (font (size 1 1) (thickness 0.15))))',
           "  (attr smd)"]

    def line(x1, y1, x2, y2, layer, w):
        out.append(f'  (fp_line (start {_f(x1)} {_f(y1)}) (end {_f(x2)} {_f(y2)}) (stroke (width {w}) (type solid)) '
                   f'(layer "{layer}"))')

    # fab: the body with a 1 mm chamfer at the A1 corner
    ch = 1.0
    for a, b in (((-half + ch, -half), (half, -half)), ((half, -half), (half, half)), ((half, half), (-half, half)),
                 ((-half, half), (-half, -half + ch)), ((-half, -half + ch), (-half + ch, -half))):
        line(*a, *b, "F.Fab", 0.1)
    out.append('  (fp_text user "${REFERENCE}" (at 0 0 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))')
    for a, b in (((-cy, -cy), (cy, -cy)), ((cy, -cy), (cy, cy)), ((cy, cy), (-cy, cy)), ((-cy, cy), (-cy, -cy))):
        line(*a, *b, "F.CrtYd", 0.05)
    s = half + 0.11  # silk: corner marks just outside the body, A1 corner closed off by a diagonal
    for sx in (-1, 1):
        for sy in (-1, 1):
            if (sx, sy) == (-1, -1):
                continue
            line(sx * s, sy * s, sx * (s - 2), sy * s, "F.SilkS", 0.12)
            line(sx * s, sy * s, sx * s, sy * (s - 2), "F.SilkS", 0.12)
    line(-s, -s + 2, -s, -s + ch, "F.SilkS", 0.12)
    line(-s, -s + ch, -s + ch, -s, "F.SilkS", 0.12)
    line(-s + ch, -s, -s + 2, -s, "F.SilkS", 0.12)
    out.append(f'  (fp_circle (center {_f(-s - 0.45)} {_f(-s - 0.45)}) (end {_f(-s - 0.3)} {_f(-s - 0.45)}) '
               '(stroke (width 0.3) (type solid)) (fill none) (layer "F.SilkS"))')  # A1 dot, inside the courtyard
    for p in footprint_pads():
        out.append(f'  (pad "{p.number}" smd circle (at {_f(p.x)} {_f(p.y)}) (size {_f(PAD_MM)} {_f(PAD_MM)}) '
                   f'(layers "F.Cu" "F.Paste" "F.Mask") (solder_mask_margin {_f(MASK_MARGIN)}))')
    out.append(f'  (model "{model_path}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))')
    out.append(")")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- symbol

UNITS = ("DDR0", "DDR1", "HDMI/eDP", "USB/DP", "PCIe/SATA", "MIPI", "SYS/GPIO0", "GPIO1", "GPIO2", "GPIO3",
         "GPIO4", "POWER_CORE", "POWER_IO", "GND")


def unit_of(name: str, typ: str) -> str:
    """Which symbol unit a ball belongs to."""
    if typ == "GND":
        return "GND"
    if typ == "PWR":
        return "POWER_CORE" if re.match(r"VDD_(CPU|GPU|NPU|LOGIC|VDENC)|DDR_CH", name) else "POWER_IO"
    m = _GPIO.search(name)
    if m:
        return "SYS/GPIO0" if m.group(1) == "0" else f"GPIO{m.group(1)}"
    for prefix, unit in (("DDR_CH0", "DDR0"), ("DDR_CH1", "DDR1"), ("HDMI", "HDMI/eDP"), ("TYPEC", "USB/DP"),
                         ("USB", "USB/DP"), ("PCIE", "PCIe/SATA"), ("MIPI", "MIPI")):
        if name.startswith(prefix):
            return unit
    return "SYS/GPIO0"


def symbol_name(name: str, typ: str) -> str:
    """The symbol pin name: the datasheet name, with the ball index dropped from ground and supply balls
    (VSS_12 -> VSS, VDD_GPU_3 -> VDD_GPU) so one rail is one pin, its other balls stacked under it."""
    return re.sub(r"_\d+$", "", name) if typ in ("GND", "PWR") else name


def _natural(s: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def _sort_key(unit: str, name: str) -> list:
    m = _GPIO.search(name)
    if m:  # GPIOs in bank order, after the unit's other pins
        return [1, int(m.group(1)), m.group(2), int(m.group(3))]
    if unit.startswith("DDR"):  # by sub-channel (A/B or C/D), then function
        sub = name.rsplit("_", 1)[-1] if re.search(r"_[A-D]$", name) else "Z"
        return [0, sub, *_natural(name)]
    return [0, *_natural(name)]


def symbol_units() -> dict[str, list[tuple[str, list[str], str]]]:
    """Unit -> [(pin name, balls, ball type)], in drawing order; a pin name's first ball is the visible pin."""
    table = pins()
    out: dict[str, dict[str, tuple[list[str], str]]] = {u: {} for u in UNITS}
    for ball in sorted(table, key=ball_index):
        nm, typ = table[ball]
        entry = out[unit_of(nm, typ)].setdefault(symbol_name(nm, typ), ([], typ))
        entry[0].append(ball)
    return {u: [(nm, balls, typ) for nm, (balls, typ) in sorted(pins_.items(), key=lambda kv: _sort_key(u, kv[0]))]
            for u, pins_ in out.items()}


CHAR_MM = 1.25  # KiCad's 1.27 mm stroke font is ~1.18 mm per character in these names (measured), plus slack
PIN_PITCH, PIN_LEN = 2.54, 3.81


def _snap(v: float, step: float = 2 * PIN_PITCH) -> float:
    import math

    return math.ceil(v / step - 1e-9) * step


def symbol_text() -> str:
    """A 14-unit symbol (DDR0, DDR1, HDMI/eDP, USB/DP, PCIe/SATA, MIPI, SYS/GPIO0, GPIO1-4, POWER_CORE, POWER_IO,
    GND). Every ball is one pin. Balls of one supply or ground rail are stacked: one visible pin, the rest hidden
    under it (as the SC200E's GND). GPIO units are one-sided (their mux names are long); the others split their pins
    between the two sides."""
    pins_out: list[str] = []
    bodies: list[str] = []

    def pin(typ, x, y, ang, name, num, hidden=False):
        hide = " (hide yes)" if hidden else ""
        pins_out.append(f'    (pin {typ} line (at {_f(x)} {_f(y)} {ang}) (length {PIN_LEN}){hide} '
                        f'(name "{name}" (effects (font (size 1.27 1.27)))) '
                        f'(number "{num}" (effects (font (size 1.27 1.27)))))')

    for u, (unit, entries) in enumerate(symbol_units().items(), 1):
        if unit.startswith("GPIO") or len(entries) <= 16:
            left, right = entries, []
        else:
            half = (len(entries) + 1) // 2
            left, right = entries[:half], entries[half:]
        rows = max(len(left), len(right))
        lw = max((len(nm) for nm, _, _ in left), default=0)
        rw = max((len(nm) for nm, _, _ in right), default=0)
        w = _snap(max((lw + rw) * CHAR_MM + 8, 25.4))
        top = 0.0  # every unit hangs from the origin, under the Reference and Value fields
        bottom = top - PIN_PITCH * (rows + 1)
        start = len(pins_out)
        for side, x, ang in ((left, -w / 2 - PIN_LEN, 0), (right, w / 2 + PIN_LEN, 180)):
            for i, (nm, balls, typ) in enumerate(side):
                for k, ball in enumerate(balls):
                    pin(ETYPE[typ], x, top - PIN_PITCH * (i + 1), ang, nm, ball, hidden=k > 0)
        unit_pins = pins_out[start:]
        del pins_out[start:]
        bodies.append("\n".join([
            f'  (symbol "{SYMBOL}_{u}_1"', f'    (unit_name "{unit}")',
            f'    (rectangle (start {_f(-w / 2)} {_f(top)}) (end {_f(w / 2)} {_f(bottom)}) '
            '(stroke (width 0.254) (type default)) (fill (type background)))',
            f'    (text "{unit}" (at 0 {_f(bottom + 1.27)} 0) (effects (font (size 1.27 1.27))))',
            *unit_pins, "  )"]))
    props = [
        '  (property "Reference" "U" (at 0 3.81 0) (effects (font (size 1.27 1.27))))',
        '  (property "Value" "RK3588" (at 0 1.27 0) (effects (font (size 1.27 1.27))))',
        f'  (property "Footprint" "rea_refs:{FOOTPRINT}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'  (property "Datasheet" "{PDF_URL}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '  (property "Description" "Rockchip RK3588 application processor: 4x Cortex-A76 + 4x Cortex-A55, Mali-G610, '
        '6 TOPS NPU, LPDDR4/4x/5 (2 channels), HDMI 2.1 / eDP, USB 3.1 Type-C with DP, PCIe 3.0 x4, MIPI; '
        'FCBGA-1088 23 x 23 mm, 0.65 mm pitch (not the RK3588S)" (at 0 0 0) (effects (font (size 1.27 1.27)) '
        '(hide yes)))',
        '  (property "MPN" "RK3588" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
    ]
    return "\n".join([f'(symbol "{SYMBOL}" (exclude_from_sim no) (in_bom yes) (on_board yes)', *props,
                      *bodies, "  (embedded_fonts no)", ")"])


# ---------------------------------------------------------------- 3D model and pinout

def write_step(path: Path) -> None:
    """The package as two boxes (Fig. 2-4): the 23 mm substrate on its 0.25 mm balls and the lid on it, origin at
    the footprint centre, z up from the host board. The balls are left out."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    from .quectel import write_shape

    h = BODY_MM / 2
    z1 = STANDOFF_MM + SUBSTRATE_MM
    substrate = BRepPrimAPI_MakeBox(gp_Pnt(-h, -h, STANDOFF_MM), gp_Pnt(h, h, z1)).Shape()
    s = h - 2.5
    lid = BRepPrimAPI_MakeBox(gp_Pnt(-s, -s, z1 - 0.01), gp_Pnt(s, s, HEIGHT_MM)).Shape()
    write_shape(BRepAlgoAPI_Fuse(substrate, lid).Shape(), path)


NOTES = """## Design rules (read before wiring it)

* **This is the RK3588 (FCBGA-1088, 23 x 23 mm, 0.65 mm pitch).** The RK3588S is a different 0.4 mm package with
  a different ball map: do not use this part for it.
* **Ground and supplies**: every VSS / AVSS / PLL_AVSS ball to ground (421 balls); each supply pin in the
  POWER_CORE and POWER_IO units stands for every ball of that rail (stacked, hidden under it). Rails and limits:
  datasheet Table 3-1/3-2; sequencing: Hardware Design Guide chapter 2 (Rockchip pairs it with the RK806 PMIC and
  RK860 buck converters for the big-core / GPU / NPU rails).
* **IO power domains** (Hardware Design Guide Table 2-7): PMUIO1, EMMCIO, VCCIO1, VCCIO3 are 1.8 V only; PMUIO2,
  VCCIO2, VCCIO4-6 are 1.8 V or 3.3 V. For a selectable domain feed xxx_1V8 with 1.8 V and xxx (e.g. VCCIO2, Y7)
  with the IO voltage; both from the same S0 or S3 rail.
* **NPOR_u (M31)**: the hardware reset input, active low, driven by the PMIC; 100 nF to ground at the ball.
* **XIN_24M (R34) / XOUT_24M (T34)**: the 24 MHz crystal.
* **SARADC_IN0_BOOT (AM16)**: boot-order strap (a resistor divider); shorted to ground it enters Maskrom (USB
  recovery). It cannot be used as an ADC input.
* **TVSS_d (M29)**: test input; tie to ground (Rockchip's AIoT reference schematic). **NC (AD4)**: leave open.
* **DDR**: two 32-bit channels (CH0 = sub-channels A/B, CH1 = C/D) for LPDDR4/4x/5; follow Rockchip's DDR
  templates and the Hardware Design Guide's length rules, with the ZQ resistors at the balls.
* Pin names list every mux function of a ball, last the GPIO and its reset pull (_u up, _d down, _z none).
"""


def pinout_markdown() -> str:
    table = pins()
    lines = ["# Rockchip RK3588 (FCBGA-1088, 23 x 23 mm, 0.65 mm pitch): verified ball map", "",
             f"Source: {SOURCE}.",
             f"Symbol `rea_refs:{SYMBOL}` ({len(UNITS)} units: {', '.join(UNITS)}), footprint `rea_refs:{FOOTPRINT}`. "
             "Use these: do not draw your own.", "", NOTES,
             "## Balls", "", "| Ball | Name | Type | Unit |", "|---|---|---|---|"]
    lines += [f"| {b} | {nm} | {t} | {unit_of(nm, t)} |" for b, (nm, t) in sorted(table.items(),
                                                                                    key=lambda kv: ball_index(kv[0]))]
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
