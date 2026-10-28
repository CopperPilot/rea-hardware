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
        cmd = [java(), "-jar", str(freerouting_jar()), "-de", str(dsn), "-do", str(ses), "-mp", str(passes),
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
