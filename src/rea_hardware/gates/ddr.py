"""board.ddr: will this board's LPDDR4/4X/5 routing work? Rockchip's rules, measured on the .kicad_pcb.

Source: RK3588 Hardware Design Guide V1.0 (Rockchip, 2022), section 3.4.3 "DRAM 电路 PCB 设计":

* 8-layer through-hole boards (3.4.3.2): Table 3-10 (LPDDR4X) / Table 3-11 (LPDDR4) give the matching rules as
  equal *delay* (ps), because outer and inner layers and vias propagate at different speeds:
  DQ/DM vs DQS of the byte <= 16 ps; CA/CS/CKE vs CK <= 16 ps; DQS_P/N <= 1 ps; CK_P/N <= 1 ps; DQS vs CK <= 40 ps.
* 10-layer HDI boards (3.4.3.1): Table 3-8 (LPDDR4X) / 3-9 (LPDDR4) give them as equal *length* (via length
  included, 3.4.3.1 item 9): DQ/DM vs DQS 25 mil; CA vs CK 40 mil; DQS_P/N 5 mil; CK_P/N 5 mil; DQS vs CK 250 mil.
  Table 3-7 (LPDDR5, 3.4.3.1.1) is the same with WCK beside DQS and DQS/WCK vs CK 200 mil.
* Impedance (all tables): DQ/DM 40 ohm +-10%, CA/CS 40 ohm +-10% (LPDDR5: 40-50), CKE 50 ohm +-10%,
  differential 80-90 ohm +-10%.
* Reference planes: 3.4.3.2 item 4 (8-layer: DQ, DQS, CA and CK all over a complete GND plane; route DDR on
  L1/L6/L8), 3.4.3.1 item 4 (HDI: CA may have one GND and one power reference), item 6 (track at least 12 mil from
  the reference plane's edge).
* Return vias: 3.4.3.2 item 2 / 3.4.3.1 item 2 (a GND via within 25 mil, centre to centre, of every signal via).
* Vias per net: the guide gives no DDR count. 3.4.3.2 item 4 routes DDR on L1/L6/L8 of the 8-layer board (at most
  one via at each end), and the other high-speed tables (3-12 to 3-14, 3.4.4-3.4.6) cap a signal at 2 vias
  ("建议不超过2个"). Default 2; ``max_vias`` on the group overrides it.

Delay conversion (ps rules): t = L * sqrt(eps_eff) / c, c = 0.299792458 mm/ps, so 3.336 * sqrt(eps_eff) ps/mm.
eps_eff is the thickness-weighted Dk of the two dielectrics around a stripline (inner layer); for a microstrip
(outer layer) Hammerstad's eps_eff = (er+1)/2 + (er-1)/2 * [(1+12h/w)^-0.5 (+0.04(1-w/h)^2 when w<h)].
A via adds the z-distance between the outermost copper layers it connects, at the Dk of the dielectric it
crosses. Package (pin) delays, which 3.4.3.2.1 also asks for, are not on the board file and are not included.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .. import hispeed
from .. import sexpr as sx
from . import Context, GateResult, NotApplicable, gate
from .electrical import is_dram_part, per_board

C_MM_PER_PS = 0.299792458
MIL = 0.0254
GUIDE = "RK3588 Hardware Design Guide V1.0"
PLANE_EDGE_MM = 12 * MIL  # 3.4.3.2 item 6 / 3.4.3.1 item 6
RETURN_VIA_MM = 25 * MIL  # 3.4.3.2 item 2
DEFAULT_MAX_VIAS = 2
Z_TOL = 0.10  # the tables' +-10%

# Rule sets. "unit" is what the matching tolerances are in: ps (delay) or mm (length incl. vias).
RULES = {
    "lp4x_pth": dict(name="LPDDR4/4X, 8-layer through-hole", src=f"{GUIDE} §3.4.3.2.1 Table 3-10 (LPDDR4: Table 3-11)",
                     unit="ps", dq_dqs=16.0, ca_ck=16.0, dqs_pn=1.0, ck_pn=1.0, dqs_ck=40.0,
                     z_dq=(40, 40), z_ca=(40, 40), z_cke=(50, 50), z_diff=(80, 90)),
    "lp4x_hdi": dict(name="LPDDR4/4X, HDI", src=f"{GUIDE} §3.4.3.1.2 Table 3-8 (LPDDR4: §3.4.3.1.3 Table 3-9)",
                     unit="mm", dq_dqs=25 * MIL, ca_ck=40 * MIL, dqs_pn=5 * MIL, ck_pn=5 * MIL, dqs_ck=250 * MIL,
                     z_dq=(40, 40), z_ca=(40, 40), z_cke=(50, 50), z_diff=(80, 90)),
    "lp5": dict(name="LPDDR5 (10-layer HDI)", src=f"{GUIDE} §3.4.3.1.1 Table 3-7",
                unit="mm", dq_dqs=25 * MIL, ca_ck=40 * MIL, dqs_pn=5 * MIL, ck_pn=5 * MIL, dqs_ck=200 * MIL,
                z_dq=(40, 40), z_ca=(40, 50), z_cke=(40, 50), z_diff=(80, 90)),
}

# v184+ (tau-zero, 16 Dec): a second published LPDDR4 rule set, for SoCs whose controller trains per bit and runs
# LPDDR4 at up to 3200 MT/s. TI SPRAD06C "AM62x, AM62Lx DDR Board Design and Layout Guidelines" (rev C, Mar 2025):
# Table 3-6 (CK0 and ADDR_CTRL): CK P/N skew <= 0.75 ps (LP4_ACRS3), ADDR_CTRL vs CK -312.5..312.5 ps (LP4_ACRS6),
# <= 3 vias per trace, via count difference <= 1 (ACRS7/9); Table 3-7 (data): DQS P/N skew <= 1.5 ps (LP4_DRS4),
# skew across DQS and its byte <= 150 ps (DRS5), shortest DQ/DM >= DQS - 49 ps (DRS6), CK vs DQS 0..3 tCK (DRS3),
# <= 2 vias per trace, via count difference 0 (DRS7/9). TI's limits include the SoC package delay (not on the board
# file, not included here). A spec selects it with `electrical.ddr_rules: ti-am62x` and says why in its source.
NAMED_RULES = {
    "ti-am62x": dict(name="LPDDR4, TI AM62x guide (per-bit trained controller, <= 3200 MT/s)",
                     src="TI SPRAD06C Tables 3-6/3-7", unit="ps", dq_dqs=49.0, dq_lo=49.0, lane_spread=150.0,
                     ca_ck=312.5, dqs_pn=1.5, ck_pn=0.75, dqs_ck=3 * 625.0, ck_leads_dqs=True,
                     data_via_diff=0, ca_via_diff=1,
                     # LP4_ACRS10-14 / LP4_DRS10-13: centre-to-centre spacing in track widths; notes 7/10: down to
                     # 2w for up to 500 mil of a net's routed length, near its ends
                     space_same=3.0, space_other=5.0, space_min=2.0, space_relax_mm=12.7,
                     return_via_mm=250 * MIL,  # 3.13: GND vias within +-250 mil of every layer transition
                     z_dq=(40, 40), z_ca=(40, 40), z_cke=(40, 40), z_diff=(80, 80)),
}
# v255 (tau-zero 6-layer DDR3L, 19 Dec): DDR3/DDR3L point-to-point, one x16 rank. Micron TN-41-13 rev B (DDR3
# Point-to-Point Design Support, "Trace Length Matching") budgets matching as a share of the timing budget: 1% of the
# clock period is +-1 mm at 800 MHz, "most designs tolerate a much greater variation", via counts kept equal (up to
# 20 ps a via). This set allocates 3.5% of the 1600 MT/s bit time (625 ps) to DQ/DM vs their DQS (+-22 ps) and 3.5%
# of the 800 MHz clock period to command/address/control vs CK (+-44 ps), P/N within 2 ps, DQS vs CK within the
# no-leveling tDQSS window (+-0.25 tCK, 312 ps). Geometry from the Allwinner H616 hardware design guide v1.0 (DRAM
# section): 50 ohm single-ended at a 2W gap (3w centre to centre), 100 ohm pairs, at most two vias, top traces
# over GND and bottom traces over the VCC-DRAM plane (a DDR-supply reference is allowed).
NAMED_RULES["micron-tn4113-ddr3"] = dict(
    name="DDR3/DDR3L point-to-point (Micron TN-41-13 budget, Allwinner H616 guide geometry)",
    src="Micron TN-41-13 rev B; Allwinner H616 HW design guide v1.0", unit="ps",
    dq_dqs=22.0, ca_ck=44.0, dqs_pn=2.0, ck_pn=2.0, dqs_ck=312.0, odt_with_ca=True, supply_ref_ok=True,
    data_via_diff=0, ca_via_diff=1,
    space_same=3.0, space_other=3.0, space_min=2.0, space_relax_mm=12.7,
    z_dq=(50, 50), z_ca=(50, 50), z_cke=(50, 50), z_diff=(100, 100))
_DDR3 = re.compile(r"(?<!LP)DDR3|MT41[JK]|K4B\d|H5TC|NT5CC|W63\d|IS4[36]TR|AS4C\d+M\d+D3", re.I)


def is_ddr3(text: str) -> bool:
    return bool(_DDR3.search(text)) and not re.search("LPDDR", text, re.I)


def rules_for(b, name: str | None = None) -> tuple[str, dict]:
    """(key, rule dict) for this board: a named rule set from the spec, else Rockchip's by DRAM type and vias."""
    if name is not None:
        return name, dict(NAMED_RULES[name])
    if is_ddr3(" ".join(t for _, t in b.dram)):
        return "micron-tn4113-ddr3", dict(NAMED_RULES["micron-tn4113-ddr3"])
    key = rules_key(b)[1]
    return key, dict(RULES[key])


_LP5 = re.compile(r"LPDDR5|MT62F|K3K|K3L|H58G", re.I)
_NOT_LP = re.compile(r"(?<!LP)DDR[234]|MT4[01]|K4A|K4B", re.I)
_GND = re.compile(r"^(?:[ADP]?GND\w*|VSS\w*)$", re.I)
_DDR_SUPPLY = re.compile(r"^\+\d+V\d*_V(?:CC|DD)_(?:DRAM|DDR)\d*$|^\+?(?:V|VCC|VDD)\w*(?:DDR|DRAM|VDDQ|VDD2|VDD1)\w*$|^VDDQ|^VDD2", re.I)

_SEP = r"(?=[_/.\- ]|$)"
_PRE = r"(?<![A-Z0-9])"
ROLE_RES = [  # (role, regex on the upper-cased net name); first match wins
    ("zq", re.compile(_PRE + r"ZQ\d*" + _SEP)),
    ("reset", re.compile(_PRE + r"(?:RESET|RST)(?:_?N|B)?" + _SEP)),
    ("odt", re.compile(_PRE + r"ODT(?:_?CA)?\d*" + _SEP)),
    ("dqs", re.compile(_PRE + r"R?DQS(\d+)_?([PNTC])?" + _SEP)),
    ("wck", re.compile(_PRE + r"WCK(\d+)_?([PNTC])?" + _SEP)),
    ("dm", re.compile(_PRE + r"DMI?(\d+)" + _SEP)),
    ("dq", re.compile(_PRE + r"DQ(\d+)" + _SEP)),
    ("vref", re.compile(_PRE + r"VREF\w*")),
    ("ca", re.compile(_PRE + r"BA(\d)" + _SEP)),  # v255: DDR3 bank address
    ("ca", re.compile(_PRE + r"(?:RAS|CAS|WE)(?:_?N|B)?" + _SEP)),  # v255: DDR3 commands
    ("cke", re.compile(_PRE + r"CKE(\d*)" + _SEP)),
    ("cs", re.compile(_PRE + r"CS(\d*)(?:_?N)?" + _SEP)),
    ("ck", re.compile(_PRE + r"C(?:L)?K(B|_?[PNTC])?" + _SEP)),
    ("ca", re.compile(_PRE + r"(?:CA|A)(\d+)" + _SEP)),
]
DATA = {"dq", "dm", "dqs", "wck"}
CMD = {"ca", "cs", "cke", "ck"}


@dataclass
class DNet:
    net: str
    role: str
    chan: tuple = ()
    byte: int | None = None
    pol: str | None = None  # P/N for dqs, ck, wck


def _chan(u: str) -> tuple:
    ddr = re.search(r"(?<![A-Z0-9])DDR(\d)(?=_)", u)
    ch = re.search(r"(?<![A-Z])CH(?:ANNEL)?_?(\d+)", u)
    sub = re.search(r"[_/]([A-D])$", u)
    return tuple(m.group(1) if m else "" for m in (ddr, ch, sub))


def classify(net: str, role: str | None = None) -> DNet | None:
    """The DDR role of a net from its name (Rockchip DDR_CH0_DQS0P_A, JEDEC DQS0_t_A, DDR_DQ5...)."""
    u = net.upper()
    for r, rx in ROLE_RES:
        if role and r != role:
            continue
        m = rx.search(u)
        if not m:
            continue
        d = DNet(net, r, _chan(u))
        if r in ("dq", "dm", "dqs", "wck"):
            n = int(m.group(1))
            d.byte = n // 8 if r == "dq" else n
        if r in ("dqs", "wck", "ck"):
            p = (m.group(2) if r != "ck" else m.group(1)) or ""
            p = p.lstrip("_")
            d.pol = "N" if p in ("N", "C", "B") else "P"
        return d
    return DNet(net, role, _chan(u)) if role else None


def _pol_from_suffix(net: str) -> str:
    m = re.search(r"(?:_?([PNTC])|([+-]))$", net.upper())
    return "N" if m and (m.group(1) in ("N", "C") or m.group(2) == "-") else "P"


# ------------------------------------------------------------------------------------------------ board model


@dataclass
class Via:
    net: str
    xy: tuple[float, float]
    size: float
    layers: tuple[str, str]
    kind: str  # "" (through), blind, micro


@dataclass
class Pad:
    net: str
    xy: tuple[float, float]
    layers: set
    r: float
    ref: str = ""
    dram: bool = False
    number: str = ""


@dataclass
class BoardDDR:
    segs: list
    st: hispeed.Stack
    vias: list[Via]
    pads: list[Pad]
    zones: list
    nets: list[str]
    dram: list[tuple[str, str]] = field(default_factory=list)  # (ref, value/MPN text)
    dram_nets: set = field(default_factory=set)
    soc_text: str = ""


def _net(node, names) -> str:
    return hispeed._seg_net(node, names)


def load(pcb) -> BoardDDR:
    root = sx.load(pcb)
    names = hispeed._net_names(root)
    segs, st = hispeed.load(pcb)
    vias = []
    for v in sx.children(root, "via"):
        at, ly = sx.child(v, "at"), sx.child(v, "layers")
        lys = [str(x) for x in ly[1:]] if ly is not None else ["F.Cu", "B.Cu"]
        kind = "blind" if any(str(x) == "blind" for x in v[1:]) else "micro" if any(str(x) == "micro" for x in v[1:]) else ""
        vias.append(Via(_net(v, names), (sx.num(at, 1), sx.num(at, 2)), sx.num(sx.child(v, "size"), 1, 0.4),
                        (lys[0], lys[-1]), kind))
    pads, dram, dram_nets, soc = [], [], set(), []
    for fp in sx.children(root, "footprint"):
        at = sx.child(fp, "at")
        x, y, rot = sx.num(at, 1), sx.num(at, 2), sx.num(at, 3, 0.0)
        t = math.radians(rot)
        props = {str(p[1]): str(p[2]) for p in sx.children(fp, "property") if len(p) > 2}
        text = " ".join([props.get("Value", ""), str(sx.value(fp, 1, ""))] +
                        [v for k, v in props.items() if k.lower() in ("mpn", "manufacturer part number", "part")])
        is_dram = is_dram_part(text)
        if is_dram:
            dram.append((props.get("Reference", "?"), text))
        if re.search(r"RK35\d\d", text, re.I):
            soc.append(text)
        for pad in sx.children(fp, "pad"):
            pat = sx.child(pad, "at")
            if pat is None:
                continue
            px, py = sx.num(pat, 1), sx.num(pat, 2)
            xy = (x + px * math.cos(t) + py * math.sin(t), y - px * math.sin(t) + py * math.cos(t))
            ly = sx.child(pad, "layers")
            lys = {str(q) for q in (ly[1:] if ly is not None else [])}
            if "*.Cu" in lys:
                lys |= set(st.copper) or {"F.Cu", "B.Cu"}
            size = sx.child(pad, "size")
            net = _net(pad, names)
            pads.append(Pad(net, xy, lys, max(sx.num(size, 1, 0.3), sx.num(size, 2, 0.3)) / 2,
                            props.get("Reference", ""), is_dram, str(pad[1])))
            if is_dram and net:
                dram_nets.add(net)
    nets = sorted({s.net for s in segs if s.net} | set(names.values()) | dram_nets)
    zones = hispeed.load_zones(root, st.copper)
    return BoardDDR(segs, st, vias, pads, zones, nets, dram, dram_nets, " ".join(soc))


# ------------------------------------------------------------------------------------------------ geometry


def ps_per_mm(st: hispeed.Stack, layer: str, w: float) -> float | None:
    g = hispeed._geometry(st, layer)
    if g is None:
        return None
    kind, h, er = g[0], g[1], g[-1]  # v183: a stripline is (kind, h1, h2, t, er)
    if kind == "microstrip" and w > 0:
        u = w / h
        eff = (er + 1) / 2 + (er - 1) / 2 * ((1 + 12 / u) ** -0.5 + (0.04 * (1 - u) ** 2 if u < 1 else 0.0))
    else:
        eff = er
    return math.sqrt(eff) / C_MM_PER_PS


def _z_centres(st: hispeed.Stack) -> dict[str, float]:
    z, out = 0.0, {}
    for i, name in enumerate(st.copper):
        t = st.cu_t.get(name, 0.035)
        out[name] = z + t / 2
        z += t + (st.gaps[i][0] if i < len(st.gaps) else 0.0)
    return out


def via_spans(b: BoardDDR, net: str) -> list[tuple[Via, str, str, float, float]]:
    """(via, top layer, bottom layer, length mm, delay ps) for each via of the net, spanning the outermost copper
    layers its tracks and pads reach at the via."""
    zc = _z_centres(b.st)
    out = []
    for v in b.vias:
        if v.net != net:
            continue
        rr = v.size / 2 + 0.02
        hit = {s.layer for s in b.segs if s.net == net and (math.dist(s.a, v.xy) <= rr or math.dist(s.b, v.xy) <= rr)}
        hit |= {ly for p in b.pads if p.net == net and math.dist(p.xy, v.xy) <= max(p.r, rr)
                for ly in p.layers if ly in ("F.Cu", "B.Cu") and len(p.layers & set(b.st.copper)) == 1}
        hit = [ly for ly in b.st.copper if ly in hit]
        if len(hit) < 2 or not zc:
            out.append((v, hit[0] if hit else "", hit[0] if hit else "", 0.0, 0.0))
            continue
        i0, i1 = b.st.copper.index(hit[0]), b.st.copper.index(hit[-1])
        span = zc[hit[-1]] - zc[hit[0]]
        gaps = b.st.gaps[i0:i1]
        er = sum(h * e for h, e in gaps) / sum(h for h, _ in gaps) if gaps else 4.1
        out.append((v, hit[0], hit[-1], span, span * math.sqrt(er) / C_MM_PER_PS))
    return out


@dataclass
class Meas:
    mm: float = 0.0  # track + via length
    ps: float = 0.0
    track_mm: float = 0.0
    vias: list = field(default_factory=list)
    main: tuple | None = None  # (layer, width)
    ps_mm: float = 0.0  # delay per mm on the main layer
    longest: tuple | None = None  # (layer, (x, y), length) of its longest segment
    # v184: SoC pad -> each DRAM pad along the copper, {(x, y) of the DRAM pad: (mm, ps)}. A CK/CA net that feeds
    # both channels of a x32 LPDDR4 is a tree; its total copper is not the length of any path (tau-zero's CK P/N
    # "skew" of 11.4 mm was the two halves' branch shapes, not a skew).
    paths: dict = field(default_factory=dict)


def measure(b: BoardDDR, net: str) -> Meas | None:
    m = Meas()
    ok = True
    for s in b.segs:
        if s.net != net:
            continue
        k = ps_per_mm(b.st, s.layer, s.width)
        ok &= k is not None
        m.track_mm += s.length
        m.ps += s.length * (k or 0.0)
        if m.longest is None or s.length > m.longest[2]:
            m.longest = (s.layer, ((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2), s.length)
    if m.track_mm <= 0:
        return None
    m.vias = via_spans(b, net)
    m.mm = m.track_mm + sum(v[3] for v in m.vias)
    m.ps += sum(v[4] for v in m.vias)
    m.paths = paths(b, net)
    if len(m.paths) > 1 or (m.paths and _branched(b, net)):
        # a tree: match its longest SoC-to-DRAM path (every branch is checked against the others separately)
        m.mm = max(v[0] for v in m.paths.values())
        m.ps = max(v[1] for v in m.paths.values()) if ok else float("nan")
    m.main = hispeed._main_layer(b.segs, net)
    m.ps_mm = (ps_per_mm(b.st, *m.main) if m.main else None) or 0.0
    if not ok:
        m.ps = float("nan")
    return m


def _point_seg_dist(p, a, b) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.dist(p, (ax + t * dx, ay + t * dy))


def _branched(b: BoardDDR, net: str) -> bool:
    return sum(1 for p in b.pads if p.net == net) > 2


def paths(b: BoardDDR, net: str, *, traces: dict | None = None) -> dict:
    """Length and delay from the SoC ball to each load.

    Optional per-pin paths expose (mm, ps, planar edges with ps/mm) for a constrained
    translation. Barrel delays are included in the totals and fixed in XY.
    """
    import heapq
    from collections import Counter

    ps_pads = [p for p in b.pads if p.net == net]
    src = [p for p in ps_pads if not p.dram]
    dst = [p for p in ps_pads if p.dram]
    if len(src) > 1 and dst and net in b.dram_nets:
        # A shunt pull is a load, never a second controller. Only recognize
        # a two-terminal resistor whose other terminal is a DDR supply or GND.
        def pull(p):
            if not re.fullmatch(r"R[A-Za-z]*[0-9]+", p.ref):
                return False
            pins = [q for q in b.pads if q.ref == p.ref and q.net]
            if len(pins) != 2:
                return False
            other = next(q for q in pins if q is not p)
            name = hispeed.bare(other.net)
            return _GND.fullmatch(name) or _DDR_SUPPLY.match(name)

        src = [p for p in src if not pull(p)]
    if len(src) != 1 or not dst:
        return {}
    zc = _z_centres(b.st)
    segs = [s for s in b.segs if s.net == net]
    vias = [v for v in b.vias if v.net == net]
    nodes: list[tuple[str, tuple[float, float]]] = []
    adj = {}

    def node(layer, xy) -> int:
        for i, (ly, q) in enumerate(nodes):
            if ly == layer and math.dist(q, xy) <= 0.005:
                return i
        nodes.append((layer, xy))
        adj[len(nodes) - 1] = []
        return len(nodes) - 1

    def edge(a, c, mm, ps, segment=None):
        adj[a].append((c, mm, ps, segment))
        adj[c].append((a, mm, ps, segment))

    # a branch may end on the middle of another track (a T): split tracks at every same-layer end lying on them
    pts_by_layer: dict[str, list] = {}
    for sg in segs:
        pts_by_layer.setdefault(sg.layer, []).extend([sg.a, sg.b])
    degree = {layer: Counter(points) for layer, points in pts_by_layer.items()}
    for v in vias:
        lo, hi = sorted(b.st.copper.index(ly) for ly in v.layers)
        for ly in b.st.copper[lo:hi + 1]:
            pts_by_layer.setdefault(ly, []).append(v.xy)
    for sg in segs:
        k = ps_per_mm(b.st, sg.layer, sg.width) or 0.0
        cuts = [sg.a, sg.b]
        L2 = sg.length
        for q in pts_by_layer.get(sg.layer, []):
            if L2 <= 0 or math.dist(q, sg.a) < 0.005 or math.dist(q, sg.b) < 0.005:
                continue
            # A centreline timing estimate must follow the actual bend even when
            # the far end of a short mitre is inside its neighbour's round cap.
            # An isolated T may end off centre inside the trunk. An existing
            # bend must actually meet the centreline to form another branch.
            tolerance = sg.width / 2 if degree[sg.layer][q] == 1 else .005
            if (_point_seg_dist(q, sg.a, sg.b) <= tolerance
                    and 0 < sum((z-x)*(y-x) for x, y, z in zip(sg.a, sg.b, q, strict=True)) < L2**2):
                cuts.append(q)
        cuts.sort(key=lambda q: math.dist(q, sg.a))
        for a, c in zip(cuts, cuts[1:], strict=False):
            d = math.dist(a, c)
            edge(node(sg.layer, a), node(sg.layer, c), d, d * k, (a, c, k))
    ends = list(range(len(nodes)))
    for v in vias:
        rr = v.size / 2 + 0.02
        lo, hi = sorted((b.st.copper.index(v.layers[0]), b.st.copper.index(v.layers[1])))
        here = [i for i in ends if lo <= b.st.copper.index(nodes[i][0]) <= hi and math.dist(nodes[i][1], v.xy) <= rr]
        for i in here:
            for j in here:
                if i < j and nodes[i][0] != nodes[j][0]:
                    dz = abs(zc.get(nodes[i][0], 0) - zc.get(nodes[j][0], 0))
                    er = hispeed._span(b.st, nodes[i][0], nodes[j][0])[1]
                    edge(i, j, dz, dz * math.sqrt(er) / C_MM_PER_PS)
                elif i < j:
                    edge(i, j, 0.0, 0.0)

    def at_pad(p) -> list[tuple[int, float, float]]:
        """(node, extra mm, extra ps): nodes on the pad's own layer, or a via in the pad plus its barrel to the pad."""
        hit = [(i, 0.0, 0.0) for i in ends if nodes[i][0] in p.layers and math.dist(nodes[i][1], p.xy) <= p.r + 0.02]
        for v in vias:
            if math.dist(v.xy, p.xy) <= p.r + v.size / 2:
                lo, hi = sorted((b.st.copper.index(v.layers[0]), b.st.copper.index(v.layers[1])))
                pl = [ly for ly in p.layers if ly in zc]
                for i in ends:
                    ly = nodes[i][0]
                    if lo <= b.st.copper.index(ly) <= hi and math.dist(nodes[i][1], v.xy) <= v.size / 2 + 0.02 and pl:
                        dz = min(abs(zc[ly] - zc[q]) for q in pl)
                        er = hispeed._span(b.st, ly, pl[0])[1] if ly != pl[0] else 4.0
                        hit.append((i, dz, dz * math.sqrt(er) / C_MM_PER_PS))
        return hit

    starts = at_pad(src[0])
    if not starts:
        return {}
    dist = {}
    previous = {}
    q = []
    for i, e_mm, e_ps in starts:
        if i not in dist or e_mm < dist[i][0]:
            dist[i] = (e_mm, e_ps)
            heapq.heappush(q, (e_mm, e_ps, i))
    while q:
        d, t, i = heapq.heappop(q)
        if d > dist[i][0] + 1e-12:
            continue
        for j, mm, ps, segment in adj[i]:
            if j not in dist or d + mm < dist[j][0] - 1e-12:
                dist[j] = (d + mm, t + ps)
                if traces is not None:
                    previous[j] = (i, segment)
                heapq.heappush(q, (d + mm, t + ps, j))
    out = {}
    for p in dst:
        hit = [(dist[i][0] + e_mm, dist[i][1] + e_ps, i) for i, e_mm, e_ps in at_pad(p) if i in dist]
        if hit:
            mm, ps, i = min(hit)
            out[(round(p.xy[0], 3), round(p.xy[1], 3))] = (mm, ps)
            if traces is not None:
                legs = []
                while i in previous:
                    i, leg = previous[i]
                    if leg:
                        legs.append(leg)
                traces[f"{p.ref}.{p.number}"] = (mm, ps, legs[::-1])
    return out


def _xy(p) -> str:
    return f"({p[0]:.2f}, {p[1]:.2f})"


# ------------------------------------------------------------------------------------------------ the gate


@gate("board.ddr", "electrical",
      "LPDDR4/4X/5 routing meets the SoC design guide: every DDR net grouped, delay/length matched, over solid "
      "planes, few vias, on impedance")
def ddr_gate(ctx: Context, res: GateResult) -> None:
    groups = ctx.spec().electrical.high_speed
    applied: list[str] = []

    rules_name = ctx.spec().electrical.ddr_rules

    def one(r, bid, proj, bs, layers):
        if proj.pcb.exists() and check(r, load(proj.pcb), [g for g in groups if g.board == bid], rules_name):
            applied.append(bid)

    per_board(ctx, res, one)
    if not applied:
        declared = sorted(g.name for g in groups if g.role or any(re.search(r"DDR|DRAM", p, re.I) for p in
                                                                  [g.name, *g.nets]))
        if declared:  # the spec promises DDR: an empty or DRAM-less board must not read as a pass
            res.error(f"the spec declares DDR groups ({', '.join(declared[:6])}{' ...' if len(declared) > 6 else ''})"
                      " but no LPDDR part with DDR nets is on the PCB", "",
                      "place the DRAM and the SoC on the PCB (from the schematic) and route the DDR nets")
            return
        raise NotApplicable("no LPDDR memory on the boards")


def ddr_nets(b: BoardDDR, groups) -> tuple[dict[str, DNet], list[str]]:
    """The board's DDR nets with their roles, and the DRAM nets whose role cannot be told (shared with rea-hw tune)."""
    role_of = {}
    for g in groups:
        if g.role:
            for n in hispeed.match(b.nets, g.nets):
                role_of[n] = g.role
    dn: dict[str, DNet] = {}
    unnamed: list[str] = []
    for n in b.nets:
        if n.startswith("unconnected-") or _GND.match(hispeed.bare(n)) or _DDR_SUPPLY.match(hispeed.bare(n)):
            continue
        # the name decides when it says the role (DM0, DQS0P): a byte-lane group declaring `role: dq` also holds
        # its DM and DQS nets (RK3588 i1); the group role is only the fallback for names that say nothing
        d = classify(n) or classify(n, role_of.get(n))
        named_ddr = re.search(r"DDR|DRAM|LPDDR", n, re.I)
        if d and (n in b.dram_nets or named_ddr or n in role_of) and d.role != "zq":
            dn[n] = d
        elif n in b.dram_nets and not d:
            unnamed.append(n)
    return dn, unnamed


def _spec_impedance(R: dict, dn, groups, b: BoardDDR) -> None:
    """v184: the spec's own impedance targets win when its groups state them with a source (the SoC vendor's or
    another LPDDR4 guide; Microchip's PolarFire memory guide allows 40/80 or 50/100). One target per role kind;
    Rockchip's 40/80-90 stays the default."""
    se: dict[str, tuple[float, str]] = {}
    diff: list[tuple[float, str]] = []
    for g in groups:
        nets = [n for n in hispeed.match(b.nets, g.nets) if n in dn]
        if not nets or not getattr(g, "source", None):
            continue
        roles = {dn[n].role for n in nets}
        if g.diff_impedance_ohm and roles & {"dqs", "ck", "wck"}:
            diff.append((g.diff_impedance_ohm, g.source))
        if g.impedance_ohm:
            for r in roles:
                se.setdefault(r, (g.impedance_ohm, g.source))
    for key, roles in (("z_dq", ("dq", "dm")), ("z_ca", ("ca", "cs")), ("z_cke", ("cke",))):
        vals = {se[r][0] for r in roles if r in se}
        if len(vals) == 1:
            v = vals.pop()
            R[key] = (v, v)
            R["z_src"] = next(se[r][1] for r in roles if r in se)
    if diff and len({d[0] for d in diff}) == 1:
        R["z_diff"] = (diff[0][0], diff[0][0])
        R["z_src"] = R.get("z_src") or diff[0][1]


def rules_key(b: BoardDDR) -> tuple[bool, str]:
    """(HDI board?, key into RULES) for this board's DRAM and vias."""
    text = " ".join(t for _, t in b.dram)
    hdi = any(v.kind for v in b.vias) and len(b.st.copper) >= 10
    return hdi, "lp5" if _LP5.search(text) else ("lp4x_hdi" if hdi else "lp4x_pth")


def check(res, b: BoardDDR, groups, rules_name: str | None = None) -> bool:
    """Run every board.ddr rule on one board; findings go to res. False when the board carries no LPDDR."""
    text = " ".join(t for _, t in b.dram)
    dn, unnamed = ddr_nets(b, groups)
    for n in unnamed:
        res.warn(f"net {hispeed.bare(n)} on the DRAM cannot be given a DDR role from its name", n,
                 "rename it after its DRAM ball (DQ5_A, DQS0_t_A, CA3_A, CK_t_A...) or declare `role:` on the "
                 "electrical.high_speed group that holds it")
    if not b.dram and not any(d.role == "dq" for d in dn.values()):
        return False
    if b.dram and _NOT_LP.search(text) and not re.search("LPDDR", text, re.I) and not is_ddr3(text):
        res.info(f"DRAM {text[:60]} is not LPDDR4/4X/5 or DDR3; board.ddr has no rules for it")
        return False
    if not dn:
        res.error(f"the board carries DRAM ({', '.join(r for r, _ in b.dram)}) but no net on it is named as a DDR "
                  "signal", "", "name the nets after the DRAM balls (DQ0_A, DQS0_t_A, CA0_A, CK_t_A...)")
        return True
    hdi, _k = rules_key(b)
    key, R = rules_for(b, rules_name)
    _spec_impedance(R, dn, groups, b)
    res.metrics["ddr_rules"] = f"{R['name']}: {R['src']}"
    res.metrics["ddr_nets"] = len(dn)
    if key == "lp5" and not hdi:
        res.warn("LPDDR5 on a board without HDI vias: Rockchip's LPDDR5 template is a 10-layer HDI board "
                 f"({GUIDE} §3.4.3); Table 3-7's length rules are applied")
    if key in NAMED_RULES:
        how = f"from the spec (electrical.ddr_rules: {key})" if rules_name else f"for this DRAM ({key})"
        res.info(f"DDR rules {how}: {R['name']}, {R['src']}")
    elif b.soc_text == "" and b.dram:
        res.info(f"no Rockchip RK35xx on this board: {GUIDE}'s LPDDR rules are applied as the default")
    if R["unit"] == "ps":
        if not b.st.gaps:
            res.error("the board has no physical stackup, so delays (ps) cannot be computed", "",
                      "fill Board Setup > Physical Stackup with the fab's stackup (thicknesses and Dk)")
            return True
        res.metrics["ps_per_mm"] = {ly: round(ps_per_mm(b.st, ly, 0.1) or 0, 3) for ly in b.st.copper}
        res.info(f"delay = length x sqrt(eps_eff) / c (c = {C_MM_PER_PS} mm/ps) per layer from the board stackup, "
                 "plus each via's span between the layers it joins; package pin delays are not included "
                 f"({GUIDE} §3.4.3.2.1 asks for them; add them from Rockchip's pin-delay table if you have it)")
    _coverage(res, dn, groups, b)
    meas = {n: measure(b, n) for n in dn}
    unrouted = sorted(hispeed.bare(n) for n, m in meas.items() if m is None and dn[n].role in DATA | CMD)
    if unrouted:
        res.error(f"{len(unrouted)} DDR nets have no routed track: {unrouted[:12]}", "",
                  "route them (by hand, before the autorouter) per the rules below")
    _matching(res, dn, meas, R)
    _planes(res, b, dn, key)
    _vias(res, b, dn, meas, groups, R)
    _impedance(res, b, dn, meas, R)
    if "space_same" in R:
        _spacing(res, b, dn, R)
    if len(b.st.copper) == 8:
        allowed = {b.st.copper[0], b.st.copper[5], b.st.copper[7]}
        off = sorted({(hispeed.bare(s.net), s.layer) for s in b.segs if s.net in dn and s.layer not in allowed
                      and dn[s.net].role in DATA | CMD})
        if off:
            res.warn(f"{len(off)} DDR net/layer pairs route on layers Rockchip's 8-layer template keeps free of DDR "
                     f"(it uses L1, L6, L8 = {', '.join(sorted(allowed))}, {GUIDE} §3.4.3.2 item 4): {off[:6]}")
    return True


def _coverage(res, dn: dict[str, DNet], groups, b: BoardDDR) -> None:
    member: dict[str, list[str]] = {}
    for g in groups:
        for n in hispeed.match(b.nets, g.nets):
            member.setdefault(n, []).append(g.name)
    loose = sorted(hispeed.bare(n) for n in dn if n not in member)
    if loose:
        res.error(f"{len(loose)} DDR nets are in no `electrical.high_speed` group: {loose}", "",
                  "add them to electrical.high_speed: one group per byte lane (DQ0-7 + DM0 + DQS0_P/N of a "
                  "channel), one for each channel's CA/CS/CKE + CK_P/N; ODT and RESET in a group too")
    for g in groups:
        ms = [dn[n] for n in hispeed.match(b.nets, g.nets) if n in dn]
        # a group's `role:` can name a data net whose name carries no byte number (byte None): sort it first
        lanes = sorted({(d.chan, d.byte) for d in ms if d.role in DATA}, key=_lane_key)
        if len(lanes) > 1:
            res.error(f"group {g.name} mixes {len(lanes)} byte lanes "
                      f"({', '.join(_lane(c, y) for c, y in lanes[:6])}): each byte lane is matched to its own DQS",
                      g.name, "split it into one group per byte lane")
        if lanes and any(d.role in CMD for d in ms):
            res.error(f"group {g.name} mixes data (DQ/DM/DQS) and command (CA/CK) nets", g.name,
                      "put CA/CS/CKE/CK in their own group")
    by_lane: dict[tuple, set] = {}
    for n, d in dn.items():
        if d.role in ("dq", "dm") and n in member:
            by_lane.setdefault((d.chan, d.byte), set()).add(member[n][0])
    for (c, y), gs in sorted(by_lane.items(), key=lambda kv: _lane_key(kv[0])):
        if len(gs) > 1:
            res.error(f"byte lane {_lane(c, y)} is split across groups {sorted(gs)}", "",
                      "put DQ0-7 + DM of a byte lane in one group")


def _lane_key(lane: tuple) -> tuple:
    """Sort key for (channel, byte) lanes; byte is None when a net's name carries no byte number."""
    chan, byte = lane
    return (chan, -1 if byte is None else byte)


def _lane(chan: tuple, byte) -> str:
    c = "/".join(x for x in chan if x) or "-"
    return f"{c} byte {byte}"


def _fmt(R, v: float) -> str:
    return f"{v:.1f} ps" if R["unit"] == "ps" else f"{v:.3f} mm ({v / MIL:.0f} mil)"


def _val(R, m: Meas) -> float:
    return m.ps if R["unit"] == "ps" else m.mm


def _to_mm(R, m: Meas, v: float) -> float:
    return v / m.ps_mm if R["unit"] == "ps" and m.ps_mm else v


def _cmp(res, R, rule: str, n: str, m: Meas, ref_name: str, ref: float, tol: float, what: str) -> None:
    d = _val(R, m) - ref
    if math.isnan(d) or abs(d) <= tol + 1e-9:
        return
    need = _to_mm(R, m, abs(d) - tol)
    exact = _to_mm(R, m, abs(d))
    where = (f" (longest run {m.longest[2]:.1f} mm on {m.longest[0]} at {_xy(m.longest[1])})" if m.longest else "")
    act = "shorten" if d > 0 else "lengthen (serpentine)"
    res.error(f"{hispeed.bare(n)} is {_fmt(R, abs(d))} {'longer' if d > 0 else 'shorter'} than {ref_name} "
              f"({what}; allowed {_fmt(R, tol)}, {R['src']})", n,
              f"{act} {hispeed.bare(n)} by at least {need:.2f} mm (by {exact:.2f} mm to match exactly) on "
              f"{m.main[0] if m.main else '?'}{where}, or adjust {ref_name} instead")


def _pairs_of(dn, meas, role) -> dict[tuple, dict[str, str]]:
    out: dict[tuple, dict[str, str]] = {}
    for n, d in dn.items():
        if d.role == role:
            out.setdefault((d.chan, d.byte), {})[d.pol or _pol_from_suffix(n)] = n
    return out


def _matching(res, dn, meas, R) -> None:
    dqs, ck, wck = _pairs_of(dn, meas, "dqs"), _pairs_of(dn, meas, "ck"), _pairs_of(dn, meas, "wck")

    def pair_ref(kind, pairs, tol, label) -> dict[tuple, tuple[str, float]]:
        out = {}
        for k, pn in sorted(pairs.items()):
            if "P" not in pn or "N" not in pn:
                res.error(f"{label} {'/'.join(map(hispeed.bare, pn.values()))} has no "
                          f"{'N' if 'P' in pn else 'P'} partner (by name)", "",
                          f"name the pair X_P/X_N or X_t/X_c, or declare role: {kind} on its group")
                continue
            mp, mn = meas[pn["P"]], meas[pn["N"]]
            if mp is None or mn is None:
                continue
            if len(mp.paths) > 1 and len(mn.paths) == len(mp.paths):
                # v184: a pair that feeds two channels: each P branch against the N branch beside it
                for xy, (mm_p, ps_p) in sorted(mp.paths.items()):
                    nxy = min(mn.paths, key=lambda q, xy=xy: math.dist(q, xy))
                    mm_n, ps_n = mn.paths[nxy]
                    d = (ps_p - ps_n) if R["unit"] == "ps" else (mm_p - mm_n)
                    if not math.isnan(d) and abs(d) > tol + 1e-9:
                        res.error(f"{hispeed.bare(pn['P'])} is {_fmt(R, abs(d))} {'longer' if d > 0 else 'shorter'} "
                                  f"than {hispeed.bare(pn['N'])} on the branch to the DRAM ball at {_xy(xy)} "
                                  f"({label} P/N skew; allowed {_fmt(R, tol)}, {R['src']})", pn["P"],
                                  "match the two halves of that branch (serpentine on the shorter one)")
            else:
                _cmp(res, R, kind + "_pn", pn["P"], mp, hispeed.bare(pn["N"]), _val(R, mn), tol, f"{label} P/N skew")
            mid = (_val(R, mp) + _val(R, mn)) / 2
            out[k] = (f"{label} {hispeed.bare(pn['P'])}/{hispeed.bare(pn['N'])}", mid)
        return out

    lane_ref = pair_ref("dqs", dqs, R["dqs_pn"], "DQS")
    wck_ref = pair_ref("wck", wck, R["dqs_pn"], "WCK")
    ck_ref = {k[0]: v for k, v in pair_ref("ck", ck, R["ck_pn"], "CK").items()}

    def clock_for(chan):
        if chan in ck_ref:
            return ck_ref[chan]
        return next(iter(ck_ref.values())) if len(ck_ref) == 1 else None

    lanes = sorted({(d.chan, d.byte) for d in dn.values() if d.role in ("dq", "dm")}, key=_lane_key)
    for lane in lanes:
        ref = lane_ref.get(lane)
        if ref is None:
            res.error(f"byte lane {_lane(*lane)} has no routed DQS pair to match against", "",
                      "route the lane's DQS_P/N (named DQS<byte>_P/N in the same channel)")
            continue
        if "dq_lo" in R:  # TI: shortest DQ/DM >= DQS - dq_lo, and the byte (with DQS) within lane_spread
            vals = {n: _val(R, meas[n]) for n, d in dn.items()
                    if (d.chan, d.byte) == lane and d.role in ("dq", "dm") and meas[n] is not None}
            vals = {n: v for n, v in vals.items() if not math.isnan(v)}
            for n, v in sorted(vals.items()):
                if v < ref[1] - R["dq_lo"] - 1e-9:
                    res.error(f"{hispeed.bare(n)} is {_fmt(R, ref[1] - v)} shorter than {ref[0]} (shortest DQ/DM vs "
                              f"its DQS; allowed {_fmt(R, R['dq_lo'])}, {R['src']})", n,
                              f"lengthen {hispeed.bare(n)} by {_to_mm(R, meas[n], ref[1] - R['dq_lo'] - v):.2f} mm "
                              "(serpentine), or shorten the DQS pair")
            allv = list(vals.values()) + [ref[1]]
            if allv and max(allv) - min(allv) > R["lane_spread"] + 1e-9:
                hi = max(vals, key=vals.get) if vals else ""
                res.error(f"byte lane {_lane(*lane)} spreads {_fmt(R, max(allv) - min(allv))} from its shortest to "
                          f"its longest net with DQS (allowed {_fmt(R, R['lane_spread'])}, {R['src']}); longest "
                          f"{hispeed.bare(hi)}", hi, "shorten the longest nets or lengthen the shortest")
            continue
        for n, d in sorted(dn.items()):
            if (d.chan, d.byte) == lane and d.role in ("dq", "dm") and meas[n] is not None:
                _cmp(res, R, "dq_dqs", n, meas[n], ref[0], ref[1], R["dq_dqs"], f"{d.role.upper()} vs its byte's DQS")
                if lane in wck_ref:
                    _cmp(res, R, "dq_wck", n, meas[n], wck_ref[lane][0], wck_ref[lane][1], R["dq_dqs"],
                         f"{d.role.upper()} vs its byte's WCK")
    for n, d in sorted(dn.items()):
        if (d.role in ("ca", "cs", "cke") or (d.role == "odt" and R.get("odt_with_ca"))) and meas[n] is not None:
            c = clock_for(d.chan)
            if c is None:
                res.error(f"{hispeed.bare(n)} has no routed CK pair in its channel to match against", n,
                          "route the channel's CK_P/N (CK_t/CK_c)")
                continue
            _cmp(res, R, "ca_ck", n, meas[n], c[0], c[1], R["ca_ck"], "command/address vs CK")
    for (chan, _byte), (name, v) in sorted(lane_ref.items(), key=lambda kv: _lane_key(kv[0])) + sorted(wck_ref.items(), key=lambda kv: _lane_key(kv[0])):
        c = clock_for(chan)
        if c is None:
            continue
        d = v - c[1]
        if R.get("ck_leads_dqs") and d > 1e-9:
            res.error(f"{name} is {_fmt(R, d)} slower than {c[0]} (CK must lead DQS; {R['src']})", name,
                      "shorten the DQS pair or lengthen CK as a coupled pair, then recheck all byte lanes")
            continue
        if abs(d) > R["dqs_ck"] + 1e-9:
            res.error(f"{name} is {_fmt(R, abs(d))} {'longer' if d > 0 else 'shorter'} than {c[0]} (DQS vs CK; "
                      f"allowed {_fmt(R, R['dqs_ck'])}, {R['src']})", name,
                      f"{'shorten' if d > 0 else 'lengthen'} the DQS pair or the CK pair by at least "
                      f"{abs(d) - R['dqs_ck']:.2f} {R['unit']}" + (" of delay" if R["unit"] == "ps" else ""))


def _planes(res, b: BoardDDR, dn, key) -> None:
    """Every DDR track segment needs one neighbouring layer that is a solid GND (or DDR supply) plane under its
    whole length, at least 12 mil from the plane's edge."""
    from shapely import prepared
    from shapely.geometry import Point
    from shapely.ops import unary_union

    cu = b.st.copper
    if not cu:
        return
    by: dict[str, dict[str, list]] = {}
    for layer, net, g, rule in b.zones:
        bn = hispeed.bare(net)
        kind = ("cut" if rule == "not_allowed" else None) if rule else (
            "gnd" if _GND.match(bn) else "supply" if _DDR_SUPPLY.match(bn) else "cut")
        if kind:
            by.setdefault(layer, {}).setdefault(kind, []).append(g)
    regions: dict[tuple, object] = {}

    def region(layer, kind, w):
        k = (layer, kind, round(w, 4))
        if k not in regions:
            d = by.get(layer, {})
            good = unary_union(d.get("gnd", []) + (d.get("supply", []) if kind == "any" else []))
            cut = unary_union(d.get("cut", []))
            r = good.difference(cut) if not cut.is_empty else good
            r = r.buffer(-(PLANE_EDGE_MM + w / 2)) if not r.is_empty else r
            regions[k] = prepared.prep(r) if not r.is_empty else None
        return regions[k]

    worst: dict[str, list] = {}
    supply_only: set = set()
    for s in b.segs:
        if s.net not in dn or dn[s.net].role not in DATA | CMD or s.layer not in cu or s.length <= 0:
            continue
        refs = hispeed.reference_layers(b.st, s.layer)
        k = max(2, int(s.length / 0.25) + 1)
        pts = [(s.a[0] + j / (k - 1) * (s.b[0] - s.a[0]), s.a[1] + j / (k - 1) * (s.b[1] - s.a[1])) for j in range(k)]

        def misses(kind, refs=refs, s=s, pts=pts):
            best = None
            for ref in refs:
                r = region(ref, kind, s.width)
                bad = [p for p in pts if r is None or not r.contains(Point(p))]
                if best is None or len(bad) < len(best[1]):
                    best = (ref, bad)
            return best

        g = misses("gnd")
        if not g[1]:
            continue
        a = misses("any")
        if not a[1]:
            if dn[s.net].role in DATA or key == "lp4x_pth":
                supply_only.add((hispeed.bare(s.net), s.layer))
            continue
        L = s.length * len(a[1]) / len(pts)
        worst.setdefault(s.net, []).append((L, s.layer, refs, a[1][0], a[1][-1]))
    for n, items in sorted(worst.items()):
        total = sum(i[0] for i in items)
        L, layer, refs, p0, p1 = max(items, key=lambda i: i[0])
        res.error(f"{hispeed.bare(n)}: {total:.1f} mm of track has no solid GND/DDR-supply plane on a neighbouring "
                  f"layer within 12 mil of its edges (worst: {L:.1f} mm on {layer} from {_xy(p0)} to {_xy(p1)}, "
                  f"over {' / '.join(refs)}; {GUIDE} §3.4.3.2 items 4 and 6)", n,
                  f"extend or join the GND zone on {refs[0]} under that run (no split, void or other-net zone within "
                  f"{PLANE_EDGE_MM:.2f} mm of the track), or reroute {hispeed.bare(n)} over solid GND")
    res.metrics["ddr_plane_misses"] = len(worst)
    if supply_only and not NAMED_RULES.get(key, {}).get("supply_ref_ok"):
        res.warn(f"{len(supply_only)} DDR net/layer pairs are referenced only to a DDR supply plane, not GND "
                 f"({GUIDE} §3.4.3.2 item 4: DQ, DQS, CA and CK over complete GND on an 8-layer board; HDI allows "
                 f"one power reference for CA only, §3.4.3.1 item 4): {sorted(supply_only)[:6]}")


def _vias(res, b: BoardDDR, dn, meas, groups, R: dict | None = None) -> None:
    R = R or {}
    limit: dict[str, int] = {}
    for g in groups:
        if g.max_vias is not None:
            for n in hispeed.match(b.nets, g.nets):
                limit.setdefault(n, g.max_vias)
    gnd_vias = [v.xy for v in b.vias if _GND.match(hispeed.bare(v.net))]
    gnd_vias += [p.xy for p in b.pads if _GND.match(hispeed.bare(p.net)) and len(p.layers & set(b.st.copper)) > 2]
    no_return = []
    for n, m in sorted(meas.items()):
        if m is None:
            continue
        lim = limit.get(n, DEFAULT_MAX_VIAS)
        ends = sum(1 for p in b.pads if p.net == n)
        lim = max(lim, ends)  # v184: one via per end; a CA/CK tree to both channels has three ends
        if len(m.vias) > lim:
            why = (f"{R['src']}: <= 2 per data trace, 3 per CA/CK trace" if "data_via_diff" in R else
                   f"{GUIDE} §3.4.3.2 item 4 routes DDR on one inner layer with one via at each end; tables 3-12 to "
                   "3-14 cap high-speed signals at 2")
            res.error(f"{hispeed.bare(n)} has {len(m.vias)} vias (limit {lim}; {why})",
                      n, f"reroute {hispeed.bare(n)} on one layer between its end vias, removing "
                      f"{len(m.vias) - lim} of the vias at {', '.join(_xy(v[0].xy) for v in m.vias)}")
        for v in m.vias:
            if v[3] > 0 and not any(math.dist(v[0].xy, g) <= R.get("return_via_mm", RETURN_VIA_MM) + 1e-6
                                    for g in gnd_vias):
                no_return.append(f"{hispeed.bare(n)} at {_xy(v[0].xy)}")
    if "data_via_diff" in R:  # TI DRS9 / ACRS9: the nets of a byte take the same via count; CA within ca_via_diff
        by_lane: dict = {}
        for n, m in meas.items():
            if m is None:
                continue
            d = dn[n]
            key = ("byte", d.chan, d.byte) if d.role in ("dq", "dm", "dqs") else ("ca", d.chan) \
                if d.role in ("ca", "cs", "cke", "ck") else None
            if key:
                by_lane.setdefault(key, {})[n] = len(m.vias)
        for key, cnt in sorted(by_lane.items(), key=lambda kv: str(kv[0])):
            lim = R["data_via_diff"] if key[0] == "byte" else R["ca_via_diff"]
            if cnt and max(cnt.values()) - min(cnt.values()) > lim:
                lo, hi = min(cnt, key=cnt.get), max(cnt, key=cnt.get)
                res.error(f"via counts in {'byte ' + _lane(*key[1:]) if key[0] == 'byte' else 'the CA group'} differ "
                          f"by {cnt[hi] - cnt[lo]} ({hispeed.bare(hi)} {cnt[hi]}, {hispeed.bare(lo)} {cnt[lo]}; "
                          f"allowed {lim}, {R['src']})", hi, "route the group's nets with the same layer changes")
    if no_return:
        rv = R.get("return_via_mm", RETURN_VIA_MM)
        src = R["src"] if "return_via_mm" in R else f"{GUIDE} §3.4.3.2 item 2"
        res.warn(f"{len(no_return)} DDR signal vias have no GND via within {rv / MIL:.0f} mil ({rv:.3f} mm, centre "
                 f"to centre; {src}): {no_return[:6]}", "",
                 "add a GND stitching via beside each signal via, joining the reference planes on both sides")


def _group_of(d) -> tuple:
    if d.role in {"dq", "dm"}:
        return ("byte", d.chan, d.byte)
    return (d.role if d.role in {"ck", "dqs"} else "ca", d.chan, d.byte)


def _spacing(res, b: BoardDDR, dn, R: dict) -> None:
    """v185 (TI SPRAD06C LP4_ACRS10-14, LP4_DRS10-13): centre-to-centre spacing from each DDR track to other tracks on
    its layer: 3w within a data byte or CA group, 5w between groups. The coupled clock/strobe partner is governed by
    differential impedance. This screen counts the total length at reduced spacing; it does not locate the escapes."""
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree

    by_layer: dict[str, list] = {}
    for sg in b.segs:
        by_layer.setdefault(sg.layer, []).append(sg)
    trees = {L: (STRtree([LineString([q.a, q.b]) for q in ss]), ss) for L, ss in by_layer.items()}
    tight: dict[str, float] = {}
    worst: dict[str, tuple] = {}
    for sg in b.segs:
        d = dn.get(sg.net)
        if d is None or d.role not in DATA | CMD | {"ck"} or sg.length <= 0:
            continue
        tree, ss = trees[sg.layer]
        w = sg.width
        mine = _group_of(d)
        k = max(2, int(sg.length / 0.1) + 1)
        step = sg.length / (k - 1)
        for j in range(k):
            t = j / (k - 1)
            pt = Point(sg.a[0] + t * (sg.b[0] - sg.a[0]), sg.a[1] + t * (sg.b[1] - sg.a[1]))
            cc_min = None
            for i in tree.query(pt.buffer(R["space_other"] * w + 0.2)):
                o = ss[int(i)]
                if o.net == sg.net:
                    continue
                cc = LineString([o.a, o.b]).distance(pt)
                od = dn.get(o.net)
                if d.role in {"ck", "dqs"} and d.pol and od is not None and od.pol and od.pol != d.pol \
                        and _group_of(od) == mine:
                    continue
                req = R["space_same"] if od is not None and _group_of(od) == mine else R["space_other"]
                if cc < req * w - 1e-6:
                    cc_min = cc if cc_min is None else min(cc_min, cc)
            if cc_min is not None:
                portion = step / 2 if j in (0, k - 1) else step
                tight[sg.net] = tight.get(sg.net, 0.0) + portion
                if cc_min < R["space_min"] * w - 1e-6 and (sg.net not in worst or cc_min < worst[sg.net][0]):
                    worst[sg.net] = (cc_min, sg.layer, (pt.x, pt.y))
    over = {n: L for n, L in tight.items() if L > R["space_relax_mm"] + 1e-6}
    res.metrics["ddr_spacing_over_relax"] = len(over)
    res.metrics["ddr_spacing_below_2w"] = len(worst)
    for n, L in sorted(over.items(), key=lambda kv: -kv[1]):
        res.error(f"{hispeed.bare(n)}: {L:.1f} mm of track closer than 3w (own group) / 5w (others) centre to centre; "
                  f"{R['src']} allows 2w for at most {R['space_relax_mm']} mm near the ends", n,
                  "spread the lane outside the ball fields (3w within the byte or CA group, 5w to other nets)")
    for n, (cc, L, xy) in sorted(worst.items()):
        res.error(f"{hispeed.bare(n)}: {cc:.3f} mm centre to centre on {L} at {_xy(xy)}, under 2w ({R['src']})", n,
                  "move the neighbour away (2w is the minimum anywhere)")


def _width_for(st, layer: str, target: float) -> float | None:
    lo, hi = 0.03, 1.5
    zl, zh = hispeed.z0(st, layer, lo), hispeed.z0(st, layer, hi)
    if zl is None or zh is None or not (zh <= target <= zl):
        return None
    for _ in range(40):
        mid = (lo + hi) / 2
        if hispeed.z0(st, layer, mid) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _impedance(res, b: BoardDDR, dn, meas, R) -> None:
    if not b.st.gaps:
        return
    done = set()
    for n, d in sorted(dn.items()):
        m = meas.get(n)
        if m is None or m.main is None:
            continue
        layer, w = m.main
        if d.role in ("dqs", "ck", "wck"):
            if d.pol != "P":
                continue
            mate = next((o for o, e in dn.items() if e.role == d.role and e.chan == d.chan and e.byte == d.byte
                         and e.pol == "N"), None)
            if mate is None or mate in done:
                continue
            done.add(mate)
            gap = hispeed.pair_gap(b.segs, n, mate, layer)
            zd = hispeed.zdiff(b.st, layer, w, gap) if gap is not None else None
            lo, hi = R["z_diff"]
            if zd is None:
                res.error(f"{hispeed.bare(n)}/{hispeed.bare(mate)}: differential impedance cannot be computed "
                          "(the pair is not routed side by side)", n, "route the pair coupled, at a constant gap")
            elif not lo * (1 - Z_TOL) <= zd <= hi * (1 + Z_TOL):
                res.error(f"{hispeed.bare(n)}/{hispeed.bare(mate)} is about {zd:.0f} ohm differential on {layer} "
                          f"(width {w} mm, gap {gap:.3f} mm); target {lo}-{hi} ohm +-10% ({R.get('z_src', R['src'])})", n,
                          f"{'narrow the tracks or widen the gap' if zd < lo else 'widen the tracks or close the gap'}"
                          f" on {layer} (compute it on this stackup)")
            continue
        band = R["z_cke"] if d.role == "cke" else R["z_dq"] if d.role in ("dq", "dm") else R["z_ca"] \
            if d.role in ("ca", "cs") else None
        if band is None:
            continue
        z = hispeed.z0(b.st, layer, w)
        lo, hi = band
        if z is not None and not lo * (1 - Z_TOL) <= z <= hi * (1 + Z_TOL):
            want = _width_for(b.st, layer, (lo + hi) / 2)
            tgt = f"{lo}" if lo == hi else f"{lo}-{hi}"
            res.error(f"{hispeed.bare(n)} is about {z:.0f} ohm on {layer} at {w} mm; target {tgt} ohm +-10% "
                      f"({d.role.upper()}, {R.get('z_src', R['src'])})", n,
                      f"route it {want:.3f} mm wide on {layer}" if want else f"change its width on {layer}")
