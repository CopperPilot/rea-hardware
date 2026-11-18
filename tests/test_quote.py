"""The manufacturing estimate: every JLC service subtype can be priced, the sums add up, the review is held to evidence."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
import yaml

from rea_hardware import quote as Q

BAND = {
    "product": "Band",
    "boards": [{"id": "main", "width_mm": 30, "height_mm": 16, "layers": 4, "thickness_mm": 0.8, "finish": "enig",
                "assembly": {"sides": 2, "smt_joints": 320, "part_types": 30, "extended_types": 12, "leadless_types": 3},
                "bom": [{"value": "100nF", "refs": ["C1", "C2"], "qty": 2, "lcsc": "C14663"},
                        {"value": "nRF52840 module", "refs": ["U1"], "qty": 1, "lcsc": "C999"}]}],
    "mech": [{"id": "shell", "process": "injection", "volume_cm3": 3.2, "bbox_mm": [40, 20, 9]},
             {"id": "crown", "process": "turning", "material": "brass", "volume_cm3": 0.3, "bbox_mm": [6, 6, 4]}],
    "purchased": [{"id": "battery", "description": "LiPo battery 95 mAh"}],
    "cables": [{"id": "batt", "kind": "harness", "pins": 2, "length_mm": 40}],
}


def test_every_jlc_subtype_a_quote_can_price_has_a_benchmark_case_in_range():
    """JLC makes boards (FR-4 by layer count, flex, HDI, metal core, RF), assembles them three ways, prints in seven
    technologies, machines four ways and makes sheet metal three ways. None may be missing from the model unnoticed."""
    r = Q.benchmark()
    bad = [(c["id"], c["value"], c["expect"], c["errors"], c["missing"], c["warned"]) for c in r["cases"] if not c["ok"]]
    assert not bad, bad
    assert r["uncovered"] == [], f"no benchmark case covers {r['uncovered']}"
    assert r["total"] >= 30


def test_capability_file_names_its_source_for_every_price():
    def walk(node, path=""):
        if isinstance(node, dict):
            if "basis" in node:
                assert node["basis"] in ("published", "assumption", "live"), path
                if node["basis"] == "published":
                    assert str(node.get("source") or "").startswith("http") or path.startswith("services/pcba"), f"{path}: published without a URL"
            for k, v in node.items():
                walk(v, f"{path}/{k}".strip("/"))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    caps = Q.capabilities()
    walk(caps["services"], "services")
    assert caps["order_quantity"] == Q.QUANTITY == 5
    assert {"final_assembly", "injection_moulding", "cable_harness"} <= set(caps["not_offered"])


def test_a_quote_adds_up_and_says_where_each_number_came_from():
    seen = []

    def lookup(code):
        seen.append(code)
        return {"found": True, "unit": 0.02, "tiers": [{"from": 1, "price": 0.02}, {"from": 10, "price": 0.01}], "stock": 4, "mpn": "CL05"} \
            if code == "C14663" else {"found": False}

    q = Q.estimate(BAND, lookup=lookup)
    assert Q.validate(q) == [] and q["quantity"] == 5 and q["per_unit"] == round(q["total"] / 5, 2)
    assert q["likely_range"][0] < q["total"] < q["likely_range"][1]
    cats = {c["id"]: c for c in q["categories"]}
    assert set(cats) == {"pcb", "pcba", "parts", "printing", "cnc", "purchased", "shipping"}
    parts = cats["parts"]["items"][0]["lines"]
    assert parts[0]["basis"] == "live" and parts[0]["amount"] == 0.10  # 10 capacitors at the 10+ price break
    assert parts[1]["basis"] == "assumption" and "not found in the catalogue" in parts[1]["note"]
    assert any("4 in stock, 10 needed" in w for w in q["warnings"])
    assert cats["pcba"]["items"][0]["subtype"] == "standard" and any("both sides" in w for w in q["warnings"])
    assert any("Injection moulding is not a JLC service" in w for w in q["warnings"])
    assert cats["cnc"]["items"][0]["subtype"] == "turning" and cats["cnc"]["items"][0]["spec"]["material"] == "Brass - H59"
    labels = [x["label"] for x in q["not_done_by_jlc"]]
    assert any("box build" in x for x in labels) and any("cables" in x.lower() for x in labels)
    assert set(q["by_basis"]) <= {"published", "live", "assumption", "agent"} and seen == ["C14663", "C999"]
    md = Q.markdown(q)
    assert "for 5 units" in md and "## Not done by JLC" in md and "| published |" in md


def test_the_review_changes_how_parts_are_made_and_a_price_without_a_source_is_dropped():
    review = {
        "mech": {"shell": {"process": "mjf", "material": "PA12-HP Nylon", "inserts": 2, "why": "5 units"},
                 "ghost": {"process": "cnc"}},
        "purchased": {"battery": {"unit_price": 2.85, "source": "https://www.lcsc.com/product-detail/C1.html", "where": "LCSC"}},
        "cables": {"batt": {"unit_price": 0.4, "source": "a shop I remember"}},
        "line_prices": [{"item": "cnc/crown", "amount": 41.0, "source": "https://jlccnc.com/quote", "note": "instant quote"},
                        {"item": "pcb/main", "amount": 1.0}],
        "shipping": {"amount": 30.0, "source": "https://jlcpcb.com/shipping"},
        "not_jlc": [{"label": "Strap", "who": "a strap supplier"}], "risks": ["U1 is low on stock"],
    }
    f, problems = Q.apply_review(BAND, review)
    assert any("ghost" in p for p in problems) and any("cables/batt" in p for p in problems) and any("pcb/main" in p for p in problems)
    q = Q.estimate(f)
    assert Q.validate(q) == [] and q["basis"] == "model+review"
    cats = {c["id"]: {i["id"]: i for i in c["items"]} for c in q["categories"]}
    shell = cats["printing"]["shell"]
    assert shell["subtype"] == "mjf" and shell["warnings"] == [] and any("threaded insert" in x["label"] for x in shell["lines"])
    assert cats["cnc"]["crown"]["total"] == 41.0 and cats["cnc"]["crown"]["lines"][0]["basis"] == "agent"
    assert cats["purchased"]["battery"]["total"] == 14.25 and cats["purchased"]["battery"]["lines"][0]["basis"] == "agent"
    assert cats["purchased"]["batt"]["lines"][0]["basis"] == "assumption"  # the unsourced cable price was not taken
    assert cats["shipping"]["shipping"]["total"] == 30.0
    assert any(x["label"] == "Strap" for x in q["not_done_by_jlc"]) and q["risks"] == ["U1 is low on stock"]
    assert BAND["mech"][0]["process"] == "injection"  # the facts given in are not changed


def test_validate_rejects_a_quote_that_does_not_add_up_or_is_not_for_five():
    q = Q.estimate(BAND)
    bad = json.loads(json.dumps(q))
    bad["categories"][0]["items"][0]["total"] += 5
    assert any("lines add to" in e for e in Q.validate(bad))
    assert any("a quote is for 5" in e for e in Q.validate({**q, "quantity": 100}))
    assert Q.validate({**q, "categories": []})


def test_quote_stage_prices_asks_for_a_review_and_prices_again(tmp_path, monkeypatch):
    """At the end of a build: the model's estimate, then the agent's review of it, then the estimate with the review."""
    from rea_hardware import pipeline

    monkeypatch.setattr(Q, "facts", lambda ws: json.loads(json.dumps(BAND)))
    monkeypatch.setattr(Q, "catalogue_lookup", lambda code: {"found": False})
    monkeypatch.setattr(pipeline, "_git_commit", lambda *a: None)
    events, prompts = [], []

    class Sess:
        def __init__(self, agent, cwd, log, effort=None, label=None, echo=False):
            assert label == "quote"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def prompt(self, text, images=None, timeout_s=None):
            prompts.append(text)
            assert (tmp_path / "build/rea/quote-facts.json").exists() and (tmp_path / "build/rea/jlc-capabilities.yaml").exists()
            assert json.loads((tmp_path / "fab/quote.json").read_text())["basis"] == "model"
            (tmp_path / Q.REVIEW).write_text(yaml.safe_dump({"mech": {"shell": {"process": "mjf", "material": "PA12-HP Nylon"}},
                                                             "notes": ["checked"]}))
            return SimpleNamespace(error=None, tool_calls=12, seconds=300.0, tokens=0, effort=None, stop_reason="end_turn")

    monkeypatch.setattr(pipeline, "AgentSession", Sess)
    (tmp_path / "rea").mkdir()
    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.ws, p.run_dir, p.cfg = tmp_path, tmp_path / "run", pipeline.BuildConfig(workspace=tmp_path)
    p.kw = lambda **k: {"rhw": "rea-hw", **k}
    stage: dict = {}
    p.rec = SimpleNamespace(event=lambda s, k, **kw: events.append((k, kw)), agent_result=lambda *a: None, stage=lambda s: stage,
                            timed=lambda s: __import__("contextlib").nullcontext())
    asyncio.run(p.quote())
    kinds = [k for k, _ in events]
    assert kinds == ["estimate", "reviewed"], events
    assert "for\n**5 units**" in prompts[0] or "**5 units**" in prompts[0]
    assert "rea/quote-review.yaml" in prompts[0] and "Every price needs" in prompts[0]
    final = json.loads((tmp_path / "fab/quote.json").read_text())
    assert final["basis"] == "model+review" and final["notes"] == ["checked"] and Q.validate(final) == []
    assert not any("Injection moulding" in w for w in final["warnings"])  # the review said how to make it
    assert (tmp_path / "fab/QUOTE.md").read_text().startswith("# Manufacturing estimate: Band")
    assert stage["total"] == final["total"]

    # with the estimate switched off, nothing runs
    events.clear()
    p.cfg = pipeline.BuildConfig(workspace=tmp_path, quote=False)
    asyncio.run(p.quote())
    assert events == []


@pytest.mark.parametrize("process, service, subtype", [("mjf", "printing", "mjf"), ("resin", "printing", "sla"), ("cnc_5_axis", "cnc", "milling_5_axis"),
                                                        ("sheet_metal", "sheet_metal", "bent"), ("laser_cut", "sheet_metal", "laser_cut")])
def test_a_process_name_maps_to_its_jlc_service(process, service, subtype):
    item = Q.price_mech({"id": "p", "process": process, "volume_cm3": 5, "bbox_mm": [40, 30, 5]})
    assert item["category"] == service and item["subtype"] == subtype and item["total"] > 0
