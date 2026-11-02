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

import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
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
    b.Save(pcb)
    b = pcbnew.LoadBoard(pcb)
    sys.exit(0 if pcbnew.ExportSpecctraDSN(b, path) else 3)
ok = pcbnew.ImportSpecctraSES(b, path)
if ok:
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


def unrouted(log: str) -> int | None:
    m = re.findall(r"\((\d+) unrouted and (\d+) violations\)", log)
    return int(m[-1][0]) if m else None


def route(pcb: str | Path, passes: int = 30, clear: bool = False, timeout: int = 1800) -> dict:
    """Route ``pcb`` in place. Returns {unrouted, violations, seconds, log}."""
    pcb = Path(pcb).resolve()
    py = kicad_python()
    with tempfile.TemporaryDirectory(prefix="rea-route-") as td:
        dsn, ses, script = Path(td) / "board.dsn", Path(td) / "board.ses", Path(td) / "kicad_io.py"
        script.write_text(_PCBNEW)
        p = subprocess.run([py, str(script), "export", str(pcb), str(dsn), "1" if clear else "0"],
                           capture_output=True, text=True, timeout=300)
        if p.returncode:
            raise RuntimeError(f"DSN export failed: {p.stderr[-800:]}")
        # Cap the heap: uncapped, FreeRouting reached 7.5 GB on retro i7 and the OOM killer took it (2 Nov).
        cmd = [java(), "-Xmx3g", "-jar", str(freerouting_jar()), "-de", str(dsn), "-do", str(ses), "-mp", str(passes),
               "--gui.enabled=false"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        log = r.stdout + r.stderr
        if not ses.exists():
            raise RuntimeError(f"FreeRouting produced no session file:\n{log[-1500:]}")
        p = subprocess.run([py, str(script), "import", str(pcb), str(ses), "0"],
                           capture_output=True, text=True, timeout=300)
        if p.returncode:
            raise RuntimeError(f"SES import failed: {p.stderr[-800:]}")
    m = re.findall(r"completed in ([\d.]+) seconds.*?\((\d+) unrouted and (\d+) violations\)", log)
    out = {"unrouted": unrouted(log), "violations": int(m[-1][2]) if m else None,
           "seconds": float(m[-1][0]) if m else None, "log": log[-3000:]}
    nets = re.findall(r"Net '([^']+)' \((\d+) unrouted", log)
    out["unrouted_nets"] = [n for n, _ in nets][:40]
    return out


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
