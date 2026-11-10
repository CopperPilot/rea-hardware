"""Rockchip RK3588 (FCBGA-1088): the verified ball map, footprint and multi-unit symbol."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from rea_hardware import rockchip

PDF = Path(os.environ.get("REA_RK3588_PDF", "/media/NG/rea-hardware/refs-src/rk3588/rk3588-datasheet-v1.5.pdf"))


# ---------------------------------------------------------------- the ball table

def test_table_has_1088_unique_balls_on_the_grid():
    t = rockchip.pins()
    assert len(t) == 1088
    idx = [rockchip.ball_index(b) for b in t]
    assert len(set(idx)) == 1088
    assert all(0 <= r < 34 and 0 <= c < 34 for r, c in idx)
    names = [nm for nm, _ in t.values()]
    assert len(set(names)) == 1088  # Rockchip numbers every ground and supply ball (VSS_1 ...)


def test_ground_power_and_gpio_counts():
    t = rockchip.pins()
    types = [typ for _, typ in t.values()]
    assert types.count("GND") == 421 and types.count("PWR") == 165 and types.count("NC") == 1
    assert sum(1 for nm, _ in t.values() if re.match(r"VSS_\d+$", nm)) == 317
    assert sum(1 for nm, _ in t.values() if re.match(r"AVSS_\d+$", nm)) == 101
    assert {typ for typ in types} <= set(rockchip.ETYPE)


def test_types_follow_the_names():
    t = rockchip.pins()
    assert all(rockchip.classify(nm) == typ for nm, typ in t.values())
    assert t["A1"] == ("VSS_1", "GND") and t["R34"] == ("XIN_24M", "I") and t["T34"] == ("XOUT_24M", "O")
    assert t["N2"][1] == "O" and t["U1"][1] == "IO"  # DDR clock out, DDR data both ways
    assert t["AD4"] == ("NC", "NC") and t["Y7"] == ("VCCIO2", "PWR")


@pytest.mark.parametrize("ball,name", sorted(rockchip.SPOT.items()))
def test_spot_balls_match_the_datasheet(ball, name):
    """Read by eye from Table 2-1; M31, AM16, AA7, Y7 also named by the Hardware Design Guide, M29 and R34 by
    Rockchip's AIoT reference schematic."""
    assert rockchip.pins()[ball][0] == name
    assert rockchip.pins_named(name) == [ball]


def test_depopulated_grid_points_match_the_bottom_view():
    t = rockchip.pins()
    assert "A29" not in t and "A31" not in t and "A30" in t  # row A: two gaps near the right (Fig. 2-3)
    assert all(f"U{c}" not in t for c in (6, 7, 8, 9, 10, 25, 26, 27, 28, 29))
    assert "AP3" not in t and "AP5" not in t and "AP4" in t


def test_verify_passes_offline():
    assert rockchip.verify() == []


@pytest.mark.skipif(not PDF.exists(), reason="Rockchip RK3588 datasheet PDF not on this machine")
def test_verify_rereads_the_datasheet():
    assert rockchip.verify(PDF) == []


BBOX_PAGE = """<page><word xMin="59.5" yMin="40" xMax="70" yMax="48">Pin</word>
<word xMin="73" yMin="40" xMax="90" yMax="48">Name</word><word xMin="300" yMin="40" xMax="310" yMax="48">Pin</word>
<word xMin="330" yMin="40" xMax="340" yMax="48">Pin</word><word xMin="343" yMin="40" xMax="360" yMax="48">Name</word>
<word xMin="512" yMin="40" xMax="520" yMax="48">Pin</word>
<word xMin="59.5" yMin="50" xMax="90" yMax="58">VSS_1</word><word xMin="300" yMin="50" xMax="310" yMax="58">A1</word>
<word xMin="59.5" yMin="60" xMax="250" yMax="68">GMAC0_TXD1/UART1_TX_M0/G</word>
<word xMin="300" yMin="60" xMax="310" yMax="68">A2</word>
<word xMin="330" yMin="50" xMax="380" yMax="58">NPOR_u</word><word xMin="512" yMin="50" xMax="520" yMax="58">M31</word>
<word xMin="100" yMin="800" xMax="200" yMax="808">©2022RockchipElectronicsCo.,Ltd.</word></page>"""
BBOX_NEXT = """<page><word xMin="59.5" yMin="40" xMax="70" yMax="48">Pin</word>
<word xMin="73" yMin="40" xMax="90" yMax="48">Name</word><word xMin="300" yMin="40" xMax="310" yMax="48">Pin</word>
<word xMin="330" yMin="40" xMax="340" yMax="48">Pin</word><word xMin="343" yMin="40" xMax="360" yMax="48">Name</word>
<word xMin="512" yMin="40" xMax="520" yMax="48">Pin</word>
<word xMin="59.5" yMin="50" xMax="90" yMax="58">PIO2_B7_d</word>
<word xMin="59.5" yMin="60" xMax="90" yMax="68">XIN_24M</word><word xMin="300" yMin="60" xMax="310" yMax="68">R34</word>
<word xMin="59.5" yMin="70" xMax="90" yMax="78">Chapter</word></page>"""


def test_parser_joins_wrapped_cells_across_pages_and_drops_the_footer():
    got = rockchip.parse_ball_table([BBOX_PAGE, BBOX_NEXT])
    assert got == {"A1": "VSS_1", "A2": "GMAC0_TXD1/UART1_TX_M0/GPIO2_B7_d", "M31": "NPOR_u", "R34": "XIN_24M"}


# ---------------------------------------------------------------- the footprint

def test_footprint_pads_are_the_grid():
    pads = rockchip.footprint_pads()
    by = {p.number: p for p in pads}
    assert len(pads) == 1088 and set(by) == set(rockchip.pins())
    # A1 top-left in the top view; columns run +x, rows run +y (KiCad y down); 33 pitches = 21.45 mm
    assert (by["A1"].x, by["A1"].y) == pytest.approx((-10.725, -10.725))
    assert (by["A2"].x, by["A2"].y) == pytest.approx((-10.075, -10.725))
    assert (by["B1"].x, by["B1"].y) == pytest.approx((-10.725, -10.075))
    assert (by["AP34"].x, by["AP34"].y) == pytest.approx((10.725, 10.725))
    assert (by["R34"].x, by["R34"].y) == pytest.approx((10.725, 14 * 0.65 - 10.725))
    assert len({(p.x, p.y) for p in pads}) == 1088
    assert max(max(abs(p.x), abs(p.y)) for p in pads) == pytest.approx(10.725)
    for p in pads:
        assert ((p.x + 10.725) / 0.65) == pytest.approx(round((p.x + 10.725) / 0.65), abs=1e-6)
        assert ((p.y + 10.725) / 0.65) == pytest.approx(round((p.y + 10.725) / 0.65), abs=1e-6)


def test_footprint_text_has_every_pad_a_courtyard_and_the_model():
    text = rockchip.footprint_text()
    pads = re.findall(r'\(pad "([^"]+)" smd circle \(at ([-\d.]+) ([-\d.]+)\) \(size 0\.3 0\.3\)', text)
    assert len(pads) == 1088 and len({p[0] for p in pads}) == 1088
    assert text.count("(solder_mask_margin 0.05)") == 1088
    assert '(layer "F.CrtYd")' in text and f"rea_refs.3dshapes/{rockchip.MODEL}" in text
    assert f'(footprint "{rockchip.FOOTPRINT}"' in text and text.count("(") == text.count(")")
    crt = [float(v) for v in re.findall(r'\(start ([-\d.]+) [-\d.]+\).*?\(layer "F.CrtYd"\)', text)]
    assert max(abs(v) for v in crt) == pytest.approx(12.5)


# ---------------------------------------------------------------- the symbol

def _sexpr(text: str):
    """A minimal S-expression reader (strings, atoms, lists): the symbol must parse, not just balance."""
    tokens = re.findall(r'"(?:[^"\\]|\\.)*"|\(|\)|[^\s()"]+', text)
    stack: list[list] = [[]]
    for t in tokens:
        if t == "(":
            stack.append([])
        elif t == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(t[1:-1] if t.startswith('"') else t)
    assert len(stack) == 1 and len(stack[0]) == 1
    return stack[0][0]


def _walk(node, head):
    if isinstance(node, list):
        if node and node[0] == head:
            yield node
        for child in node:
            yield from _walk(child, head)


def test_symbol_parses_and_has_every_ball_once():
    tree = _sexpr(rockchip.symbol_text())
    assert tree[0] == "symbol" and tree[1] == rockchip.SYMBOL
    units = [n for n in tree if isinstance(n, list) and n[0] == "symbol"]
    assert [u[1] for u in units] == [f"{rockchip.SYMBOL}_{i}_1" for i in range(1, len(rockchip.UNITS) + 1)]
    assert [next(_walk(u, "unit_name"))[1] for u in units] == list(rockchip.UNITS)
    numbers = [next(_walk(p, "number"))[1] for p in _walk(tree, "pin")]
    assert len(numbers) == 1088 and set(numbers) == set(rockchip.pins())
    props = {p[1]: p[2] for p in _walk(tree, "property")}
    assert props["Footprint"] == f"rea_refs:{rockchip.FOOTPRINT}" and props["Value"] == "RK3588"


def test_symbol_pin_names_and_types_follow_the_table():
    from rea_hardware.refs import symbol_pins

    t = rockchip.pins()
    got = symbol_pins(rockchip.symbol_text())
    assert len(got) == 1088
    for num, nm, typ in got:
        assert nm == rockchip.symbol_name(*t[num]) and typ == rockchip.ETYPE[t[num][1]]
    types = {n: typ for n, _, typ in got}
    assert types["A1"] == "power_in" and types["AD4"] == "no_connect" and types["M31"] == "input"


def test_ground_and_supply_balls_are_stacked_one_visible():
    block = rockchip.symbol_text()
    pins = re.findall(r'\(pin (\w+) line \(at ([-\d.]+) ([-\d.]+) \d+\) \(length [\d.]+\)( \(hide yes\))? '
                      r'\(name "([^"]*)"', block)
    vss = [p for p in pins if p[4] == "VSS"]
    assert len(vss) == 317 and len({(x, y) for _, x, y, _, _ in vss}) == 1 and sum(1 for p in vss if not p[3]) == 1
    gpu = [p for p in pins if p[4] == "VDD_GPU"]
    assert len(gpu) == 12 and len({(x, y) for _, x, y, _, _ in gpu}) == 1
    # every visible pin sits on its own spot within its unit
    units = re.split(r'\(symbol "Rockchip-RK3588_\d+_1"', block)[1:]
    for u in units:
        shown = [(x, y) for _, x, y, h, _ in re.findall(
            r'\(pin (\w+) line \(at ([-\d.]+) ([-\d.]+) \d+\) \(length [\d.]+\)( \(hide yes\))? \(name "([^"]*)"', u)
            if not h]
        assert len(shown) == len(set(shown))


def test_units_group_sensibly():
    units = rockchip.symbol_units()
    def balls(unit):
        return {b for _, bs, _ in units[unit] for b in bs}
    t = rockchip.pins()
    assert all(t[b][0].startswith("DDR_CH0") for b in balls("DDR0"))
    assert all(re.search(r"GPIO3_[A-D]\d", t[b][0]) for b in balls("GPIO3"))
    assert {"R34", "T34", "M31", "AM16", "M30"} <= balls("SYS/GPIO0")
    assert {"AJ2", "AF6"} <= balls("HDMI/eDP") and {"AK6", "AL12", "AP14"} <= balls("USB/DP")
    assert len(balls("GND")) == 421
    assert all(len(v) <= 82 for v in units.values())  # no unit is a wall of 1088 pins


# ---------------------------------------------------------------- refs

def test_detect_matches_rk3588_not_rk3588s():
    from rea_hardware.refs import DETECT

    pat = DETECT["rk3588"]
    for text in ("RK3588", "Rockchip RK3588 SoC", "rk3588", "RK3588-based SBC", "RK3588_EVB"):
        assert pat.search(text), text
    for text in ("RK3588S", "rk3588s2", "RK35880", "XRK3588", "RK3568", "RK3399"):
        assert not pat.search(text), text


def test_install_writes_symbol_footprint_model_pinout_and_lock(tmp_path):
    from rea_hardware import refs

    out = refs.install("rk3588", tmp_path)
    assert out["symbol"] == "rea_refs:Rockchip-RK3588" and out["pins"] == 1088
    assert out["footprint"] == f"rea_refs:{rockchip.FOOTPRINT}"
    fp = tmp_path / "rea_refs.pretty" / f"{rockchip.FOOTPRINT}.kicad_mod"
    assert fp.read_text().count('(pad "') == 1088
    lib = (tmp_path / "rea_refs.kicad_sym").read_text()
    assert lib.count('(symbol "Rockchip-RK3588"') == 1
    pinout = (tmp_path / "pinout-rk3588.md").read_text()
    assert "| R34 | XIN_24M | I | SYS/GPIO0 |" in pinout and "RK3588S" in pinout
    assert refs.library_problems(tmp_path) == []
    refs.install("rk3588", tmp_path)  # twice: one symbol, one table entry
    assert (tmp_path / "rea_refs.kicad_sym").read_text().count('(symbol "Rockchip-RK3588"') == 1
    assert (tmp_path / "fp-lib-table").read_text().count('(name "rea_refs")') == 1
    refs.install("sc200e", tmp_path)  # sits beside another generated part
    assert refs.library_problems(tmp_path) == []
    try:
        import OCP  # noqa: F401
    except ImportError:
        return
    assert (tmp_path / "rea_refs.3dshapes" / rockchip.MODEL).stat().st_size > 1000


def test_spec_naming_the_soc_installs_it(tmp_path, monkeypatch):
    from rea_hardware import refs

    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text("product: {summary: sbc}\nmcu: Rockchip RK3588 SoC\n")
    monkeypatch.setattr(refs, "install", lambda name, proj: {"symbol": name})
    assert [(r["board"], r["ref"]) for r in refs.auto_install(tmp_path)] == [("main", "rk3588")]


def test_cli_verify(capsys):
    from rea_hardware.cli import main

    assert main(["ref", "rk3588", "--verify"]) == 0
    assert '"verified": true' in capsys.readouterr().out
    assert main(["ref", "cm5", "--verify"]) == 2
    assert "rk3588" in capsys.readouterr().out


@pytest.mark.kicad
def test_kicad_reads_the_symbol_and_footprint(tmp_path):
    import shutil
    import subprocess

    if not shutil.which("kicad-cli"):
        pytest.skip("kicad-cli not on PATH")
    from rea_hardware import refs

    refs.install("rk3588", tmp_path)
    r = subprocess.run(["kicad-cli", "sym", "upgrade", "--output", str(tmp_path / "up.kicad_sym"),
                        str(tmp_path / "rea_refs.kicad_sym")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "up.kicad_sym").read_text().count("(unit_name") == len(rockchip.UNITS)
    r = subprocess.run(["kicad-cli", "fp", "upgrade", "--output", str(tmp_path / "up.pretty"),
                        str(tmp_path / "rea_refs.pretty")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    up = next((tmp_path / "up.pretty").glob("*.kicad_mod")).read_text()
    assert up.count('(pad "') == 1088
