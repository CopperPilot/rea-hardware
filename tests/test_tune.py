"""rea-hw tune: serpentines that add exactly the missing length, stay clear of other copper and BGA fields, and edit
the board file in place."""

import math

from rea_hardware import tune
from rea_hardware.spec import HighSpeedGroup


def _seg(a, b, net, layer="In1.Cu", w=0.1, u=None):
    return (f'\t(segment\n\t\t(start {a[0]} {a[1]})\n\t\t(end {b[0]} {b[1]})\n\t\t(width {w})\n\t\t(layer "{layer}")'
            f'\n\t\t(net "{net}")\n\t\t(uuid "{u or net + str(a)}")\n\t)\n')


def _board(tmp_path, extra=""):
    from rea_hardware.scaffold import _stackup

    edge = "".join(f'\t(gr_line (start {a} {b}) (end {c} {d}) (layer "Edge.Cuts"))\n'
                   for a, b, c, d in [(0, 0, 60, 0), (60, 0, 60, 40), (60, 40, 0, 40), (0, 40, 0, 0)])
    text = (f"(kicad_pcb\n\t(version 20260206)\n\t(setup {_stackup(8, 1.6)})\n{edge}"
            + _seg((5, 10), (45, 10), "/usb/USB_DP", u="dp")
            + _seg((5, 10.3), (35, 10.3), "/usb/USB_DM", u="dm")
            + extra + ")\n")
    p = tmp_path / "b.kicad_pcb"
    p.write_text(text)
    return p


def test_serpentine_adds_exactly_twice_the_amplitude_per_bump():
    pts = tune.serpentine((0, 0), (10, 0), 3, 0.5, 0.4, 1)
    length = sum(math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False))
    assert pts[0] == (0, 0) and pts[-1] == (10, 0) and abs(length - (10 + 3 * 2 * 0.5)) < 1e-3


def test_plan_lengthens_the_short_leg_of_a_pair(tmp_path):
    pcb = _board(tmp_path)
    g = HighSpeedGroup(name="USB", nets=["*USB_D*"], kind="diff_pairs", diff_impedance_ohm=90, tolerance_mm=0.2)
    needs, summary = tune.plan(pcb, [g])
    (n,) = needs
    assert n.net == "/usb/USB_DM" and abs(n.add_mm - 10.0) < 1e-6 and summary["pairs"]


def test_place_avoids_other_copper_and_bga_fields(tmp_path):
    # a lone net with a neighbour 0.35 mm above: the bumps must go below
    pcb = _board(tmp_path, _seg((5, 20), (35, 20), "/x/A", u="a") + _seg((5, 20.35), (35, 20.35), "/x/OTHER", u="o"))
    bd = tune.load_board(pcb, 0.1)
    got, added = tune.place(bd, tune.Need("/x/A", 3.0, "test"), [])
    assert got and abs(added - 3.0) < 1e-6
    assert max(y for _, y in got[0].points) <= 20 + 1e-6 < 20.35  # all bumps on the free side
    # a BGA field over the whole run: nothing fits
    from shapely.geometry import box

    bd.keepouts = [box(0, 0, 60, 20)]
    got, added = tune.place(bd, tune.Need("/x/A", 3.0, "test"), [])
    assert not got and added == 0


def test_tune_board_edits_in_place_and_fixes_the_skew(tmp_path):
    pcb = _board(tmp_path)
    pro = tmp_path / "b.kicad_pro"
    pro.write_text('{"net_settings": {"classes": [{"name": "Default", "clearance": 0.1}]}}')
    g = HighSpeedGroup(name="USB", nets=["*USB_D*"], kind="diff_pairs", diff_impedance_ohm=90, tolerance_mm=0.2)
    dry = tune.tune_board(pcb, pro, [g], dry_run=True)
    assert dry["counts"] == {"tuned": 1} and 'uuid "dm"' in pcb.read_text()
    rep = tune.tune_board(pcb, pro, [g], verify=False, report_dir=tmp_path / "rep")
    text = pcb.read_text()
    assert rep["counts"] == {"tuned": 1} and 'uuid "dm"' not in text and (tmp_path / "rep" / "b.pre-tune.kicad_pcb").exists()
    from rea_hardware import hispeed

    segs, _ = hispeed.load(pcb)
    L = hispeed.lengths(segs)
    assert abs(L["/usb/USB_DP"] - L["/usb/USB_DM"]) < 0.06
    assert rep["after"]["pairs"] == {}  # the pair is within tolerance now
    assert "tuned 1" in tune.summary_text(rep)


def test_drc_regression_rolls_the_net_back(tmp_path, monkeypatch):
    pcb = _board(tmp_path)
    pro = tmp_path / "b.kicad_pro"
    pro.write_text("{}")
    g = HighSpeedGroup(name="USB", nets=["*USB_D*"], kind="diff_pairs", diff_impedance_ohm=90, tolerance_mm=0.2)
    from collections import Counter

    calls = iter([(0, Counter()), (1, Counter({("clearance", "/usb/USB_DM"): 1})), (0, Counter())])
    monkeypatch.setattr(tune, "_drc_nets", lambda *a, **k: next(calls))
    before = pcb.read_text()
    rep = tune.tune_board(pcb, pro, [g])
    assert rep["counts"] == {"rolled_back": 1} and pcb.read_text() == before


def test_length_tune_skill_is_installed_with_this_builds_command(tmp_path):
    import pytest

    from rea_hardware.pipeline import install_skills

    assert install_skills(tmp_path, "/venv/bin/python -m rea_hardware") == ["length-tune"]
    d = tmp_path / ".copperpilot" / "skills" / "length-tune"
    assert "/venv/bin/python -m rea_hardware tune" in (d / "tune.sh").read_text() and (d / "tune.sh").stat().st_mode & 0o111
    cli = pytest.importorskip("copper_pilot_cli.copper_features")  # the CLI's own skill reader, when installed
    skills, problems = cli.scan_local_skills(tmp_path)
    assert [s.id for s in skills] == ["length-tune"] and not problems
