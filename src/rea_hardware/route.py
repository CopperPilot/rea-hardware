"""Autoroute a KiCad board with FreeRouting (Specctra DSN -> FreeRouting -> SES).

Agents had no autorouter: when a dense board needed re-routing they wrote their own path search in Python. Band i7
spent 6.4 h (~600 tool calls) that way without a single edit reaching hardware/. FreeRouting routes 74 of the band's
98 nets in about a minute; the agent finishes the rest.

FreeRouting (GPL-3.0, github.com/freerouting/freerouting) and the Java runtime it needs (Eclipse Temurin 25) are
fetched at first use into ~/.cache/rea-hardware, checked against their published SHA-256, and run as external
programs; neither is redistributed.

    rea-hw route hardware/board.kicad_pcb            # keep existing tracks, route the rest
    rea-hw route hardware/board.kicad_pcb --clear    # rip up every track and via first
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from collections import Counter
from hashlib import sha256
from pathlib import Path

CACHE = Path.home() / ".cache" / "rea-hardware"
FREEROUTING = ("2.5.0", "https://github.com/freerouting/freerouting/releases/download/v2.5.0/freerouting-2.5.0.jar",
               "f6f51bb02245e8e717f9359bd260cc9c5c0b1bc0acc8b7cb2cd5b8ffeb5de3c7")
JRE = ("25.0.5+8", "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5%2B8/"
                   "OpenJDK25U-jre_x64_linux_hotspot_25.0.5_8.tar.gz",
       "6fac98f0c8202efc3135a9e9e42aa61963ec42d1c5cbb40caf231e7b14a24ef6")

_PCBNEW = r"""
import sys, pcbnew
mode, pcb, path, clear = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] == "1"
b = pcbnew.LoadBoard(pcb)
if mode == "export":
    # FreeRouting uses each net class's via and track: bring them up to the board's own minimums (band i7's default
    # via 0.6/0.3 left a 0.15 mm ring against its 0.18 mm rule: 65 annular violations after routing).
    ds = b.GetDesignSettings()
    ns = ds.m_NetSettings
    classes = [ns.GetDefaultNetclass()] + [ns.GetNetclasses()[k] for k in ns.GetNetclasses()]
    for nc in classes:
        drill = max(nc.GetViaDrill(), ds.m_MinThroughDrill)
        nc.SetViaDrill(drill)
        nc.SetViaDiameter(max(nc.GetViaDiameter(), ds.m_ViasMinSize, drill + 2 * ds.m_ViasMinAnnularWidth))
        nc.SetTrackWidth(max(nc.GetTrackWidth(), ds.m_TrackMinWidth))
    if clear:
        for t in list(b.GetTracks()):
            b.Remove(t)
    # v256: KiCad's Specctra export writes every rule area as a keepout on its layers. A rule area that forbids
    # neither tracks nor vias only scopes custom DRC rules (tau-zero's neck-down areas round its BGAs): exported,
    # FreeRouting saw 2444 "fixed via <-> obstacle" violations, walled off both BGA fields and routed nothing.
    for z in list(b.Zones()):
        if z.GetIsRuleArea() and not z.GetDoNotAllowTracks() and not z.GetDoNotAllowVias():
            b.Remove(z)
    b.Save(pcb)
    b = pcbnew.LoadBoard(pcb)
    sys.exit(0 if pcbnew.ExportSpecctraDSN(b, path) else 3)
ok = pcbnew.ImportSpecctraSES(b, path)
if ok:
    if clear:  # "1" on import: refill the zones round the new tracks
        pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    b.Save(pcb)
sys.exit(0 if ok else 4)
"""


def _fetch(url: str, digest: str, dest: Path) -> Path:
    if dest.exists() and sha256(dest.read_bytes()).hexdigest() == digest:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:  # noqa: S310 - pinned https URL
        shutil.copyfileobj(r, f)
    got = sha256(tmp.read_bytes()).hexdigest()
    if got != digest:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{url}: sha256 {got} does not match the published {digest}")
    tmp.replace(dest)
    return dest


def java() -> str:
    """A Java 25+ runtime: $REA_JAVA, else the cached Temurin JRE (fetched once)."""
    if os.environ.get("REA_JAVA"):
        return os.environ["REA_JAVA"]
    root = CACHE / "jre"
    found = sorted(root.glob("jdk-25*/bin/java"))
    if found:
        return str(found[-1])
    tgz = _fetch(JRE[1], JRE[2], root / "jre.tar.gz")
    with tarfile.open(tgz) as t:
        t.extractall(root, filter="data")
    return str(sorted(root.glob("jdk-25*/bin/java"))[-1])


def freerouting_jar() -> Path:
    return _fetch(FREEROUTING[1], FREEROUTING[2], CACHE / "freerouting" / f"freerouting-{FREEROUTING[0]}.jar")


def kicad_python() -> str:
    """A Python that can import KiCad's pcbnew ($KICAD_PYTHON, else the system python3)."""
    for exe in (os.environ.get("KICAD_PYTHON"), "/usr/bin/python3", shutil.which("python3")):
        if exe and subprocess.run([exe, "-c", "import pcbnew"], capture_output=True).returncode == 0:
            return exe
    raise RuntimeError("no Python with KiCad's pcbnew module (set KICAD_PYTHON)")


def _hms(seconds: float) -> str:
    """FreeRouting's job timeout. Set it on every call: ~/.config/freerouting/freerouting.json (written by the GUI)
    held "00:06:00", and every rea-hw route on that machine silently stopped after 6 minutes (RK3588, 11 Nov)."""
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def preexisting_violations(log: str) -> int:
    """Clearance violations FreeRouting found in the loaded board (fixed items it cannot move round)."""
    m = re.search(r"Board has (\d+) pre-existing clearance violation", log)
    return int(m.group(1)) if m else 0


def unrouted(log: str) -> int | None:
    m = re.findall(r"\((\d+) unrouted and (\d+) violations\)", log)
    return int(m[-1][0]) if m else None


def _bytes(size: str) -> int | None:
    m = re.fullmatch(r"\s*(\d+)\s*([kmgt]?)i?b?\s*", size.lower())
    return int(m[1]) * 1024 ** "_kmgt".index(m[2] or "_") if m else None


def cgroup_memory_limit(proc: Path = Path("/proc/self/cgroup"), root: Path = Path("/sys/fs/cgroup")) -> int | None:
    """The tightest memory limit on this process's cgroup and its parents (cgroup v2 ``memory.max``, v1
    ``memory.limit_in_bytes``), or None when nothing limits it."""
    limits = []
    try:
        lines = proc.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        _, ctrl, path = line.split(":", 2)
        if ctrl and "memory" not in ctrl.split(","):
            continue
        base = root if not ctrl else root / "memory"
        here = base / path.lstrip("/")
        while True:
            for name in ("memory.max", "memory.limit_in_bytes"):
                try:
                    v = (here / name).read_text().strip()
                except OSError:
                    continue
                if v.isdigit() and int(v) < 1 << 60:  # v1 writes ~2^63 for "no limit"
                    limits.append(int(v))
            if here == base or base not in here.parents:
                break
            here = here.parent
    return min(limits) if limits else None


def fit_heap(heap: str, limit: int | None = None) -> str:
    """``heap``, or half the container's memory limit if that is smaller. A Builder workspace pod has 12 GiB for the
    runner, the agent, KiCad and FreeRouting together; the pipeline's 10 GB heap could take the whole pod down (a
    container's OOM kill takes every process in it), where a too-small heap only fails this one route."""
    limit = cgroup_memory_limit() if limit is None else limit
    want = _bytes(heap)
    if not limit or want is None or want <= limit // 2:
        return heap
    return f"{max(256, limit // 2 // 1024 ** 2)}m"


def _board_rules(pcb: Path) -> dict:
    pro = pcb.with_suffix(".kicad_pro")
    try:
        return json.loads(pro.read_text())["board"]["design_settings"]["rules"]
    except (OSError, ValueError, KeyError):
        return {}


def dsn_rules(dsn: str, rules: dict) -> tuple[str, dict[float, tuple[float, float]]]:
    """v183: make FreeRouting keep rules it does not model. Returns the patched DSN and {drawn via mm: real via mm}.

    - Hole clearance: FreeRouting knows copper clearance only, and ignores a via_wire clearance class. Each via
      padstack is drawn larger by what the hole rule asks beyond the copper clearance (0.25/0.15 mm vias, 0.20 mm hole
      rule, 0.09 mm clearance: drawn 0.37 mm), so its copper clearance from the drawn ring is the hole clearance from
      the drill; the vias go back to their real size and drill on import (KiCad's session import takes the size from
    the padstack but the drill from the net's class: a re-sized class gave 0.25 mm vias with 0.33 mm drills).
    - KiCad's export gives smd-to-smd a clearance of a quarter of the rule (22.5 um on tau-zero): set it to the rule.
    Tau-zero (7 Dec): 587 DRC errors from FreeRouting's copper before, 6 after (with automatic neck-down off)."""
    clr_um = float(rules.get("min_clearance", 0.1)) * 1000
    hole_um = float(rules.get("min_hole_clearance", 0.25)) * 1000
    sizes: dict[float, float] = {}

    def stack(m):
        block = m.group(0)
        head = re.match(r'\(padstack "Via\[\d-\d\]_(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)_um"', block.strip())
        if not head:
            return block
        d, h = float(head.group(1)), float(head.group(2))
        grow = max(0.0, hole_um - (d - h) / 2 - clr_um)
        if grow <= 0:
            return block
        d2 = round(d + 2 * grow)
        sizes[round(d2 / 1000, 4)] = (round(d / 1000, 4), round(h / 1000, 4))
        return re.sub(r"\(circle (\S+) " + re.escape(head.group(1)) + r"\)", lambda q: f"(circle {q.group(1)} {d2})", block)

    pad_re = r'\(padstack "Via\[[^"]*"\s*(?:\((?:[^()]|\([^()]*\))*\)\s*)*\)'
    fixed_copies = []
    if os.environ.get("REA_DSN_FIXED_VIAS", "0") != "0":  # opt-in: no FreeRouting gain (264 unrouted either way) and KiCad rejects the renamed padstacks on import
        # v183 (14 Dec): the board's own vias keep their real size. Drawn 0.37 mm on tau-zero's 0.65 mm fan-out grid,
        # they overlapped their neighbours (FreeRouting: "174 pre-existing unfixable clearance violations") and shut
        # every channel between them, so FreeRouting escaped 776 of 1066 SoC pins. Only the vias it places are grown.
        for m in re.finditer(pad_re, dsn):
            blk = m.group(0)
            fixed_copies.append(re.sub(r'\(padstack "(Via\[[^"]*)"', r'(padstack "\1_fixed"', blk, count=1))
    out = re.sub(pad_re, stack, dsn)
    if fixed_copies:
        last = list(re.finditer(pad_re, out))[-1]
        out = out[:last.end()] + "\n    " + "\n    ".join(fixed_copies) + out[last.end():]
        out = re.sub(r'\(via "(Via\[[^"]*)"(\s+-?\d)', r'(via "\1_fixed"\2', out)
    out = re.sub(r"\(clearance [\d.]+ \(type smd_smd\)\)", f"(clearance {clr_um:g} (type smd_smd))", out)
    return out, sizes


def strip_violations(pro: str | Path, pcb: str | Path, min_track: float | None = None,
                     keep: set[str] | None = None) -> int:
    """Remove every track and via KiCad's DRC flags as an error, and every track below the minimum width: what an
    external router left that the board's rules do not allow. The completion router reconnects the nets. ``keep``:
    uuids that are never removed (the copper on the board before the external router ran: 7 Dec, the pipeline's
    re-sized net classes made the planned high-speed routing read as violations and it went with the rest)."""
    from . import routing as rt

    pro, pcb = Path(pro), Path(pcb)
    with tempfile.TemporaryDirectory(prefix="rea-strip-") as td:
        out = Path(td) / "drc.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--format", "json", "-o", str(out), str(pcb)],
                       capture_output=True, timeout=1800)
        try:
            data = json.loads(out.read_text())
        except (OSError, ValueError):
            return 0
    bd = rt.load(pcb)
    ours = {t.uuid for t in bd.tracks} | {v.uuid for v in bd.vias}
    bad = {it.get("uuid") for v in data.get("violations", []) if v.get("severity") == "error"
           for it in v.get("items", []) if it.get("uuid") in ours}
    mt = min_track if min_track is not None else float(bd.rules.get("min_track_width", 0.0))
    bad |= {t.uuid for t in bd.tracks if t.w < mt - 1e-6}
    if keep:  # by geometry: the session import gives every track and via a new uuid
        kept = {t.uuid for t in bd.tracks if copper_key(t) in keep} | {v.uuid for v in bd.vias if copper_key(v) in keep}
        bad -= kept
    return rt.remove_items(pcb, {b for b in bad if b})


def copper_key(o) -> tuple:
    """A track's or via's identity across a FreeRouting round trip (net, layer and ends to 1 um)."""
    if hasattr(o, "a"):
        a, b = sorted([(round(o.a[0], 3), round(o.a[1], 3)), (round(o.b[0], 3), round(o.b[1], 3))])
        return ("t", o.net, o.layer, a, b)
    return ("v", o.net, round(o.x, 3), round(o.y, 3))


POWER_NET = re.compile(r"(^|/)(\+|VDD|VCC|VBUS)|_?5V\b|-(LX|SW)\d*\)$", re.I)


def critical_nets(pcb) -> set[str]:
    """Signal nets with a pin on a fine-pitch (<= 0.5 mm) IC or on a BGA's outer ring."""
    import math as _m

    from . import routing as rt

    bd = rt.load(pcb)
    out: set[str] = set()
    arrs = rt.arrays(bd)
    arr_refs = {a.ref for a in arrs}
    for a in arrs:
        out |= {p.net for p in a.pads if p.net and a.ring.get(id(p)) == 0 and rt.net_kind(p.net) == "signal"}
    by: dict[str, list] = {}
    for p in bd.pads:
        by.setdefault(p.ref, []).append(p)
    for ref, ps in by.items():
        if ref in arr_refs or not ref.upper().startswith("U") or len(ps) < 8:
            continue
        pitch = min((_m.dist((p.x, p.y), (q.x, q.y)) for i, p in enumerate(ps) for q in ps[i + 1:]
                     if _m.dist((p.x, p.y), (q.x, q.y)) > 0.05), default=9)
        if pitch <= 0.5 + 1e-6:
            out |= {p.net for p in ps if p.net and rt.net_kind(p.net) == "signal"}
    return {n for n in out if not n.lower().startswith("unconnected")}


def hispeed_match(pcb, g) -> list[str]:
    from . import hispeed
    from . import routing as rt

    return hispeed.match(sorted(rt.load(pcb).nets()), g.nets)


def _completion_log():
    """REA_COMPLETION_LOG=<file>: the completion router's per-net lines go there (bench runs), else nowhere."""
    path = os.environ.get("REA_COMPLETION_LOG")
    if not path:
        return lambda *a: None

    def log(*a):
        with open(path, "a") as f:
            print(*a, file=f)
    return log


def complete_rest(pcb: str | Path, groups: list, max_seconds: float = 900, only: re.Pattern | None = None,
                  nets_only: set[str] | None = None) -> dict:
    """v183: join the remaining pieces of every net that is not high-speed (signals and power alike; planes count
    as connections) with hs-route in completion mode, on every signal layer. Returns routed/failed counts.
    ``only``: just the nets it matches (the power-first pass)."""
    from . import hispeed, hsroute
    from . import routing as rt

    pcb = Path(pcb)
    bd = rt.load(pcb)
    hs = {n for g in groups for n in hispeed.match(sorted(bd.nets()), g.nets)}
    cnt: dict[str, int] = {}
    for p in bd.pads:
        if p.net:
            cnt[p.net] = cnt.get(p.net, 0) + 1
    others = sorted(n for n, c in cnt.items() if c >= 2 and n not in hs and (only is None or only.search(n))
                    and (nets_only is None or n in nets_only))
    if not others:
        return {"routed": 0, "partial": 0, "failed": 0}
    sig = [L for L in bd.copper if L not in rt.plane_layers(bd)]
    arr = {p.net for a in rt.arrays(bd) for p in a.pads if p.net}
    routed = partial = failed = 0
    for part in ([n for n in others if n in arr], [n for n in others if n not in arr]):  # BGA nets first
        if part:
            # filled copper, not outlines: a GND pour island that routing cut off holds a pad the outline would
            # count as connected (tau-zero: 9 GND items left)
            r = hsroute.route_groups(pcb, groups, None, nets=[hispeed.bare(n) for n in part], layers=sig,
                                     max_seconds=max_seconds / 2, complete=True, log=_completion_log(),
                                     zones=rt.filled_zones(pcb))
            routed += len(r.get("routed", []))
            partial += len(r.get("partial", []))
            failed += len(r.get("failed", []))
    return {"routed": routed, "partial": partial, "failed": failed}


def loose_pairs(pcb: str | Path, groups: list, max_seconds: float = 600) -> dict:
    """Differential pairs (by name: X_P/X_N, XP/XN, X_DP/X_DM ...) outside every high-speed group, each with at least
    two pads per half and no copper yet, routed as pairs by hs-route on every signal layer. Returns
    {"pairs", "routed", "failed"}."""
    from . import hispeed, hsroute
    from . import routing as rt

    pcb = Path(pcb)
    bd = rt.load(pcb)
    hs = {n for g in groups for n in hispeed.match(sorted(bd.nets()), g.nets)}
    cnt: dict[str, int] = {}
    for p in bd.pads:
        if p.net:
            cnt[p.net] = cnt.get(p.net, 0) + 1
    rest = sorted(n for n, c in cnt.items() if c >= 2 and n not in hs and not POWER_NET.search(n))
    prs, _ = hispeed.pairs(rest)
    if not prs:
        return {"pairs": 0, "routed": 0, "failed": 0}
    sig = [L for L in bd.copper if L not in rt.plane_layers(bd)]
    r = hsroute.route_groups(pcb, groups, None, nets=[hispeed.bare(n) for pr in prs for n in pr], layers=sig,
                             max_seconds=max_seconds, log=_completion_log())
    return {"pairs": len(prs), "routed": len(r.get("routed", [])), "partial": len(r.get("partial", [])),
            "failed": len(r.get("failed", [])),
            "rolled_back": len(r.get("rolled_back", []))}


def rescue_fanout(pcb: str | Path, groups: list, max_seconds: float = 300) -> dict:
    """v183 (14 Dec): an area array's signal ball whose net is still open and has no via of its own gets a dog-bone
    via now, and completion joins those nets again. Tau-zero 10L: outer-ring balls escape on the top layer by plan;
    RESET (A16) faces the PMIC 2 mm away and PF2 (K1) the board's busy edge; once their top-layer exit was taken
    nothing gave them a via. Returns {"balls", "vias", "completion"}."""
    from . import hsroute
    from . import routing as rt

    pcb = Path(pcb)
    bd = rt.load(pcb)
    zones = rt.filled_zones(pcb)
    hs = {n for g in groups for n in hispeed_match(pcb, g)}
    out = {"balls": 0, "vias": 0}
    want: dict[str, list[str]] = {}
    for arr in rt.arrays(bd):
        for p in arr.pads:
            n = p.net
            if not n or n in hs or POWER_NET.search(n) or re.search(r"(^|/)GND$", n):
                continue
            if any(v.net == n and math.dist((v.x, v.y), (p.x, p.y)) < 0.8 for v in bd.vias):
                continue
            if len(hsroute.islands(bd, n, zones)) < 2:
                continue
            want.setdefault(arr.ref, []).append(n)
    nets: set[str] = set()
    for ref, ns in want.items():
        out["balls"] += len(ns)
        try:
            r = rt.fanout(pcb, ref, "auto", 0, nets=ns)
            out["vias"] += r["added"]["vias"]
            nets |= {v["net"] for v in r["vias"]}
        except Exception as exc:  # noqa: BLE001
            out.setdefault("errors", []).append(f"{ref}: {type(exc).__name__}: {exc}"[:200])
    if nets:
        out["completion"] = complete_rest(pcb, groups, max_seconds=max_seconds, nets_only=nets)
    return out


def negotiate_rest(pcb: str | Path, groups: list, keep: set | None = None, max_seconds: float = 900,
                   log=None) -> dict:
    """v183 (14 Dec): negotiated completion for what completion left open (``hsroute.negotiate_open``). Signal nets
    only: high-speed, power and GND copper never moves, nor a ball's own dog-bone stub and via, nor what was on the
    board before routing (``keep``: geometry keys)."""
    from . import hispeed, hsroute
    from . import routing as rt

    pcb = Path(pcb)
    bd = rt.load(pcb)
    hs = {n for g in groups for n in hispeed.match(sorted(bd.nets()), g.nets)}
    keep = keep or set()
    balls_of: dict[str, list] = {}
    for arr in rt.arrays(bd):
        for p in arr.pads:
            if p.net:
                balls_of.setdefault(p.net, []).append((p.x, p.y))

    def movable(n: str) -> bool:
        return bool(n) and n not in hs and not POWER_NET.search(n) and not re.search(r"(^|/)GND$", n)

    def fixed(o) -> bool:
        if copper_key(o) in keep:
            return True
        own = balls_of.get(o.net, [])
        if hasattr(o, "a"):
            return o.length < 0.8 and any(min(math.dist(o.a, b), math.dist(o.b, b)) < 0.01 for b in own)
        return any(math.dist((o.x, o.y), b) < 0.8 for b in own)

    return hsroute.negotiate_open(pcb, movable, fixed, max_seconds=max_seconds, log=log or _completion_log())


def ripup_rest(pcb: str | Path, groups: list, keep: set | None = None, max_seconds: float = 900,
               max_blockers: int = 4, log=None, only: list[str] | None = None) -> dict:
    """v183 (10 Dec): rip-up and re-route for what completion could not join.

    Tau-zero after the router step: 50 signal nets left, every one "walled in" by tracks FreeRouting had laid (20 of
    them U1 balls whose channel a FreeRouting track took). The completion router cannot move another net's copper, so
    for each such net: remove the routed copper of the (at most ``max_blockers``) signal nets whose tracks hug its
    stuck piece, join the stuck net, re-join the ripped nets, and keep the move only if more of those nets are whole
    than before. Copper in ``keep`` (geometry keys: what was there before routing, high-speed and power) is never
    ripped, nor are high-speed or power nets. Returns {"tried", "kept", "gained", "seconds"}."""
    from . import hispeed, hsroute
    from . import routing as rt

    pcb = Path(pcb)
    t0 = time.time()
    keep = keep or set()
    say = log or (lambda *a: None)
    bd = rt.load(pcb)
    hs = {n for g in groups for n in hispeed.match(sorted(bd.nets()), g.nets)}
    sig = [L for L in bd.copper if L not in rt.plane_layers(bd)]
    zones = rt.filled_zones(pcb)
    cnt: dict[str, int] = {}
    for p in bd.pads:
        if p.net:
            cnt[p.net] = cnt.get(p.net, 0) + 1

    def movable(n: str) -> bool:
        return bool(n) and n not in hs and not POWER_NET.search(n) and not re.search(r"(^|/)GND$", n)

    def opened(b, nets) -> int:  # open joins left: what KiCad counts as unconnected items, near enough
        return sum(len(hsroute.islands(b, n, zones)) - 1 for n in nets)

    balls_of: dict[str, list] = {}
    for arr in rt.arrays(bd):
        for p in arr.pads:
            if p.net:
                balls_of.setdefault(p.net, []).append((p.x, p.y))

    def fanout(o) -> bool:  # a ball's own dog-bone stub or via stays; anything else a router laid may move
        own = balls_of.get(o.net, [])
        if hasattr(o, "a"):
            return o.length < 0.8 and any(min(math.dist(o.a, b), math.dist(o.b, b)) < 0.01 for b in own)
        return any(math.dist((o.x, o.y), b) < 0.8 for b in own)

    todo = sorted(n for n, c in cnt.items() if c >= 2 and movable(n) and len(hsroute.islands(bd, n, zones)) > 1)
    if only:
        todo = [n for n in todo if hispeed.bare(n) in only]
    out = {"tried": 0, "kept": 0, "gained": 0, "open_before": len(todo)}
    snap = pcb.with_suffix(".ripup-snap")
    for n in todo:
        if time.time() - t0 > max_seconds:
            break
        bd = rt.load(pcb)
        if len(hsroute.islands(bd, n, zones)) <= 1:
            continue  # joined by an earlier move
        isl = hsroute.islands(bd, n, zones)
        walls = [x for x in hsroute._neighbours(bd, n, pieces=isl)  # round every piece: either end may be sealed
                 if str(x.get("what", "")).startswith(("track", "via"))]
        by_bare = {hispeed.bare(o): o for o in bd.nets()}
        blockers = []
        for x in sorted(walls, key=lambda x: x["dist"]):  # nearest first
            o = by_bare.get(x["net"])
            if o and o != n and movable(o) and o not in blockers:
                blockers.append(o)
        blockers = blockers[:max_blockers]
        if not blockers:
            continue
        nets = [n] + blockers
        before = opened(bd, nets)
        uu = {t.uuid for t in bd.tracks if t.net in blockers and copper_key(t) not in keep and t.uuid
              and not fanout(t)}
        uu |= {v.uuid for v in bd.vias if v.net in blockers and copper_key(v) not in keep and v.uuid
               and not fanout(v)}
        if not uu:
            continue
        out["tried"] += 1
        shutil.copy2(pcb, snap)
        best = (before, None)
        # the ripped nets first and the stuck one last, the stuck one first, then one at a time
        for order in ([blockers, [n]], [[n], blockers], [[x] for x in blockers] + [[n]]):
            shutil.copy2(snap, pcb)
            rt.remove_items(pcb, uu)
            for part in order:
                hsroute.route_groups(pcb, groups, None, nets=[hispeed.bare(x) for x in part], layers=sig,
                                     max_seconds=60, complete=True, log=_completion_log(), zones=zones)
            after = opened(rt.load(pcb), nets)
            if after < best[0]:
                best = (after, pcb.read_bytes())
            if after == 0:
                break
        say(f"  try {hispeed.bare(n)} | rip {', '.join(map(hispeed.bare, blockers))} ({len(uu)} items) | open "
            f"{before} -> {best[0]}")
        if best[1] is not None:
            pcb.write_bytes(best[1])
            out["kept"] += 1
            out["gained"] += before - best[0]
            say(f"rip-up: {hispeed.bare(n)} past {', '.join(map(hispeed.bare, blockers))}: {before} -> {best[0]} open")
        else:
            shutil.copy2(snap, pcb)
    snap.unlink(missing_ok=True)
    out["seconds"] = round(time.time() - t0)
    return out


def ignore_args(ignore_classes: list[str] | None) -> list[str]:
    """FreeRouting arguments that leave whole net classes alone (v258).

    - FreeRouting 2.5 no longer honours the deprecated "-inc": it warns and routes every class. A tau-zero trial
      that should route the DDR command bus only routed all 591 nets; the settings path works.
    - Its BGA fan-out stage does not check the exclusion and escapes every SMD pin, ignored classes too (that trial:
      189 Power and 240 Default stubs). With fan-out off a whole-board run left 246 of 378 connections open (240 with
      fan-out), 2 DRC errors instead of 26, and no HDMI or USB track changed (before: 19 USB, 5 HDMI)."""
    if not ignore_classes:
        return []
    return ["--router.autorouter.ignore_net_classes=" + ",".join(ignore_classes), "--router.fanout.enabled=false"]


def route(pcb: str | Path, passes: int = 30, clear: bool = False, timeout: int = 1800, refill: bool = False,
          memory: str | None = None, ignore_classes: list[str] | None = None) -> dict:
    """Route ``pcb`` in place. Returns {unrouted, violations, seconds, log}. ``memory`` runs FreeRouting in a
    memory-capped systemd scope (e.g. "16G"). ``ignore_classes``: net classes FreeRouting leaves alone (v170: the
    high-speed ``HS_*`` classes, which are routed first with ``rea-hw hs-route`` and must never be autorouted)."""
    pcb = Path(pcb).resolve()
    py = kicad_python()
    with tempfile.TemporaryDirectory(prefix="rea-route-") as td:
        dsn, ses, script = Path(td) / "board.dsn", Path(td) / "board.ses", Path(td) / "kicad_io.py"
        script.write_text(_PCBNEW)
        p = subprocess.run([py, str(script), "export", str(pcb), str(dsn), "1" if clear else "0"],
                           capture_output=True, text=True, timeout=1800)
        if p.returncode:
            raise RuntimeError(f"DSN export failed: {p.stderr[-800:]}")
        patched, via_sizes = dsn_rules(dsn.read_text(), _board_rules(pcb))
        dsn.write_text(patched)
        # Cap the heap: uncapped, FreeRouting reached 7.5 GB on retro i7 and the OOM killer took it (2 Nov).
        cmd = [java(), "-Xmx" + fit_heap(os.environ.get("REA_ROUTE_HEAP", "3g")), "-jar", str(freerouting_jar()), "-de", str(dsn), "-do", str(ses),
               f"--router.autorouter.max_passes={passes}", f"--router.job_timeout={_hms(max(60, timeout - 120))}",
               # one BGA fan-out pass: RK3588's first escaped 1691 pins in 7 min, two more took 43 min for 969 more
               # and left no time to route (11 Nov)
               "--router.fanout.max_passes=1",
               # v183: no automatic neck-down at pins (it drew 0.067 mm tracks against tau-zero's 0.09 mm minimum)
               "--router.automatic_neckdown=false",
               "--gui.enabled=false"]
        cmd += ignore_args(ignore_classes)
        if memory:
            from .acp.client import memory_capped

            cmd = memory_capped(cmd, memory)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        log = r.stdout + r.stderr
        if os.environ.get("REA_FR_LOG"):  # the whole log (pass-by-pass progress) for timing studies
            Path(os.environ["REA_FR_LOG"]).write_text(log)
        if not ses.exists():
            raise RuntimeError(f"FreeRouting produced no session file:\n{log[-1500:]}")
        micro0 = _micro_vias(pcb.read_text())
        p = subprocess.run([py, str(script), "import", str(pcb), str(ses), "1" if refill else "0"],
                           capture_output=True, text=True, timeout=900)
        if p.returncode:
            raise RuntimeError(f"SES import failed: {p.stderr[-800:]}")
        if via_sizes:  # the vias drawn larger for FreeRouting go back to their real size
            txt = pcb.read_text()
            for drawn, (real, drill) in via_sizes.items():
                txt = re.sub(r"(\(via\b[^()]*(?:\([^()]*\)[^()]*)*?\(size )" + re.escape(f"{drawn:g}")
                             + r"\)(\s*\(drill )[\d.]+\)",
                             lambda m: m.group(1) + f"{real:g})" + m.group(2) + f"{drill:g})", txt)
            pcb.write_text(txt)
        if micro0:  # v185: the session import rebuilds every via; laser microvias come back as wrong-drill vias
            _restore_micro(pcb, micro0)
    m = re.findall(r"completed in ([\d.]+) seconds.*?\((\d+) unrouted and (\d+) violations\)", log)
    out = {"unrouted": unrouted(log), "violations": int(m[-1][2]) if m else None,
           "seconds": float(m[-1][0]) if m else None, "log": log[-3000:], "blocked": preexisting_violations(log)}
    nets = re.findall(r"Net '([^']+)' \((\d+) unrouted", log)
    out["unrouted_nets"] = [n for n, _ in nets][:40]
    return out


_VIA_BLOCK = re.compile(r"\(via\b.*?\(uuid \"[^\"]+\"\)\s*\)", re.S)
_AT = re.compile(r"\(at ([-\d.]+) ([-\d.]+)\)")


def _micro_vias(text: str) -> list[tuple[tuple[float, float], str]]:
    """((x, y), s-expression) of every laser microvia on the board."""
    out = []
    for m in _VIA_BLOCK.finditer(text):
        blk = m.group(0)
        if blk.startswith("(via micro"):
            a = _AT.search(blk)
            if a:
                out.append(((round(float(a.group(1)), 3), round(float(a.group(2)), 3)), blk))
    return out


def _restore_micro(pcb: Path, micro: list) -> None:
    """Put the board's laser microvias back exactly (v185): drop whatever via the session import left at each one's
    position, append the originals."""
    text = pcb.read_text()
    pos = {xy for xy, _ in micro}

    def keep(m):
        a = _AT.search(m.group(0))
        if a and (round(float(a.group(1)), 3), round(float(a.group(2)), 3)) in pos:
            return ""
        return m.group(0)

    text = _VIA_BLOCK.sub(keep, text)
    i = text.rstrip().rfind(")")
    text = text[:i] + "\n".join("\t" + blk for _, blk in micro) + "\n)\n"
    pcb.write_text(text)


_TURN = r"""
import sys, pcbnew
pcb, ref, deg, reach = sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
b = pcbnew.LoadBoard(pcb)
fp = b.FindFootprintByReference(ref)
if fp is None:
    sys.exit(5)
box = fp.GetBoundingBox(False, False)
box.Inflate(pcbnew.FromMM(reach))
poured = {z.GetNetCode() for z in b.Zones() if not z.GetIsRuleArea()}
pads = [p for p in fp.Pads() if p.GetNetCode() > 0 and p.GetNetCode() not in poured]
nets = {p.GetNetCode() for p in pads}
tracks = [t for t in b.GetTracks() if t.GetNetCode() in nets]
# the stubs: pieces touching a pad, then pieces chained to them, while they stay near the connector
touch = []
for p in pads:
    touch += [(p.GetPosition(), p.GetNetCode())]
gone, frontier = set(), [(pt, n) for pt, n in touch]
def near(a, b_):
    return (a - b_).EuclideanNorm() < pcbnew.FromMM(0.05)
changed = True
while changed:
    changed = False
    for t in tracks:
        if id(t) in gone or not (box.Contains(t.GetStart()) or box.Contains(t.GetEnd())):
            continue
        ends = [t.GetStart(), t.GetEnd()] if t.Type() != pcbnew.PCB_VIA_T else [t.GetPosition()]
        hit = any(near(e, pt) and n == t.GetNetCode() for e in ends for pt, n in frontier)
        hit = hit or any(p.HitTest(e) for p in pads if p.GetNetCode() == t.GetNetCode() for e in ends)
        if hit:
            gone.add(id(t))
            frontier += [(e, t.GetNetCode()) for e in ends]
            changed = True
removed = 0
for t in tracks:
    if id(t) in gone:
        b.Remove(t)
        removed += 1
fp.Rotate(fp.GetPosition(), pcbnew.EDA_ANGLE(deg, pcbnew.DEGREES_T))
b.Save(pcb)
print(removed)
"""


def turn_connectors(pcb: str | Path, refs: list[str], deg: float = 180.0, reach_mm: float = 3.0,
                    passes: int = 20) -> dict:
    """Turn one connector in place (about its own origin) and re-route only what that broke: the track stubs of its
    nets within ``reach_mm`` of it are removed and FreeRouting reconnects them, keeping every other track.
    Laptop i12's agents spent a 90-minute turn hand-rerouting seven JST PH sockets after rotating them."""
    pcb = Path(pcb).resolve()
    py = kicad_python()
    removed = 0
    with tempfile.TemporaryDirectory(prefix="rea-turn-") as td:
        script = Path(td) / "turn.py"
        script.write_text(_TURN)
        for ref in refs:  # turn them all, then route once (FreeRouting takes minutes on a dense board)
            p = subprocess.run([py, str(script), str(pcb), ref, str(deg), str(reach_mm)], capture_output=True,
                               text=True, timeout=300)
            if p.returncode == 5:
                raise RuntimeError(f"no footprint {ref} on {pcb.name}")
            if p.returncode:
                raise RuntimeError(f"turning {ref} failed: {p.stderr[-600:]}")
            removed += int((p.stdout.strip() or "0").splitlines()[-1])
    out = route(pcb, passes=passes)
    out["stubs_removed"] = removed
    return out


AUTOROUTE_MIN_UNCONNECTED = 10
# Rip-up and re-route from bare pads only on a board that is mostly unrouted. From bare pads FreeRouting left the
# RK3588 with 644 of 1752 connections open after 50 minutes; its agents had routed all but 8.
CLEAR_MIN_UNCONNECTED = 100  # below this the agent finishes by hand: a router pass costs minutes on a big board


def route_improves(before: dict, after: dict) -> bool:
    """Never trade new DRC errors for fewer open connections or vice versa."""
    return (after["errors"] <= before["errors"] and after["unconnected"] <= before["unconnected"]
            and (after["errors"] < before["errors"] or after["unconnected"] < before["unconnected"]))


def drc_counts(pro: Path, pcb: Path, out: Path, *, refill: bool = True) -> dict:
    """{unconnected, errors} from kicad-cli DRC (optionally refilled, no schematic parity)."""
    from . import kicad

    data = kicad.drc(kicad.Project(pcb.parent, pro, pcb.with_suffix(".kicad_sch"), pcb), out, parity=False, refill=refill)
    errs = [v for v in data.get("violations", []) if v.get("severity") == "error"]
    return {"unconnected": len(data.get("unconnected_items", [])), "errors": len(errs),
            "error_types": dict(Counter(v.get("type") for v in errs).most_common(8))}


def _route_env(pcb: Path, heap: str, **kw) -> dict:
    old = os.environ.get("REA_ROUTE_HEAP")
    os.environ["REA_ROUTE_HEAP"] = heap
    try:
        return route(pcb, **kw)
    finally:
        if old is None:
            os.environ.pop("REA_ROUTE_HEAP", None)
        else:
            os.environ["REA_ROUTE_HEAP"] = old


def hs_classes(pro: str | Path) -> list[str]:
    """The high-speed net classes (``HS_*``) of a project."""
    try:
        d = json.loads(Path(pro).read_text())
    except (OSError, ValueError):
        return []
    from .netclasses import PREFIX

    return [c["name"] for c in d.get("net_settings", {}).get("classes", []) if str(c.get("name", "")).startswith(PREFIX)]


def autoroute_board(pro: str | Path, pcb: str | Path, groups: list, passes: int = 20, timeout: int = 2400,
                    memory: str = "16G", heap: str = "10g", ground_microvias: bool = False) -> dict:
    """The pipeline's router step for one board. On a copy: size the net classes for the stackup and BGA pitch
    (``netclasses.plan``), keep every existing track, let FreeRouting route the rest, refill zones, and DRC it.
    The copy replaces the board only if it leaves fewer opens or errors without increasing either count; the
    agent then length-tunes and finishes the leftovers. Returns the before/after numbers and the plan's notes."""
    from . import netclasses

    pro, pcb = Path(pro).resolve(), Path(pcb).resolve()
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="rea-autoroute-") as td:
        cp_pro, cp_pcb = Path(td) / pro.name, Path(td) / pcb.name
        shutil.copy2(pro, cp_pro)
        shutil.copy2(pcb, cp_pcb)
        if pcb.with_suffix(".kicad_dru").exists():
            shutil.copy2(pcb.with_suffix(".kicad_dru"), cp_pcb.with_suffix(".kicad_dru"))
        before = drc_counts(cp_pro, cp_pcb, Path(td) / "drc-before.json")
        plan = netclasses.plan(cp_pcb, groups, netclasses.Rules.of(json.loads(cp_pro.read_text())))
        applied = netclasses.apply(cp_pro, plan)
        out = {"before": before, "classes": applied, "notes": plan.notes[:12], "kept": False}
        # v170: FreeRouting never routes the high-speed classes (no pairs, no matching, no layer plan): they are
        # routed first, by plan, with `rea-hw hs-route`; FreeRouting gets the rest around them
        ignore = hs_classes(cp_pro)
        out["ignored_classes"] = ignore
        # v183: every surface pad of a plane net gets its via to the plane first (tau-zero: 126 vias, +3V3 30 -> 0)
        from . import routing as rt

        tm = out["timing"] = {}
        # v183 (10 Dec): decoupling caps next to their balls first, after the high-speed routing has its channels and
        # before anything else is routed (tau-zero: 27 of 28 SoC/DRAM caps 4-32 mm away; placed here, 21 moved,
        # power items 25 -> 6-10 with high-speed unchanged; placed before hs-route they cost it 2 nets)
        from . import decap

        if os.environ.get("REA_PLACE_DECAPS", "1") != "0":
            t1 = time.time()
            try:
                dr = decap.place(cp_pcb)
                out["decaps"] = {"far": len(dr.far), "moved": len(dr.moved), "kept": len(dr.stuck),
                                 "summary": dr.summary()[:3000]}
            except Exception as exc:  # noqa: BLE001
                out["decaps"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            tm["decaps"] = round(time.time() - t1)
        if os.environ.get("REA_LOOSE_PAIRS", "0") != "0":  # opt-in: tau-zero 14 Dec 28-40 vs 21 (power 4-8 open)
            # v183 (14 Dec): a differential pair no high-speed group names (tau-zero: Ethernet EPHY_TX/RX) still routes
            # as a pair, coupled, before power and FreeRouting take its corridor. Left to completion as two single
            # nets, EPHY_TXP/TXN were walled in at J1 and ED16 in every run.
            t1 = time.time()
            try:
                out["loose_pairs"] = loose_pairs(cp_pcb, groups)
            except Exception as exc:  # noqa: BLE001
                out["loose_pairs"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            tm["loose_pairs"] = round(time.time() - t1)
        if os.environ.get("REA_CRITICAL_FIRST", "0") != "0":
            # v183: signal nets with a pin where space runs out first (a fine-pitch IC's pin, a BGA's outer-ring
            # ball) are joined before FreeRouting, as power is (tau-zero 10L: the PMIC's, U1's outer row's and the
            # header's nets were the ones left)
            t1 = time.time()
            try:
                out["critical_first"] = complete_rest(cp_pcb, groups, max_seconds=600, nets_only=critical_nets(cp_pcb))
            except Exception as exc:  # noqa: BLE001
                out["critical_first"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            tm["critical_first"] = round(time.time() - t1)
        if os.environ.get("REA_SURFACE_STUBS", "0") != "0":
            # v183: the outer-ring balls' way out of the package, before FreeRouting lays tracks along its edge
            try:
                hs_all = {n for g in groups for n in hispeed_match(cp_pcb, g)}
                out["surface_stubs"] = rt.surface_stubs(cp_pcb, skip_nets=hs_all)
            except Exception as exc:  # noqa: BLE001
                out["surface_stubs"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        t1 = time.time()
        try:
            taps = rt.plane_taps(cp_pcb)
            out["plane_taps"] = {"vias": len(taps["vias"]), "tied": len(taps["tied"]), "skipped": len(taps["skipped"])}
        except Exception as exc:  # noqa: BLE001 - a board the tap search cannot read still routes
            out["plane_taps"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        tm["plane_taps"] = round(time.time() - t1)
        # v183: power before signals. Tau-zero (8 Dec): FreeRouting ran its signals between the 0.4 mm pins of the
        # PMIC (U2) before any power copper existed and sealed its +5V, +1V8 and VDD_SYS pins in; the completion
        # router then found every piece walled in. Rails (and switch nodes) are joined first, FreeRouting routes round.
        if os.environ.get("REA_POWER_FIRST", "1") != "0":
            t1 = time.time()
            try:
                out["power_first"] = complete_rest(cp_pcb, groups, max_seconds=600, only=POWER_NET)
            except Exception as exc:  # noqa: BLE001
                out["power_first"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            tm["power_first"] = round(time.time() - t1)
        pristine = Path(td) / "pristine.kicad_pcb"
        shutil.copy2(cp_pcb, pristine)
        snap_dir = os.environ.get("REA_SNAPSHOT_DIR")
        if snap_dir:  # v183 (14 Dec): experiments on the router stage start here instead of re-running everything
            Path(snap_dir).mkdir(parents=True, exist_ok=True)
            shutil.copy2(cp_pcb, Path(snap_dir) / "pre-fr.kicad_pcb")
            shutil.copy2(cp_pro, Path(snap_dir) / "pre-fr.kicad_pro")
            if os.environ.get("REA_STOP_BEFORE_FR") == "1":
                out["stopped"] = "before FreeRouting (REA_STOP_BEFORE_FR)"
                return out
        _b0 = rt.load(cp_pcb)
        pre_uuids = {copper_key(t) for t in _b0.tracks} | {copper_key(v) for v in _b0.vias}
        # First keep every existing track. If those block the router (fixed vias and stubs it cannot move round:
        # RK3588's 199 dangling fan-out vias gave 2040 such violations and FreeRouting escaped no BGA pin), try again
        # from bare pads. Either result replaces the board only if it is better than before.
        for clear in (False, True):
            if clear and before["unconnected"] < CLEAR_MIN_UNCONNECTED:
                break  # a mostly-routed board keeps the agent's copper (RK3588: 29,477 segments, 8 open)
            if clear and ignore:
                break  # never rip up a board with planned high-speed routing on it
            if clear:
                shutil.copy2(pristine, cp_pcb)
            t1 = time.time()
            use_fr = os.environ.get("REA_FREEROUTING", "1") != "0"
            if use_fr:
                try:
                    r = _route_env(cp_pcb, heap, passes=passes, timeout=timeout, refill=True, memory=memory,
                                   clear=clear, ignore_classes=ignore)
                except (RuntimeError, subprocess.TimeoutExpired) as exc:
                    out.setdefault("attempts", []).append({"clear": clear,
                                                           "error": f"{type(exc).__name__}: {exc}"[:600]})
                    out["error"] = out["attempts"][-1]["error"]
                    continue
                # v183: what FreeRouting left against the rules goes, and our completion router joins every net's
                # remaining pieces with exact geometry (tau-zero: 384 -> 126 unconnected, 0 DRC errors)
                tm["freerouting"] = round(time.time() - t1)
                t1 = time.time()
                out["stripped"] = strip_violations(cp_pro, cp_pcb, keep=pre_uuids)
                tm["strip"] = round(time.time() - t1)
            else:
                # v183 (14 Dec): no FreeRouting; the completion router joins every net (tau-zero 10L: FreeRouting
                # ran 43 min, left 194 unrouted and 187 violations, and its copper walled in what was left)
                r = {"unrouted": None, "violations": None, "seconds": 0}
            if os.environ.get("REA_HDI", "0") != "0":
                # v183 (15 Dec), opt-in: HDI board. Through vias that use only outer layers become blind before
                # completion, and completion's new vias may be blind (tau-zero corner: 412 of 471 vias did not need
                # every layer)
                try:
                    from . import hsroute as _hs
                    from . import openfix as _of

                    out["via_shorten"] = _of.via_shorten(cp_pcb)
                    _hs.BLIND_VIAS = True
                except Exception as exc:  # noqa: BLE001
                    out["via_shorten"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            t1 = time.time()
            out["completion"] = complete_rest(cp_pcb, groups,
                                              max_seconds=float(os.environ.get("REA_COMPLETION_SECONDS",
                                                                               "900" if use_fr else "3600")))
            tm["completion"] = round(time.time() - t1)
            try:  # v183 (14 Dec): tiny gaps closed, dangling fragments gone
                from . import openfix

                br = openfix.bridge(cp_pcb)
                out["bridge"] = {"bridged": len(br["bridged"]), "dangling_removed": br["dangling_removed"]}
            except Exception as exc:  # noqa: BLE001
                out["bridge"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            if os.environ.get("REA_NEGOTIATE", "0") != "0":  # opt-in until it gains on tau-zero
                t1 = time.time()
                try:
                    out["negotiated"] = negotiate_rest(cp_pcb, groups, keep=pre_uuids, max_seconds=float(
                        os.environ.get("REA_NEGOTIATE_SECONDS", "900")))
                except Exception as exc:  # noqa: BLE001
                    out["negotiated"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                tm["negotiated"] = round(time.time() - t1)
            t1 = time.time()
            try:  # the pours stage: a via into every pour island that routing cut off from its plane
                st_ = rt.stitch_pours(cp_pcb)
                out["stitched"] = {"vias": len(st_["vias"]), "skipped": st_["skipped"]}
                if ground_microvias:
                    from . import openfix

                    out["ground_microvias"] = openfix.stitch_ground(cp_pcb)
            except Exception as exc:  # noqa: BLE001
                out["stitched"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            tm["stitch"] = round(time.time() - t1)
            if os.environ.get("REA_RETURN_VIAS", "1") != "0" and groups:
                t1 = time.time()
                try:  # v184: a GND via beside every DDR signal via (RK3588 HDG 3.4.3.2 item 2), checked below by DRC
                    from . import hispeed, openfix

                    ddr_nets = sorted({hispeed.bare(n) for g in groups if re.search(r"DDR|DRAM", g.name, re.I)
                                       for n in hispeed.match(sorted(rt.load(cp_pcb).nets()), g.nets)})
                    if ddr_nets:
                        snap = cp_pcb.read_text()
                        d0 = drc_counts(cp_pro, cp_pcb, Path(td) / "drc-rv0.json")
                        rv = openfix.return_vias(cp_pcb, ddr_nets)
                        d1 = drc_counts(cp_pro, cp_pcb, Path(td) / "drc-rv1.json") if rv["placed"] else d0
                        kept_rv = d1["errors"] <= d0["errors"] and d1["unconnected"] <= d0["unconnected"]
                        if not kept_rv:  # tau-zero 16 Dec: 10 hole-clearance errors lost a whole router step
                            cp_pcb.write_text(snap)
                        out["return_vias"] = {"needed": rv["needed"], "placed": len(rv["placed"]),
                                              "refused": len(rv["refused"]), "kept": kept_rv}
                except Exception as exc:  # noqa: BLE001
                    out["return_vias"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                tm["return_vias"] = round(time.time() - t1)
            from . import kicad

            kicad.refill_zones(kicad.Project(cp_pcb.parent, cp_pro, cp_pcb.with_suffix(".kicad_sch"), cp_pcb))
            report = Path(td) / f"drc-after-{int(clear)}.json"
            after = drc_counts(cp_pro, cp_pcb, report)
            saved = drc_counts(cp_pro, cp_pcb, Path(td) / "saved.json", refill=False)
            data = json.loads(report.read_text())
            att = {"clear": clear, "after": after, "blocked": r.get("blocked", 0),
                   "router": {k: r.get(k) for k in ("unrouted", "violations", "seconds")}}
            out.setdefault("attempts", []).append(att)
            out.update(after=after, router=att["router"], blocked=att["blocked"], cleared=clear,
                       unrouted_nets=r.get("unrouted_nets", [])[:20], log=r.get("log", "")[-2000:])
            out.pop("error", None)
            att["as_saved"] = saved
            att["remaining"] = data["unconnected_items"]
            att["errors"] = [v for v in data["violations"] if v["severity"] == "error"]
            if after == saved and route_improves(before, after):
                att["status"] = "partial" if after["unconnected"] else "connected"
                shutil.copy2(cp_pcb, pcb)
                shutil.copy2(cp_pro, pro)
                out["kept"] = True
                break
            att["status"] = "rolled back"
            att["reason"] = ("saved and refilled DRC disagree" if saved != after
                             else "no improvement without a DRC or connectivity regression")
            if not r.get("blocked"):
                break  # nothing in the way: a bare-pad run would not do better
    out["seconds"] = round(time.time() - t0, 1)
    return out
