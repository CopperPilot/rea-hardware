"""DESIGN.md section 12 "Deviations from reference": parse the table and match failures / judge differences to rows.

A row excuses a failing check or a judge difference only when it is APPROVED: the "Why" cell is filled and the
"Owner" cell contains "approved".  A row matches a check when:

* its Item names the check's item (case-insensitive, either contains the other), or
* any cell names the check id in backticks, e.g. ``rear_shock_angle_dynamics``.

Judge differences carry the Item of the row they claim (or none); the claim counts only if that row exists and is
approved.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

DESIGN = Path(__file__).resolve().parents[4] / "docs" / "vehicle" / "DESIGN.md"
COLUMNS = ("item", "reference", "ours", "why", "impact", "owner")


@dataclass
class Deviation:
    item: str
    reference: str = ""
    ours: str = ""
    why: str = ""
    impact: str = ""
    owner: str = ""

    @property
    def approved(self) -> bool:
        return bool(self.why.strip()) and "approved" in self.owner.lower() and "not approved" not in self.owner.lower()

    def text(self) -> str:
        return " | ".join(getattr(self, c) for c in COLUMNS)

    def as_dict(self):
        return {**asdict(self), "approved": self.approved}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def section(md: str, number: int = 12) -> str:
    """Text of section ``## <number>.`` up to the next ``## `` heading."""
    m = re.search(rf"^## {number}\.[^\n]*\n(.*?)(?=^## |\Z)", md, flags=re.S | re.M)
    return m.group(1) if m else ""


def parse(md: str | None = None, path: Path | None = None) -> list[Deviation]:
    """Rows of the first markdown table in section 12 (header row and separator skipped)."""
    if md is None:
        md = Path(path or DESIGN).read_text()
    sec = section(md, 12)
    rows = []
    header = None
    for line in sec.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            if rows or header:
                if s == "":
                    continue
                break  # the table ended
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            header = [_norm(c) for c in cells]
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        d = dict(zip(header, cells, strict=False))
        rows.append(Deviation(**{c: d.get(c, "") for c in COLUMNS}))
    return rows


def match_check(check, rows: list[Deviation]) -> Deviation | None:
    """The first approved row excusing ``check`` (a checks.Check or dict with id / item)."""
    cid = check["id"] if isinstance(check, dict) else check.id
    item = _norm(check["item"] if isinstance(check, dict) else check.item)
    for r in rows:
        if not r.approved:
            continue
        ri = _norm(r.item)
        if ri and (ri == item or (len(ri) > 3 and (ri in item or item in ri))):
            return r
        if f"`{cid}`" in r.text():
            return r
    return None


def find_row(item: str | None, rows: list[Deviation]) -> Deviation | None:
    """The row a judge difference names (exact item, normalised), approved or not."""
    if not item:
        return None
    n = _norm(item)
    for r in rows:
        if _norm(r.item) == n:
            return r
    return None
