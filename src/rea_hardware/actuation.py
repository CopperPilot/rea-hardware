"""Known actuation of common switches and encoders, so an actuator's declared axis can be checked against the part
itself instead of the agent's reading of a datasheet (watch i6 declared an Omron B3U-3000P "side-actuated"; it is
top-actuated - the side-operated version is the B3U-3100P).

Classes are relative to the PCB the part is soldered to:
  top               pressed along the board normal (towards the board)
  side              pressed parallel to the board (right-angle / side-operated)
  rotary_horizontal shaft parallel to the board (points out of a board edge)
  rotary_vertical   shaft perpendicular to the board
  code_switch       a set-and-forget DIP/rotary code switch adjusted with a tool - never a user control
"""

from __future__ import annotations

# Normalised MPN prefix (upper case, no '-' or spaces) -> class. Only parts whose actuation is certain.
KNOWN: dict[str, str] = {
    "B3U1000P": "top", "B3U1100P": "side", "B3U3000P": "top", "B3U3100P": "side",  # Omron B3U
    "B3F": "top", "B3FS": "top", "B3SN": "top",  # Omron B3F/B3FS/B3SN
    "PTS526": "top", "PTS636": "top", "PTS645": "top", "PTS810": "top", "PTS815": "top",  # C&K PTS
    "TS1187A": "top", "TS1088": "top",  # XKB
    "EVQP7": "side",  # Panasonic EVQ-P7 side-operated light touch
    "SH7010": "code_switch", "SH7030": "code_switch",  # Nidec Copal rotary code switches
}


def norm(mpn: str) -> str:
    return "".join(c for c in (mpn or "").upper() if c not in "- _")


def classify(mpn: str) -> str | None:
    n = norm(mpn)
    best = None
    for k, v in KNOWN.items():
        if n.startswith(k) and (best is None or len(k) > len(best[0])):
            best = (k, v)
    return best[1] if best else None


def axis_problem(cls: str, kind: str, axis_dot_normal: float, mpn: str) -> str | None:
    """Problem text if a part of class ``cls`` cannot work along the declared axis (|axis . board normal| given)."""
    a = abs(axis_dot_normal)
    if cls == "code_switch":
        return f"{mpn} is a tool-adjusted rotary code switch, not a user control (use an encoder or a tactile switch)"
    if kind in ("push", "slide"):
        if cls == "top" and a < 0.94:
            return (f"{mpn} is top-actuated (pressed along the board normal) but the actuator is declared to press it "
                    "sideways; use a side-operated part (e.g. Omron B3U-3100P) for a side button")
        if cls == "side" and a > 0.3:
            return f"{mpn} is side-operated but the actuator presses it along the board normal; use a top-actuated part"
        if cls.startswith("rotary"):
            return f"{mpn} is an encoder, not a push switch"
    if kind == "rotate":
        if cls == "rotary_horizontal" and a > 0.3:
            return f"{mpn} has its shaft parallel to the board but the actuator turns about the board normal"
        if cls == "rotary_vertical" and a < 0.94:
            return f"{mpn} has its shaft perpendicular to the board but the actuator turns about an axis along it"
        if cls in ("top", "side"):
            return f"{mpn} is a push switch, not an encoder"
    return None
