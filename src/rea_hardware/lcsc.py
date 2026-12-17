"""Live part lookup against the JLCPCB/LCSC catalog, with a small on-disk cache.

Used by the sourcing gate and exposed to agents (``rea-hw parts``) so they pick parts that exist
and are in stock instead of typing part numbers from memory.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

JLC_SEARCH = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"
LCSC_DETAIL = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode={code}"
UA = "Mozilla/5.0 (rea-hardware part check)"
CACHE_TTL_S = 24 * 3600
LCSC_RE = re.compile(r"^C\d{2,9}$")


@dataclass
class PartInfo:
    lcsc: str
    found: bool
    mpn: str = ""
    manufacturer: str = ""
    description: str = ""
    package: str = ""
    stock: int = 0
    library: str = ""  # base | expand | preferred (JLC naming)
    datasheet: str = ""
    url: str = ""
    price_1: float | None = None
    tiers: list = field(default_factory=list)  # [{from, price}] quantity breaks, as the order page charges
    source: str = ""
    error: str = ""

    @property
    def basic(self) -> bool:
        return self.library in ("base", "basic", "preferred")


def _cache_path() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "rea-hardware"
    base.mkdir(parents=True, exist_ok=True)
    return base / "lcsc.json"


def _load_cache() -> dict:
    p = _cache_path()
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _save_cache(cache: dict) -> None:
    """Atomic write with a temp file unique to this writer: parallel gate runs share the cache (a fixed "lcsc.tmp"
    raced: one process's replace moved the other's temp away). The cache is best-effort, so never fail on it."""
    import os
    import tempfile

    p = _cache_path()
    try:
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".lcsc-", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(cache))
        os.replace(tmp, p)
    except OSError:
        pass


def _post(url: str, payload: dict, timeout: float = 20) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https endpoints
        return json.loads(r.read().decode())


def _get(url: str, timeout: float = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read().decode())


def _from_jlc(item: dict) -> PartInfo:
    prices = item.get("componentPrices") or []
    return PartInfo(
        lcsc=item.get("componentCode", ""),
        found=True,
        mpn=item.get("componentModelEn", "") or "",
        manufacturer=item.get("componentBrandEn", "") or "",
        description=item.get("describe", "") or item.get("componentTypeEn", "") or "",
        package=item.get("componentSpecificationEn", "") or "",
        stock=int(item.get("stockCount") or 0),
        library=item.get("componentLibraryType", "") or "",
        datasheet=item.get("dataManualUrl", "") or "",
        url=item.get("lcscGoodsUrl", "") or "",
        price_1=prices[0].get("productPrice") if prices else None,
        tiers=sorted(({"from": int(t.get("startNumber") or 1), "price": float(t.get("productPrice") or 0)}
                      for t in prices if t.get("productPrice")), key=lambda t: t["from"]),
        source="jlcpcb",
    )


def search(keyword: str, limit: int = 10) -> list[PartInfo]:
    data = _post(JLC_SEARCH, {"keyword": keyword, "currentPage": 1, "pageSize": limit})
    info = (data.get("data") or {}).get("componentPageInfo") or {}
    return [_from_jlc(i) for i in (info.get("list") or [])]


def lookup(code: str, use_cache: bool = True) -> PartInfo:
    code = code.strip().upper()
    if not LCSC_RE.match(code):
        return PartInfo(code, False, error="not an LCSC part number (expected C followed by digits)")
    cache = _load_cache() if use_cache else {}
    hit = cache.get(code)
    if hit and time.time() - hit.get("_t", 0) < CACHE_TTL_S:
        data = {k: v for k, v in hit.items() if k != "_t"}
        return PartInfo(**data)
    info: PartInfo | None = None
    try:
        for item in search(code, limit=5):
            if item.lcsc.upper() == code:
                info = item
                break
        if info is None:
            detail = (_get(LCSC_DETAIL.format(code=code)) or {}).get("result")
            if detail:
                info = PartInfo(
                    lcsc=code, found=True, mpn=detail.get("productModel", ""),
                    manufacturer=detail.get("brandNameEn", ""), description=detail.get("productNameEn", ""),
                    package=detail.get("encapStandard", ""), stock=int(detail.get("stockNumber") or 0),
                    datasheet=detail.get("pdfUrl", "") or "", source="lcsc",
                    url=f"https://www.lcsc.com/product-detail/{code}.html",
                )
            else:
                info = PartInfo(code, False, error="not found in JLCPCB or LCSC catalog", source="jlcpcb+lcsc")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return PartInfo(code, False, error=f"lookup failed: {exc}", source="network")
    if use_cache:
        cache = _load_cache()
        cache[code] = {**asdict(info), "_t": time.time()}
        _save_cache(cache)
    return info


def live_assembly_stock(code: str) -> tuple[PartInfo, int | None]:
    """Query both inventories independently. Never substitute retail stock for SMT stock."""
    try:
        jlc = next((p for p in search(code, limit=5) if p.lcsc.upper() == code),
                   PartInfo(code, False, source="jlcpcb"))
        detail = _get(LCSC_DETAIL.format(code=code)).get("result") or {}
        stock = detail.get("stockNumber") if detail.get("productCode") == code else None
        return jlc, int(stock) if stock is not None else None
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        return PartInfo(code, False, error=f"lookup failed: {exc}", source="network"), None
