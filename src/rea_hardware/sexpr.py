"""Minimal, correct S-expression reader for KiCad files.

Reading only. rea-hardware never edits KiCad files with regex; agents edit through KiCad
tooling and rea reads the result back here to check it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

Node = list  # list[str | Node]


class Sym(str):
    """An unquoted atom (keyword or number). Quoted strings are plain ``str``."""


def parse(text: str) -> Node:
    stack: list[list] = [[]]
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(":
            stack.append([])
            i += 1
        elif c == ")":
            done = stack.pop()
            stack[-1].append(done)
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while j < n:
                ch = text[j]
                if ch == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    buf.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
                    j += 2
                    continue
                if ch == '"':
                    break
                buf.append(ch)
                j += 1
            stack[-1].append("".join(buf))
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n()"':
                j += 1
            stack[-1].append(Sym(text[i:j]))
            i = j
    root = stack[0]
    return root[0] if len(root) == 1 else root


def load(path: str | Path) -> Node:
    return parse(Path(path).read_text(encoding="utf-8"))


def head(node) -> str | None:
    return str(node[0]) if isinstance(node, list) and node else None


def children(node: Node, name: str | None = None) -> Iterator[Node]:
    for item in node[1:] if isinstance(node, list) else []:
        if isinstance(item, list) and (name is None or head(item) == name):
            yield item


def child(node: Node, name: str) -> Node | None:
    return next(children(node, name), None)


def walk(node: Node, name: str | None = None) -> Iterator[Node]:
    if not isinstance(node, list):
        return
    if name is None or head(node) == name:
        yield node
    for item in node[1:]:
        if isinstance(item, list):
            yield from walk(item, name)


def value(node: Node | None, index: int = 1, default=None):
    if node is None or len(node) <= index:
        return default
    return node[index]


def zone_net(zone: Node) -> str:
    """A zone's net name. KiCad 10 writes it as ``(net "GND")``; KiCad 9 and older wrote ``(net 3) (net_name "GND")``.
    Reading only ``net_name`` gave every KiCad 10 zone no net (v169: 4G phone y8s9479gqh42, whose In1.Cu GND plane
    was invisible to `board.high_speed`, so USB_DP/DM read "0% over a plane" on every round of 18 runs)."""
    name = value(child(zone, "net_name"), 1, None)
    if name:
        return str(name)
    v = value(child(zone, "net"), 1, None)
    return v if isinstance(v, str) and not isinstance(v, Sym) else ""


def num(node: Node | None, index: int = 1, default: float = 0.0) -> float:
    v = value(node, index)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def prop(node: Node, key: str) -> str | None:
    """KiCad ``(property "Key" "Value" ...)`` lookup."""
    for p in children(node, "property"):
        if len(p) > 2 and p[1] == key:
            return str(p[2])
    return None
