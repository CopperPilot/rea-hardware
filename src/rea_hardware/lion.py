"""Live part lookup against the Lion Circuits parts catalogue (lioncircuits.com/parts), with an on-disk cache.

Lion Circuits (India) assembles from its own stock and from distributors it buys from; its site search returns, per
part, whether it is in stock, the unit price in INR, the lead time in days and whether Lion holds it in-house
(``isLcPart``: ships in a day). Orders are by manufacturer part number, so the key here is the MPN.

The search is a fuzzy full-text search, so a lookup only counts an exact MPN match (case and punctuation folded).
Its web firewall rejects queries with parentheses, so a Hirose-style "DF40C-100DS-0.4V(51)" is searched by the part
before the bracket and matched in full.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

SEARCH = "https://www.lioncircuits.com/api/search?searchQuery={q}&page=1&limit={n}"
UA = "curl/8.5.0"  # the site's firewall answers 403 to Python's default and to browser-like agents without cookies
CACHE_TTL_S = 24 * 3600
MAX_LEAD_DAYS = 15


@dataclass
class LionPart:
    mpn: str
    found: bool
    manufacturer: str = ""
    description: str = ""
    stock: bool = False
    in_house: bool = False  # Lion holds it itself (1-day dispatch)
    lead_time_days: int | None = None
    price_inr: float | None = None
    moq: int | None = None
    datasheet: str = ""
    error: str = ""


def norm(mpn: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (mpn or "").upper())


def _queries(mpn: str) -> list[str]:
    """Search terms, most specific first. The full-text search ranks a full MPN like "USB4105-GF-A" below fuzzy
    hits but finds it by its prefix "USB4105", so shorter dash-separated prefixes are tried too."""
    base = mpn.split("(")[0].strip() or mpn
    out = [base]
    parts = base.split("-")
    for n in range(len(parts) - 1, 0, -1):
        head = "-".join(parts[:n])
        if len(norm(head)) >= 5:
            out.append(head)
    stem = re.match(r"^(.*\d)[A-Za-z]+$", base)  # TPD12S016PWR -> TPD12S016 (package/reel suffix)
    if stem and len(norm(stem.group(1))) >= 5:
        out.append(stem.group(1))
    if "(" in mpn:  # DF40HC(3.0)-100DS-0.4V(51) -> DF40HC3.0
        out.append(re.sub(r"[()]", "", mpn.split("-")[0]))
    return list(dict.fromkeys(out))


def _cache_path() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "rea-hardware"
    base.mkdir(parents=True, exist_ok=True)
    return base / "lion.json"


def _load_cache() -> dict:
    try:
        return json.loads(_cache_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _save_cache(cache: dict) -> None:
    p = _cache_path()
    try:
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".lion-", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(cache))
        os.replace(tmp, p)
    except OSError:
        pass


def _get(url: str, timeout: float = 30) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https endpoint
        return json.loads(r.read().decode())


def _part(r: dict) -> LionPart:
    return LionPart(mpn=r.get("mpn", ""), found=True, manufacturer=r.get("manufacturer") or "",
                    description=r.get("description") or "", stock=bool(r.get("stock")),
                    in_house=bool(r.get("isLcPart")), lead_time_days=r.get("lead_time"),
                    price_inr=r.get("price"), moq=r.get("moq"), datasheet=r.get("datasheet") or "")


def search(query: str, limit: int = 20) -> list[LionPart]:
    data = _get(SEARCH.format(q=urllib.parse.quote(query), n=limit))
    return [_part(r) for r in data.get("results") or []]


def pick(mpn: str, results: list[LionPart]) -> LionPart | None:
    """The catalogue entry for exactly this MPN: in-stock first, then in-house, then cheapest."""
    want = norm(mpn)
    hits = [p for p in results if norm(p.mpn) == want]
    if not hits:
        return None
    return sorted(hits, key=lambda p: (not p.stock, not p.in_house, p.price_inr or 1e12))[0]


def lookup(mpn: str, use_cache: bool = True) -> LionPart:
    mpn = (mpn or "").strip()
    if not mpn:
        return LionPart(mpn, False, error="no MPN")
    key = norm(mpn)
    cache = _load_cache() if use_cache else {}
    hit = cache.get(key)
    if hit and time.time() - hit.get("_t", 0) < CACHE_TTL_S:
        return LionPart(**{k: v for k, v in hit.items() if k != "_t"})
    try:
        info = None
        for q in _queries(mpn):
            info = pick(mpn, search(q, 40))
            if info is not None:
                break
        if info is None:
            info = LionPart(mpn, False, error="not in the Lion Circuits catalogue")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return LionPart(mpn, False, error=f"lookup failed: {exc}")
    cache = _load_cache()
    cache[key] = {**asdict(info), "_t": time.time()}
    _save_cache(cache)
    return info
