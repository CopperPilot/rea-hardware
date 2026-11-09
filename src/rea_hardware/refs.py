"""Verified reference parts fetched from their maker, installed into a KiCad project on demand.

Agents guessing a module's board-to-board pinout was the largest single source of P0 review findings on the
CM5 builds (laptop i6, desktop i8/i9: +5 V pins on GND, nRPIBOOT and GLOBAL_EN misplaced). Raspberry Pi publishes
the CM5 IO board KiCad project; we fetch it from Raspberry Pi at use time (it is not redistributed here) and
copy the CM5 symbol, footprint and connector 3D model into the project, plus a pin table for the agents.

    rea-hw ref cm5 hardware/        # -> hardware/rea_refs.kicad_sym, rea_refs.pretty/, rea_refs.3dshapes/,
                                    #    pinout-cm5.md, and lib-table entries named "rea_refs"
"""

from __future__ import annotations

import re
import shutil
import urllib.request
import zipfile
from pathlib import Path

LIB = "rea_refs"
# "CM5" alone or as an ordering code (CM5104032), not inside another word or number (AM5728, CM50, SCM5B)
DETECT = {"cm5": re.compile(r"(?<![A-Za-z0-9])CM5(?:\d{6})?(?![0-9])|Compute[ _-]?Module[ _-]?5", re.I),
          # the Quectel SC200E LTE smart module (any variant: SC200E-EM, SC200EEMNA-..., SC200E_EU)
          "sc200e": re.compile(r"(?<![A-Za-z0-9])SC200E", re.I),
          # the Rockchip RK3588 (FCBGA-1088); not the RK3588S, a different 0.4 mm package and ball map
          "rk3588": re.compile(r"(?<![A-Za-z0-9])RK3588(?![A-Za-z0-9])", re.I)}

REFS = {
    "cm5": {
        "title": "Raspberry Pi Compute Module 5 (2x 100-pin board-to-board)",
        "url": "https://pip-assets.raspberrypi.com/categories/1098-design-files/documents/"
               "RP-008099-DD-1-CM5%20IO%20Board,%20revision%202,%20KiCAD%20files..zip",
        "source": "Raspberry Pi CM5 IO Board rev 2 KiCad files (pip.raspberrypi.com, design files)",
        "symbol_lib": "CM5IO.kicad_sym",
        "symbol": "ComputeModule5-CM5",
        "footprint": "CM5IO.pretty/Raspberry-Pi-5-Compute-Module.kicad_mod",
        "models": "CM5IO.3dshapes",
        "schematic": "CM5IO.kicad_sch",
        # connector pinouts read from the reference netlist (interface facts only, not its circuits)
        # The module itself (a bought part sitting on the two connectors): the real 3D model, not a box. Owner,
        # laptop i11: "we use a stand-in for the 3D model of the CM5". Source: CopperPilot's CM5 carrier project.
        "module_model_url": "https://raw.githubusercontent.com/CopperPilot/CM5-AI-Cam-CopperPilot/main/"
                            "CM5.3dshapes/CM5.step",
        "connectors": {"J5": "MIPI 22-way FFC (DSI/CSI port 0, Hirose FH12-22S-0.5SH)",
                       "J16": "MIPI 22-way FFC (DSI/CSI port 1, Hirose FH12-22S-0.5SH)"},
    },
    # Built from the maker's hardware design (pin table committed as data; see rea_hardware.quectel), not fetched:
    # there is no KiCad or EasyEDA part for it.
    "sc200e": {
        "kind": "generated",
        "title": "Quectel SC200E LTE Cat 4 smart module (LCC+LGA 274, Android)",
        "symbol": "Quectel-SC200E",
        "module": "quectel",
    },
    # Built from Rockchip's datasheet ball table (see rea_hardware.rockchip): 1088 balls, 14 symbol units.
    "rk3588": {
        "kind": "generated",
        "title": "Rockchip RK3588 application processor (FCBGA-1088, 23 x 23 mm, 0.65 mm pitch)",
        "symbol": "Rockchip-RK3588",
        "module": "rockchip",
    },
}


def _cache_dir(name: str) -> Path:
    return Path.home() / ".cache" / "rea-hardware" / "refs" / name


def fetch(name: str) -> Path:
    """Download and unpack the reference project once; returns its directory."""
    ref = REFS[name]
    root = _cache_dir(name)
    done = root / ".ok"
    if done.exists():
        return root
    root.mkdir(parents=True, exist_ok=True)
    zpath = root / "src.zip"
    req = urllib.request.Request(ref["url"], headers={"User-Agent": "rea-hardware (+https://github.com/CopperPilot/rea-hardware)"})
    with urllib.request.urlopen(req, timeout=120) as r, open(zpath, "wb") as f:  # noqa: S310 - fixed https URL
        shutil.copyfileobj(r, f)
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            target = (root / "x" / m.filename).resolve()
            if not str(target).startswith(str((root / "x").resolve())):
                raise RuntimeError(f"unsafe path in reference archive: {m.filename}")
        z.extractall(root / "x")
    done.write_text(ref["url"])
    return root


def _sexpr_block(text: str, start: int) -> str:
    depth = 0
    for j in range(start, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return text[start:j + 1]
    raise ValueError("unbalanced s-expression")


def _find(root: Path, rel: str) -> Path:
    hits = [p for p in (root / "x").rglob(Path(rel).name) if p.as_posix().endswith(rel)]
    if not hits:
        raise FileNotFoundError(f"{rel} not in the reference archive")
    return hits[0]


def symbol_pins(symbol_text: str) -> list[tuple[str, str, str]]:
    """(number, name, electrical type) for every pin of a KiCad symbol block, sorted by number."""
    pins = re.findall(r'\(pin (\w+) \w+.*?\(name "([^"]*)".*?\(number "([^"]*)"', symbol_text, re.S)
    out = [(num, nm, typ) for typ, nm, num in pins]
    return sorted(set(out), key=lambda p: (int(p[0]) if p[0].isdigit() else 10**6, p[0]))


def _ensure_table(path: Path, kind: str, uri: str, name: str = LIB) -> None:
    head = "sym_lib_table" if kind == "sym" else "fp_lib_table"
    descr = "rea verified reference parts" if name == LIB else "parts from their LCSC/EasyEDA library entry"
    entry = f'  (lib (name "{name}")(type "KiCad")(uri "{uri}")(options "")(descr "{descr}"))'
    if path.exists():
        text = path.read_text()
        if f'(name "{name}")' in text:
            return
        text = text.rstrip()
        text = text[:text.rfind(")")] + entry + "\n)\n"
    else:
        text = f"({head}\n  (version 7)\n{entry}\n)\n"
    path.write_text(text)


def install(name: str, project_dir: str | Path) -> dict:
    """Copy the reference symbol, footprint and 3D models into ``project_dir`` (a KiCad project directory)."""
    ref = REFS[name]
    proj = Path(project_dir)
    proj.mkdir(parents=True, exist_ok=True)
    if ref.get("kind") == "generated":
        return _install_generated(name, ref, proj)
    root = fetch(name)

    lib_text = _find(root, ref["symbol_lib"]).read_text()
    i = lib_text.index(f'(symbol "{ref["symbol"]}"')
    sym = _sexpr_block(lib_text, i)
    sym = re.sub(r'\(property "Footprint" "[^"]*"', f'(property "Footprint" "{LIB}:{Path(ref["footprint"]).stem}"', sym)
    sym_path = proj / f"{LIB}.kicad_sym"
    if sym_path.exists():
        existing = sym_path.read_text()
        if f'(symbol "{ref["symbol"]}"' not in existing:
            existing = existing.rstrip()
            sym_path.write_text(existing[:existing.rfind(")")] + "  " + sym + "\n)\n")
    else:
        sym_path.write_text(f'(kicad_symbol_lib\n  (version 20231120)\n  (generator "rea-hardware")\n  {sym}\n)\n')

    _lock_symbol(proj, ref["symbol"], sym)

    fp_dir = proj / f"{LIB}.pretty"
    fp_dir.mkdir(exist_ok=True)
    fp_src = _find(root, ref["footprint"])
    fp_text = fp_src.read_text()
    fp_text = re.sub(r'\(footprint "[^"]*"', f'(footprint "{fp_src.stem}"', fp_text, count=1)
    fp_text = fp_text.replace(f"${{KIPRJMOD}}/{ref['models']}/", f"${{KIPRJMOD}}/{LIB}.3dshapes/")
    (fp_dir / fp_src.name).write_text(fp_text)
    models_dir = proj / f"{LIB}.3dshapes"
    models_dir.mkdir(exist_ok=True)
    for m in re.findall(r'\(model "\$\{KIPRJMOD\}/' + LIB + r'\.3dshapes/([^"]+)"', fp_text):
        src = next((root / "x").rglob(m), None)
        if src:
            shutil.copy(src, models_dir / m)

    _ensure_table(proj / "sym-lib-table", "sym", f"${{KIPRJMOD}}/{LIB}.kicad_sym")
    _ensure_table(proj / "fp-lib-table", "fp", f"${{KIPRJMOD}}/{LIB}.pretty")

    module = _install_module_model(name, ref, models_dir)

    pins = symbol_pins(sym)
    lines = [f"# {ref['title']}: verified pinout", "",
             f"Source: {ref['source']} (fetched from the maker at build time).",
             f"Symbol `{LIB}:{ref['symbol']}`, footprint `{LIB}:{fp_src.stem}`. Use these: do not draw your own.", "",
             "| Pin | Name | Type |", "|---|---|---|"]
    lines += [f"| {n} | {nm} | {t} |" for n, nm, t in pins]
    lines += _connector_tables(root, ref)
    if module:
        lines += ["", "## The module's 3D model", "",
                  f"`{LIB}.3dshapes/{module['stl']}` (STL) and `{module['step']}` (STEP): the real module, "
                  f"{module['size_mm']} mm, origin at its corner, connectors on its underside (z < 0). Use it as the "
                  "purchased module's `model` (copy it under case/purchased/ and place it on the board's connectors); "
                  "a box stand-in fails `mech.meshes`."]
    pinout = proj / f"pinout-{name}.md"
    pinout.write_text("\n".join(lines) + "\n")
    return {"symbol": f"{LIB}:{ref['symbol']}", "footprint": f"{LIB}:{fp_src.stem}", "pins": len(pins),
            "pinout": str(pinout), "module_model": module}


def _add_symbol(proj: Path, symbol: str, block: str) -> None:
    sym_path = proj / f"{LIB}.kicad_sym"
    if sym_path.exists():
        existing = sym_path.read_text()
        if f'(symbol "{symbol}"' not in existing:
            existing = existing.rstrip()
            sym_path.write_text(existing[:existing.rfind(")")] + "  " + block + "\n)\n")
    else:
        sym_path.write_text(f'(kicad_symbol_lib\n  (version 20231120)\n  (generator "rea-hardware")\n  {block}\n)\n')
    _lock_symbol(proj, symbol, block)


def generated_module(name: str):
    """The module that builds a generated reference part (install_into, pins, verify)."""
    import importlib

    return importlib.import_module(f".{REFS[name].get('module', 'quectel')}", __package__)


def _install_generated(name: str, ref: dict, proj: Path) -> dict:
    """A part rea builds from the maker's documents (rea_hardware.quectel, rea_hardware.rockchip): symbol,
    footprint, STEP, pinout."""
    part = generated_module(name)
    got = part.install_into(proj, proj / f"{LIB}.3dshapes")
    _add_symbol(proj, ref["symbol"], got["symbol_block"])
    _ensure_table(proj / "sym-lib-table", "sym", f"${{KIPRJMOD}}/{LIB}.kicad_sym")
    _ensure_table(proj / "fp-lib-table", "fp", f"${{KIPRJMOD}}/{LIB}.pretty")
    pinout = proj / f"pinout-{name}.md"
    pinout.write_text(got["pinout"])
    return {"symbol": f"{LIB}:{ref['symbol']}", "footprint": got["footprint"], "pins": len(part.pins()),
            "pinout": str(pinout), "module_model": None}


def _install_module_model(name: str, ref: dict, models_dir: Path) -> dict | None:
    """Fetch the module's STEP once, and write it plus an STL (for the case-side scene) into the project."""
    url = ref.get("module_model_url")
    if not url:
        return None
    cache = _cache_dir(name) / "module.step"
    if not cache.exists():
        req = urllib.request.Request(url, headers={"User-Agent": "rea-hardware"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r, open(cache, "wb") as f:  # noqa: S310 - fixed URL
                shutil.copyfileobj(r, f)
        except OSError:
            return None
    step = models_dir / f"{name.upper()}_module.step"
    stl = step.with_suffix(".stl")
    shutil.copy(cache, step)
    try:
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.StlAPI import StlAPI_Writer

        from .lcsc_parts import _bounds, _step_shape

        shape = _step_shape(cache)
        BRepMesh_IncrementalMesh(shape, 0.15, False, 0.5, True)
        w = StlAPI_Writer()
        w.ASCIIMode = False  # binary: the ASCII export of this module is 200 MB
        w.Write(shape, str(stl))
        size = [round(float(x), 2) for x in (_bounds(shape)[1] - _bounds(shape)[0])]
    except Exception:  # noqa: BLE001 - no OCP: the STEP alone
        return {"step": step.name, "stl": None, "size_mm": None}
    return {"step": step.name, "stl": stl.name, "size_mm": size}


def auto_install(workspace: Path) -> list[dict]:
    """Install every reference part the locked spec mentions into each board project directory that mentions it
    (the main board in hardware/, sub-boards in hardware/<id>/). Network failures are reported, not raised."""
    import yaml

    spec = yaml.safe_load((workspace / "rea" / "spec.yaml").read_text()) or {}
    out = []
    boards = [("main", workspace / "hardware", {k: v for k, v in spec.items() if k != "sub_boards"})]
    boards += [(sb.get("id", "?"), workspace / "hardware" / sb.get("id", "?"), sb) for sb in spec.get("sub_boards") or []]
    for bid, proj, part in boards:
        text = yaml.safe_dump(part)
        for name, pat in DETECT.items():
            if pat.search(text):
                try:
                    out.append({"board": bid, "ref": name, **install(name, proj)})
                except Exception as e:  # noqa: BLE001 - a missing reference must not stop the build
                    out.append({"board": bid, "ref": name, "error": f"{type(e).__name__}: {e}"})
    return out


def _connector_tables(root: Path, ref: dict) -> list[str]:
    """Pin -> signal tables for the reference board's named connectors, read from its netlist (kicad-cli)."""
    import subprocess
    import tempfile
    import xml.etree.ElementTree as ET

    if not ref.get("connectors"):
        return []
    sch = _find(root, ref["schematic"])
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "net.xml"
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "--output", str(out),
                        str(sch)], cwd=sch.parent, capture_output=True, text=True, timeout=300, check=False)
        if not out.exists():
            return ["", "(connector pinouts unavailable: kicad-cli could not export the reference netlist)"]
        net = ET.parse(out).getroot()
    lines: list[str] = []
    for refdes, title in ref["connectors"].items():
        pins: dict[int, str] = {}
        for n in net.iter("net"):
            for node in n.iter("node"):
                if node.get("ref") == refdes and node.get("pin", "").isdigit():
                    pins[int(node.get("pin"))] = n.get("name", "").rsplit("/", 1)[-1]
        if not pins:
            continue
        lines += ["", f"## {title}", "", "Signal names as on the CM5 (see the table above).", "",
                  "| Pin | Signal |", "|---|---|"]
        lines += [f"| {k} | {'(not connected)' if v.startswith(('unconnected', 'Net-(')) else v} |"
                  for k, v in sorted(pins.items())]
    return lines


LOCK = f"{LIB}.lock.json"


def _sym_hash(text: str) -> str:
    import hashlib

    return hashlib.sha1(re.sub(r"\s+", " ", text).encode()).hexdigest()


def _lock_symbol(proj: Path, name: str, text: str) -> None:
    """Record an installed symbol's hash: the library holds verified parts only (desktop i12's agent added five
    hand-drawn symbols, one with two pins swapped, to rea_refs)."""
    import json

    path = proj / LOCK
    lock = json.loads(path.read_text()) if path.exists() else {}
    lock[name] = _sym_hash(text)
    path.write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n")


def library_problems(proj: Path) -> list[str]:
    """Symbols in rea_refs.kicad_sym that rea did not install, or that changed since it did."""
    import json

    lib = proj / f"{LIB}.kicad_sym"
    if not lib.exists():
        return []
    path = proj / LOCK
    lock = json.loads(path.read_text()) if path.exists() else {}
    text = lib.read_text()
    out = []
    for m in re.finditer(r'\(symbol "([^"]+)"', text):
        name = m.group(1)
        if re.search(r"_\d+_\d+$", name):  # a unit block inside a symbol
            continue
        if name not in lock:
            out.append(f"{name} is in {LIB}.kicad_sym but is not a verified reference part; move it to the "
                       f"project's own symbol library")
        elif _sym_hash(_sexpr_block(text, m.start())) != lock[name]:
            out.append(f"{name} in {LIB}.kicad_sym was edited after rea installed it")
    return out
