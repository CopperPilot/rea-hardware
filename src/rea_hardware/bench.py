"""Experiment bookkeeping: compare build runs by their metrics.json."""

from __future__ import annotations

import json
from pathlib import Path


def _load(p: Path) -> dict:
    if p.is_dir():
        p = p / "metrics.json"
    return json.loads(p.read_text())


def row(m: dict) -> dict:
    st = m.get("stages", {})
    out = {"label": m.get("label") or m.get("started"), "status": m.get("status"), "total_min": round(m.get("elapsed_s", 0) / 60, 1)}
    for name in ("scope", "electrical", "mechanical", "integration", "package", "judge", "final"):
        s = st.get(name, {})
        out[f"{name}_min"] = round(s.get("seconds", 0) / 60, 1) if s else None
        out[f"{name}_rounds"] = len(s.get("rounds", [])) if s else None
    fin = st.get("final", {})
    out["gates"] = fin.get("counts")
    out["fidelity"] = st.get("judge", {}).get("score")
    out["agent_turns"] = sum(s.get("agent_turns", 0) for s in st.values())
    out["tool_calls"] = sum(s.get("tool_calls", 0) for s in st.values())
    return out


def summarize(paths: list[Path], markdown: bool = True) -> str:
    rows = [row(_load(p)) for p in paths]
    if not markdown:
        return json.dumps(rows, indent=2)
    cols = ["label", "status", "total_min", "scope_min", "electrical_min", "mechanical_min", "integration_min",
            "package_min", "judge_min", "fidelity", "agent_turns", "tool_calls", "gates"]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        lines.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    return "\n".join(lines)
