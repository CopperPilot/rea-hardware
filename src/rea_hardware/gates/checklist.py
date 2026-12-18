"""Revision-bound engineering reviews, additive to automatic gates."""
import hashlib
import json
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[0-9]{2}\.[0-9]{2}$")
    title: str = Field(min_length=1)
    criteria: str = Field(min_length=1)
    evidence: str = Field(min_length=1)
    stage: Literal["design", "approval", "physical"]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint(root):
    """Cover local libraries, settings, project profiles and release artifacts."""
    files = [p for folder in ("hardware", "fab", "rea") for p in (root / folder).rglob("*")
             if p.is_file() and p.suffix not in (".lck", ".kicad_prl")
             and not p.is_relative_to(root / "rea/reviews")]
    manifest = [(p.relative_to(root).as_posix(), digest(p)) for p in sorted(files)]
    return hashlib.sha256(json.dumps(manifest).encode()).hexdigest()


def _status(folder, item, revision):
    record = folder / (item.id + ".json")
    if not record.is_file():
        return "missing"
    try:
        data = json.loads(record.read_bytes())
        if data["inputs_sha256"] != revision or data["id"] != item.id:
            return "stale"
        if data["accepted"] is not True or not isinstance(data["reviewer"], str) or not data["reviewer"].strip():
            return "unsigned"
        date.fromisoformat(data["date"])
        artifact = folder / (item.id + ".md")
        if not artifact.read_bytes().strip() or digest(artifact) != data["sha256"]:
            return "invalid"
    except (OSError, KeyError, ValueError, TypeError):
        return "invalid"
    return "reviewed"


def check(root, result, expected, production):
    path = root / "rea/checklist.json"
    if expected is None and not path.exists():
        return
    if not path.is_file() or digest(path) != expected:
        result.error("Checklist absent or changed since profile approval", str(path))
        return
    items = TypeAdapter(list[Item]).validate_json(path.read_bytes())
    if len({i.id for i in items}) != len(items) or not any(i.stage == "design" for i in items):
        result.error("Expected unique checklist IDs and at least one design item")
        return
    revision = fingerprint(root)
    states = {}
    for item in items:
        # Prototype readiness precedes authorization and physical tests.
        if not production and item.stage != "design":
            states[item.id] = "deferred"
            continue
        state = _status(root / "rea/reviews", item, revision)
        states[item.id] = state
        if state != "reviewed":
            result.error(f"[checklist] {state} review for {item.title}", item.id, item.evidence)
    result.metrics["checklist"] = {"inputs_sha256": revision, "items": states}
