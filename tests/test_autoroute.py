"""v141: the autorouter step: net classes sized from the stackup and BGA pitch, the trigger, and keep/discard."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as N

from rea_hardware import netclasses, route
from rea_hardware.spec import HighSpeedGroup


def _stack():
    from rea_hardware.scaffold import _stackup

    return _stackup(8, 1.6)


def _bga(ref, x0, pitch, ball, n, nets):
    pads = []
    k = 0
    for i in range(n):
        for j in range(n):
            net = nets[k % len(nets)]
            k += 1
            pads.append(f'(pad "{i}_{j}" smd circle (at {i * pitch:.3f} {j * pitch:.3f}) (size {ball} {ball}) '
                        f'(layers "F.Cu") (net "{net}"))')
    return (f'(footprint "BGA" (layer "F.Cu") (at {x0} 0) (property "Reference" "{ref}") ' + " ".join(pads) + ")")


def _board(tmp_path, pitch=0.65, ball=0.3):
    dq = [f"/ddr/DDR_DQ{i}" for i in range(8)] + ["/ddr/DDR_CK_P", "/ddr/DDR_CK_N", "GND"]
    qfn = " ".join(f'(pad "{i}" smd rect (at {i * 0.35:.2f} 0) (size 0.15 0.7) (layers "F.Cu") (net "GND"))'
                   for i in range(40))
    text = (f"(kicad_pcb (version 20260206) (setup {_stack()}) " + _bga("U1", 0, pitch, ball, 10, dq) + " "
            + _bga("U2", 20, pitch, ball, 10, dq) + f' (footprint "QFN" (at 40 0) (property "Reference" "U3") {qfn}))')
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(text)
    return pcb


GROUPS = [HighSpeedGroup(name="BYTE0", nets=["*DDR_DQ[0-7]"], impedance_ohm=50.0),
          HighSpeedGroup(name="CK", nets=["*DDR_CK_*"], kind="diff_pairs", diff_impedance_ohm=90.0)]


def test_net_classes_fit_the_bga_and_hit_impedance(tmp_path):
    pcb = _board(tmp_path)
    p = netclasses.plan(pcb, GROUPS, netclasses.Rules())
    # the QFN's 0.35 mm edge pads are not an area array
    assert p.pitch == 0.65 and p.ball == 0.3
    assert p.escape_track == 0.17 and p.via is not None and p.via <= 0.44 and p.drill >= 0.15
    byte, ck = p.classes
    assert len(byte.nets) == 8 and all(n.startswith("/ddr/") for n in byte.nets)
    assert 0.09 <= byte.track <= p.escape_track
    assert ck.dp_gap and ck.track <= p.escape_track and abs(ck.achieved_ohm - 90) < 0.15 * 90


def test_impedance_that_cannot_escape_is_reported_not_hidden(tmp_path):
    pcb = _board(tmp_path)
    p = netclasses.plan(pcb, [HighSpeedGroup(name="LOWZ", nets=["*DDR_DQ[0-7]"], impedance_ohm=30.0)],
                        netclasses.Rules())
    (c,) = p.classes
    assert c.track == p.escape_track and c.note and "escapes" in c.note and c.achieved_ohm > 30


def test_apply_writes_classes_and_exact_patterns_and_shrinks_vias(tmp_path):
    pcb = _board(tmp_path)
    pro = tmp_path / "b.kicad_pro"
    pro.write_text(json.dumps({"net_settings": {
        "classes": [{"name": "Default", "track_width": 0.15, "clearance": 0.15, "via_diameter": 0.6, "via_drill": 0.3},
                    {"name": "HS_OLD", "track_width": 0.3}],
        "netclass_patterns": [{"netclass": "Power", "pattern": "+*"}, {"netclass": "HS_OLD", "pattern": "X"}]}}))
    p = netclasses.plan(pcb, GROUPS, netclasses.Rules())
    out = netclasses.apply(pro, p)
    d = json.loads(pro.read_text())["net_settings"]
    names = [c["name"] for c in d["classes"]]
    assert names == ["Default", "HS_BYTE0", "HS_CK"] and out["nets"] == 10
    default = d["classes"][0]
    assert default["via_diameter"] == p.via and default["track_width"] <= p.escape_track
    assert default["track_width"] + 2 * default["clearance"] <= p.pitch - p.ball + 1e-9
    pats = {(x["netclass"], x["pattern"]) for x in d["netclass_patterns"]}
    assert ("Power", "+*") in pats and ("HS_OLD", "X") not in pats and ("HS_BYTE0", "/ddr/DDR_DQ3") in pats


def test_board_nets_reads_kicad10_boards_without_a_net_table():
    from rea_hardware import hispeed
    from rea_hardware import sexpr as sx

    root = sx.parse('(kicad_pcb (footprint "X" (pad "1" smd (net "/ddr/DQ0"))) (segment (net "GND")) (zone (net 3)))')
    assert hispeed.board_nets(root) == {"/ddr/DQ0", "GND"}


def _fake_route(tmp_path, monkeypatch, before, after):
    calls = []
    counts = iter([before, after])
    monkeypatch.setattr(route, "drc_counts", lambda *a, **k: next(counts))

    def fake(pcb, **kw):
        calls.append(kw)
        Path(pcb).write_text(Path(pcb).read_text() + " ")  # the routed copy differs
        return {"unrouted": 3, "violations": 0, "seconds": 1.0, "unrouted_nets": ["/x/A"]}

    monkeypatch.setattr(route, "route", fake)
    pcb = _board(tmp_path)
    pro = tmp_path / "b.kicad_pro"
    pro.write_text(json.dumps({"net_settings": {"classes": [{"name": "Default", "via_diameter": 0.6}]}}))
    return pcb, pro, calls


def test_autoroute_keeps_a_better_board(tmp_path, monkeypatch):
    pcb, pro, calls = _fake_route(tmp_path, monkeypatch, {"unconnected": 499, "errors": 0},
                                  {"unconnected": 40, "errors": 4})
    size = pcb.stat().st_size
    out = route.autoroute_board(pro, pcb, GROUPS)
    # v183: the completion router runs after FreeRouting and may add copper (here it joins the fake board's GND pads),
    # so the kept board is the routed copy plus whatever completion added
    assert out["kept"] and pcb.stat().st_size >= size + 1 and calls[0]["refill"] and calls[0]["memory"] == "16G"
    assert "completion" in out["timing"]
    assert "HS_BYTE0" in pro.read_text()
    # v170: FreeRouting is told to leave the high-speed classes alone
    assert set(calls[0]["ignore_classes"]) == {"HS_BYTE0", "HS_CK"}


def test_autoroute_never_keeps_a_board_with_many_new_drc_errors(tmp_path, monkeypatch):
    # tau-zero 19 Nov: 463 -> 194 unconnected but 0 -> 205 DRC errors was kept (v141 scored the sum)
    pcb, pro, calls = _fake_route(tmp_path, monkeypatch, {"unconnected": 463, "errors": 0},
                                  {"unconnected": 194, "errors": 205})
    text = pcb.read_text()
    out = route.autoroute_board(pro, pcb, GROUPS)
    assert not out["kept"] and pcb.read_text() == text
    assert len(calls) == 1  # and no second try from bare pads on a board with high-speed classes


def test_autoroute_discards_a_worse_board(tmp_path, monkeypatch):
    pcb, pro, _ = _fake_route(tmp_path, monkeypatch, {"unconnected": 30, "errors": 0},
                              {"unconnected": 10, "errors": 45})
    text, ptext = pcb.read_text(), pro.read_text()
    out = route.autoroute_board(pro, pcb, GROUPS)
    assert not out["kept"] and pcb.read_text() == text and pro.read_text() == ptext


def test_autoroute_timeout_leaves_the_board(tmp_path, monkeypatch):
    import subprocess

    pcb, pro, _ = _fake_route(tmp_path, monkeypatch, {"unconnected": 30, "errors": 0}, {})

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("java", 5)

    monkeypatch.setattr(route, "route", slow)
    text = pcb.read_text()
    out = route.autoroute_board(pro, pcb, GROUPS)
    assert not out["kept"] and "TimeoutExpired" in out["error"] and pcb.read_text() == text


def test_pipeline_triggers_autoroute_only_on_many_open_connections(tmp_path, monkeypatch):
    from rea_hardware import kicad, pipeline

    ran = []
    monkeypatch.setattr(route, "autoroute_board", lambda pro, pcb, groups: ran.append(pcb) or {
        "kept": True, "before": {"unconnected": 499, "errors": 0}, "after": {"unconnected": 30, "errors": 2},
        "notes": ["BYTE0: 40 ohm needs 0.23 mm"], "classes": {"classes": ["HS_BYTE0"]}})
    proj = N(pro=tmp_path / "b.kicad_pro", pcb=_board(tmp_path))
    monkeypatch.setattr(kicad, "find_projects", lambda *a: {"main": proj})
    monkeypatch.setattr(pipeline, "load_spec", lambda ws: N(product=N(slug="b"), sub_boards=[],
                                                            electrical=N(high_speed=[])))
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a: None)
    events = []
    self = N(ws=tmp_path, cfg=N(autoroute_runs=2), rec=N(event=lambda *a, **k: events.append((a[1], k))))
    def go(n):
        rep = {"results": [{"id": "kicad.drc", "findings": [{"message": f"{n} unconnected items (GND x3)"}]}]}
        return asyncio.run(pipeline.Pipeline._autoroute(self, "electrical", None, rep))

    assert go(5) == "" and not ran  # a few leftovers: the agent finishes by hand
    note = go(499)
    assert "499 -> 30" in note and "Building on these tracks" in note and "40 ohm" in note and len(ran) == 1
    assert go(499) == "" and len(ran) == 1  # the same count again: no second pass on an unchanged board
    go(200)
    assert go(150) == "" and len(ran) == 2  # at most autoroute_runs per board


def test_router_job_timeout_is_always_passed():
    # a stale ~/.config/freerouting/freerouting.json held 00:06:00 and capped every route at 6 minutes
    assert route._hms(2280) == "00:38:00" and route._hms(3661) == "01:01:01"


def test_mostly_routed_board_is_never_ripped_up(tmp_path, monkeypatch):
    pcb, pro, calls = _fake_route(tmp_path, monkeypatch, {"unconnected": 30, "errors": 0},
                                  {"unconnected": 30, "errors": 5})
    monkeypatch.setattr(route, "route", lambda p, **kw: calls.append(kw) or {"blocked": 2040})
    out = route.autoroute_board(pro, pcb, GROUPS)
    assert [c["clear"] for c in calls] == [False] and not out["kept"]


def test_autoroute_retries_from_bare_pads_when_old_copper_blocks(tmp_path, monkeypatch):
    calls = []
    counts = iter([{"unconnected": 499, "errors": 0}, {"unconnected": 499, "errors": 71},
                   {"unconnected": 120, "errors": 3}])
    monkeypatch.setattr(route, "drc_counts", lambda *a, **k: next(counts))

    def fake(pcb, **kw):
        calls.append(kw["clear"])
        Path(pcb).write_text(Path(pcb).read_text() + ("C" if kw["clear"] else "K"))
        return {"unrouted": 3, "violations": 0, "seconds": 1.0, "blocked": 0 if kw["clear"] else 2040}

    monkeypatch.setattr(route, "route", fake)
    pcb = _board(tmp_path)
    pro = tmp_path / "b.kicad_pro"
    pro.write_text(json.dumps({"net_settings": {"classes": [{"name": "Default"}]}}))
    out = route.autoroute_board(pro, pcb, [])  # a board without high-speed groups (v170: see below)
    assert calls == [False, True] and out["kept"] and out["cleared"]
    assert pcb.read_text().endswith(")C")  # the bare-pad copy, not the first attempt stacked on it


def test_autoroute_never_rips_up_a_board_with_high_speed_classes(tmp_path, monkeypatch):
    calls = []
    counts = iter([{"unconnected": 499, "errors": 0}, {"unconnected": 499, "errors": 71}])
    monkeypatch.setattr(route, "drc_counts", lambda *a, **k: next(counts))

    def fake(pcb, **kw):
        calls.append(kw["clear"])
        return {"unrouted": 3, "violations": 0, "seconds": 1.0, "blocked": 2040}

    monkeypatch.setattr(route, "route", fake)
    pcb = _board(tmp_path)
    pro = tmp_path / "b.kicad_pro"
    pro.write_text(json.dumps({"net_settings": {"classes": [{"name": "Default"}]}}))
    out = route.autoroute_board(pro, pcb, GROUPS)
    assert calls == [False] and not out["kept"]  # the planned high-speed copper is never ripped up
