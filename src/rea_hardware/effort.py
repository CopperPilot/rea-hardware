"""Which CopperPilot effort a build can use: Intelligence when the plan allows it, else Balanced (the default).

CopperPilot refuses Intelligence on a free plan ("Upgrade to a paid plan to use Intelligence.", HTTP 402,
`INTELLIGENCE_EFFORT_REQUIRED`). The first agent turn or design review that is refused for it records that here
(`build/rea/effort.json`), and from then on every agent session and every review in the workspace starts at Balanced
instead of being refused first (v162). Before, each agent session (about 20 a build) and each new build process paid
one refused call, and the design review kept a memory of its own.

The record expires after MEMORY_S, so a plan upgraded since is tried at Intelligence again within the day.

A usage limit is not a plan refusal: a paid account that runs out of its usage window keeps Intelligence (before
v162 the agents' loose match on "plan" / "402" / "usage_limit" moved it to Balanced for the rest of the session).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

BALANCED = "balanced"
INTELLIGENCE = "intelligence"
PLAN_REFUSED = re.compile(r"paid plan to use intelligence|INTELLIGENCE_EFFORT_REQUIRED", re.I)
FILE = "effort.json"  # under build/rea; not review-*.json, which the review gates read as the boards' reviews
MEMORY_S = 12 * 3600


def plan_refused(text: str) -> bool:
    """The text is CopperPilot refusing Intelligence for the account's plan (not a usage limit, not an outage)."""
    return bool(PLAN_REFUSED.search(text or ""))


def refusal_line(text: str) -> str:
    """The line of ``text`` that refuses Intelligence, without copper-pilot's "ERROR <check> P0=0 ..." prefix."""
    for line in (text or "").splitlines():
        if PLAN_REFUSED.search(line):
            return re.sub(r"^\s*ERROR\s+\S+\s+(P\d=\d+\s*)*", "", line).strip()[:300]
    return ""


def _file(workspace: str | Path) -> Path:
    return Path(workspace) / "build" / "rea" / FILE


def intelligence_unavailable(workspace: str | Path) -> str:
    """Why Intelligence is known to be unavailable in this workspace (the refusal), or "" when it may be tried."""
    try:
        d = json.loads(_file(workspace).read_text())
        if d.get("effort") == BALANCED and time.time() - float(d.get("at") or 0) < MEMORY_S:
            return str(d.get("reason") or "Intelligence refused for this plan")
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return ""


def mark_unavailable(workspace: str | Path, reason: str) -> bool:
    """Record that the plan refused Intelligence. True when this is news (nothing recent was recorded)."""
    new = not intelligence_unavailable(workspace)
    f = _file(workspace)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"effort": BALANCED, "at": time.time(),
                                 "reason": (reason or "Intelligence refused for this plan")[:300]}))
    except OSError:
        return False  # read-only or gone: the caller still falls back for itself
    return new
