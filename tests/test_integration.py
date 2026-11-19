"""Integration tests: KiCad scaffold, known-answer gates on the reference build, ACP round trip, MCP tools."""

from __future__ import annotations

import asyncio
import shutil
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from rea_hardware.gates import run_gates

HAS_KICAD = shutil.which("kicad-cli") is not None
kicad = pytest.mark.skipif(not HAS_KICAD, reason="kicad-cli not installed")


@kicad
def test_scaffolded_kicad_project_is_drc_clean(tmp_path):
    from importlib import resources

    from rea_hardware.scaffold import create_kicad_project
    from rea_hardware.spec import Spec

    data = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(data))
    create_kicad_project(tmp_path, Spec.model_validate(data))
    report = run_gates(tmp_path, only=["kicad.rules", "kicad.drc"], offline=True)
    res = {r["id"]: r for r in report["results"]}
    assert res["kicad.rules"]["status"] in ("PASS", "WARN"), res["kicad.rules"]["findings"]
    drc = res["kicad.drc"]["metrics"]
    assert drc["errors"] == 0 and drc["unconnected"] == 0 and drc["parity"] == 0, res["kicad.drc"]["findings"]
    contract = run_gates(tmp_path, only=["board.contract"], offline=True)["results"][0]
    # Placement parts are not on the board yet, but the outline and holes must already match.
    assert not [f for f in contract["findings"] if "outline" in f["message"] or "hole" in f["message"]]


@kicad
@pytest.mark.network
def test_known_answer_reference_build(tmp_path):
    """The hand-steered retro-handheld build shipped defects the case study documents. The gates must find them."""
    sys.path.insert(0, str(Path(__file__).parent))
    from reference_workspace import build

    try:
        ws = build(tmp_path / "ref")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"reference repo unavailable: {exc}")
    res = {r["id"]: r for r in run_gates(ws)["results"]}
    drc = res["kicad.drc"]
    assert drc["status"] == "FAIL"
    assert drc["metrics"]["parity_types"].get("net_conflict", 0) >= 40
    rules = " ".join(f["message"] for f in res["kicad.rules"]["findings"])
    assert "min_via_annular_width = 0.1" in rules and "missing_courtyard" in rules
    assert res["sourcing.bom"]["status"] in ("FAIL", "ERROR")
    assert res["integration.assembly"]["status"] == "FAIL"


class _FakeAgent:
    """Minimal ACP agent: writes a file through the client's fs, asks permission, replies 'done'."""


FAKE_AGENT = textwrap.dedent('''
    import asyncio
    from acp import PROTOCOL_VERSION, run_agent
    from acp.helpers import text_block, update_agent_message, start_tool_call
    from acp.schema import InitializeResponse, NewSessionResponse, PromptResponse, PermissionOption

    class Fake:
        def on_connect(self, conn):
            self.conn = conn
        async def initialize(self, protocol_version, client_capabilities=None, client_info=None, **kw):
            return InitializeResponse(protocol_version=PROTOCOL_VERSION)
        async def new_session(self, cwd, mcp_servers=None, **kw):
            self.cwd = cwd
            return NewSessionResponse(session_id="s1")
        async def prompt(self, session_id, prompt, **kw):
            text = prompt[0].text
            perm = await self.conn.request_permission(session_id=session_id,
                tool_call=start_tool_call("t1", "write file").model_copy(update={"session_update": None}) if False else
                    __import__("acp.schema", fromlist=["ToolCallUpdate"]).ToolCallUpdate(tool_call_id="t1", title="write"),
                options=[PermissionOption(option_id="no", name="Reject", kind="reject_once"),
                         PermissionOption(option_id="yes", name="Allow", kind="allow_always")])
            await self.conn.write_text_file(session_id=session_id, path=self.cwd + "/out.txt", content="hello " + text)
            await self.conn.session_update(session_id=session_id, update=update_agent_message(text_block("done:" + perm.outcome.option_id)))
            return PromptResponse(stop_reason="end_turn")

    asyncio.run(run_agent(Fake()))
''')


def test_acp_round_trip_with_fake_agent(tmp_path):
    from rea_hardware.acp import AgentSession
    from rea_hardware.acp.agents import AgentSpec

    script = tmp_path / "fake_agent.py"
    script.write_text(FAKE_AGENT)
    spec = AgentSpec(name="fake", command=[sys.executable, str(script)], description="test")

    async def go():
        async with AgentSession(spec, tmp_path, tmp_path / "log.jsonl") as s:
            return await s.prompt("world", timeout_s=60)

    r = asyncio.run(go())
    assert r.stop_reason in ("end_turn", "StopReason.end_turn"), r.error
    assert r.text == "done:yes"  # allow_always chosen over reject
    assert (tmp_path / "out.txt").read_text() == "hello world"


def test_mcp_server_lists_tools():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "rea_hardware", "mcp"])
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            return {t.name for t in (await s.list_tools()).tools}

    names = asyncio.run(go())
    assert {"hw_build_start", "hw_build_status", "hw_gates", "hw_parts_search", "hw_delegate"} <= names


@kicad
def test_multi_board_product(tmp_path):
    """A product with a second PCB: both projects scaffolded, gated per board, placed in the scene, fabbed."""
    from importlib import resources

    from rea_hardware import fab, mech
    from rea_hardware.scaffold import create_kicad_project
    from rea_hardware.spec import Spec

    data = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    data["sub_boards"] = [{"id": "keypad", "width_mm": 30, "height_mm": 20, "layers": 2,
                           "mounting_holes": [{"x_mm": 3, "y_mm": 3, "drill_mm": 2.2}],
                           "world_position_mm": [100, 0, 0], "world_rotation_deg": [0, 0, 90]}]
    data["assembly"].append({"part": "pcba:keypad", "direction": [0, 0, -1], "travel_mm": 10})
    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(data))
    spec = Spec.model_validate(data)
    create_kicad_project(tmp_path, spec)
    assert (tmp_path / "hardware" / "keypad" / "desk-timer-keypad.kicad_pcb").exists()
    rep = run_gates(tmp_path, only=["kicad.drc", "board.contract"], offline=True)
    drc = next(r for r in rep["results"] if r["id"] == "kicad.drc")
    assert set(drc["metrics"]) >= {"main", "keypad"}, drc["metrics"]
    assert drc["metrics"]["keypad"]["errors"] == 0 and drc["metrics"]["keypad"]["parity"] == 0
    only_keypad = run_gates(tmp_path, only=["kicad.drc"], offline=True, board="keypad")["results"][0]
    assert set(only_keypad["metrics"]) == {"keypad"}
    parts, _ = mech.load_scene(tmp_path, spec, tmp_path / "build" / "rea", require_pcba=True)
    lo, hi = parts["pcba:keypad"].mesh.bounds
    # STL frame X 0..30, Y -20..0; +90 deg about Z gives X 0..20, Y 0..30; then +100 mm in X.
    assert abs(lo[0] - 100) < 0.5 and abs(hi[0] - 120) < 0.5 and abs(lo[1]) < 0.5 and abs(hi[1] - 30) < 0.5
    fab.build_package(tmp_path, "jlcpcb")
    assert list((tmp_path / "fab" / "keypad").glob("*-gerbers.zip"))


FLAKY_AGENT = textwrap.dedent('''
    import asyncio
    from acp import PROTOCOL_VERSION, RequestError, run_agent
    from acp.helpers import text_block, update_agent_message
    from acp.schema import InitializeResponse, NewSessionResponse, PromptResponse

    class Flaky:
        calls = 0
        def on_connect(self, conn):
            self.conn = conn
        async def initialize(self, protocol_version, client_capabilities=None, client_info=None, **kw):
            return InitializeResponse(protocol_version=PROTOCOL_VERSION)
        async def new_session(self, cwd, mcp_servers=None, **kw):
            return NewSessionResponse(session_id="s1")
        async def prompt(self, session_id, prompt, **kw):
            Flaky.calls += 1
            if Flaky.calls == 1:
                raise RequestError(-32000, "server rejected WebSocket connection: HTTP 503", {"details": "HTTP 503"})
            await self.conn.session_update(session_id=session_id, update=update_agent_message(text_block("ok")))
            return PromptResponse(stop_reason="end_turn")

    asyncio.run(run_agent(Flaky()))
''')


def test_acp_transient_outage_is_retried_not_failed(tmp_path, monkeypatch):
    """A 503 from the hosted service is an outage: wait and resend, do not fail the turn (and burn a fix round)."""
    from rea_hardware.acp import AgentSession, client
    from rea_hardware.acp.agents import AgentSpec

    monkeypatch.setattr(client, "TRANSIENT_BACKOFF_S", (0.1, 0.1))
    script = tmp_path / "flaky_agent.py"
    script.write_text(FLAKY_AGENT)
    spec = AgentSpec(name="flaky", command=[sys.executable, str(script)], description="test")

    async def go():
        async with AgentSession(spec, tmp_path, tmp_path / "log.jsonl") as s:
            return await s.prompt("hi", timeout_s=60)

    r = asyncio.run(go())
    assert r.error is None and r.text == "ok", r.error


def _pcbnew_python() -> str | None:
    from rea_hardware.route import kicad_python

    try:
        return kicad_python()
    except RuntimeError:
        mac = "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3"
        return mac if Path(mac).exists() else None


@kicad
def test_a_board_is_drawn_in_the_middle_of_its_sheet_and_its_3d_frame_stays_at_the_corner(tmp_path):
    """v155 (owner, 19 Nov): every board started at (0, 0) and hung off the sheet's top-left corner in KiCad and in
    the web preview. The scaffold centres it; `board.contract` fails an off-centre board; `rea-hw pcb-center` moves
    one back; 3D exports stay in the frame every gate and render uses (outline top-left at 0, 0)."""
    from importlib import resources

    import trimesh

    from rea_hardware import kicad as K
    from rea_hardware.centre import centre_board, off_centre_mm, origin_off_mm
    from rea_hardware.scaffold import board_origin, create_kicad_project
    from rea_hardware.spec import Spec

    assert board_origin(60, 40) == ("A4", 118.5, 85.0)          # centre (148.5, 105)
    assert board_origin(300, 200)[0] == "A3" and board_origin(400, 280)[0] == "A2"  # the smallest sheet it fits with a margin
    data = yaml.safe_load((resources.files("rea_hardware") / "prompts" / "spec_example.yaml").read_text())
    (tmp_path / "rea").mkdir()
    (tmp_path / "rea" / "spec.yaml").write_text(yaml.safe_dump(data))
    create_kicad_project(tmp_path, Spec.model_validate(data))
    proj = K.find_project(tmp_path)
    board = K.load_board(proj.pcb)
    assert off_centre_mm(board) < 0.1 and origin_off_mm(board) < 0.01
    w, h = board.size
    stl = K.export_3d(proj, tmp_path / "bare.stl", "stl", ["--board-only"])
    lo, hi = trimesh.load(stl, force="mesh").bounds
    assert abs(lo[0]) < 0.05 and abs(hi[1]) < 0.05 and abs(hi[0] - w) < 0.05 and abs(lo[1] + h) < 0.05
    contract = run_gates(tmp_path, only=["board.contract"], offline=True)["results"][0]
    assert not [f for f in contract["findings"] if "sheet" in f["message"] or "origin" in f["message"]]

    # a board made the old way, at (0, 0): the contract says so, and pcb-center moves the whole board
    text = proj.pcb.read_text()
    x0, y0 = board.outline_bbox[:2]
    old = text
    import re as _re

    def shift(m):
        return f"({m.group(1)} {float(m.group(2)) - x0:.4f} {float(m.group(3)) - y0:.4f}"
    old = _re.sub(r"\((start|end|mid) ([-\d.]+) ([-\d.]+)", shift, old)
    old = _re.sub(r"\(at ([-\d.]+) ([-\d.]+)\)", lambda m: f"(at {float(m.group(1)) - x0:.4f} {float(m.group(2)) - y0:.4f})", old)
    old = _re.sub(r"\((aux_axis_origin|grid_origin) [-\d.]+ [-\d.]+\)", r"(\1 0 0)", old)
    proj.pcb.write_text(old)
    assert K.load_board(proj.pcb).outline_bbox[:2] == pytest.approx((0, 0), abs=0.01)
    contract = run_gates(tmp_path, only=["board.contract"], offline=True)["results"][0]
    assert contract["status"] == "FAIL" and any("drawing sheet" in f["message"] for f in contract["findings"])
    py = _pcbnew_python()
    if py is None:
        pytest.skip("no Python with KiCad's pcbnew")
    r = centre_board(proj.pcb, py)
    assert r["moved"] and r["by_mm"] == [pytest.approx(x0, abs=0.1), pytest.approx(y0, abs=0.1)]
    after = K.load_board(proj.pcb)
    assert off_centre_mm(after) < 0.1 and origin_off_mm(after) < 0.01
    holes = sorted((round(f.x - after.outline_bbox[0], 2), round(f.y - after.outline_bbox[1], 2)) for f in after.footprints)
    assert holes == sorted((h["x_mm"], h["y_mm"]) for h in data["board"]["mounting_holes"])
    contract = run_gates(tmp_path, only=["board.contract"], offline=True)["results"][0]
    assert not [f for f in contract["findings"] if "sheet" in f["message"] or "origin" in f["message"] or "hole" in f["message"]]
    assert centre_board(proj.pcb, py)["moved"] is False  # already there: nothing to do
