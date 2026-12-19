"""The scope contract: ``rea/spec.yaml``.

The spec is written once, in the scope phase, from the input images and prompt. Every later
phase (electrical, mechanical, sourcing) works against it in parallel, and every gate checks
the design against it. Coordinates:

* **Board coords** (KiCad PCB editor): origin at the board outline's top-left corner, x right,
  y down, millimetres. ``board.placement`` uses these.
* **World / mesh frame** (what ``kicad-cli pcb export stl`` produces): X = x, Y = -y, Z up from
  the board's bottom face; the front (F.Cu) side faces +Z. Enclosure STLs, purchased-part poses and
  assembly directions use this frame.
* **Product front view** (``fidelity.must_match``): origin at the product's front-view top-left,
  x right, y down, millimetres, as seen in the reference photo.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SPEC_PATH = Path("rea/spec.yaml")


class _M(BaseModel):
    model_config = ConfigDict(extra="allow")


class Feature(_M):
    id: str
    name: str
    view: Literal["front", "rear", "left", "right", "top", "bottom", "any"] = "front"
    kind: str = "other"  # display | button | port | led | sensor | switch | texture | label | fastener | strap | other
    center_mm: list[float] | None = None
    size_mm: list[float] | None = None
    implement: Literal["pcb", "case", "purchased", "pcb+case", "none"] = "case"
    source: Literal["photo", "prompt", "default", "research"] = "photo"
    confidence: Literal["high", "medium", "low"] = "medium"
    # "open": only visible in the use pose of an articulated product (a laptop's keyboard and screen). The
    # closed-pose ray test skips it; the judge checks it on the open-pose renders.
    pose: Literal["closed", "open"] = "closed"
    notes: str = ""


class Envelope(_M):
    width_mm: float
    height_mm: float
    depth_mm: float
    corner_radius_mm: float = 0.0
    derivation: str = ""
    # World-frame position of the product's front-view top-left corner on its front face:
    # [x, y, z]. Maps fidelity.must_match coordinates onto the 3D assembly.
    front_origin_world_mm: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])


class KeyDimension(_M):
    """A proportion the build must match, measured on the assembled meshes by `fidelity.dims` (owner feedback,
    watch i9: bezels too thick and a boxy side profile that no gate measured)."""
    name: str
    kind: Literal["overall_width", "overall_height", "overall_depth", "bezel", "edge_thickness", "center_thickness",
                  "corner_radius"]
    value_mm: float
    tol_mm: float = 0.75
    source: str = ""  # where the number comes from (published spec, measured on which photo)


class Fidelity(_M):
    must_match: list[Feature]
    out_of_scope: list[str] = Field(default_factory=list)
    brand_marks_excluded: list[str] = Field(default_factory=list)
    dimensions: list[KeyDimension] = Field(default_factory=list)


class Product(_M):
    slug: str
    name: str
    summary: str
    category: str = ""

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,48}", v):
            raise ValueError("slug must be lowercase kebab-case")
        return v


class Fab(_M):
    profile: str = "jlcpcb"
    layers: int = 2
    thickness_mm: float = 1.6
    # v184: the via build the board is designed for. "none": through vias only. "N+X+N" (1+N+1, 2+N+2, 3+N+3): laser
    # microvias between the outer N layers on each side (stacked for skips), through vias, and with buried_core a
    # mechanical buried via over the core. board.via_structure fails every via outside it.
    hdi: Literal["none", "1+N+1", "2+N+2", "3+N+3"] = "none"
    buried_core: bool = False
    assembly_sides: list[Literal["top", "bottom"]] = Field(default_factory=lambda: ["top"])
    jlc_lcsc_stock_boards: int | None = Field(default=None, ge=1)  # Require both live inventories for this lot


class Block(_M):
    id: str
    purpose: str
    key_parts: list[str] = Field(default_factory=list)
    reference: str | None = None


class HighSpeedGroup(_M):
    """Nets routed as one controlled-impedance, length-matched group (a DDR byte lane, a MIPI link, USB)."""
    name: str
    board: str = "main"  # board id (sub_boards[].id) the nets are routed on
    nets: list[str]  # net names or globs ("DDR_DQ[0-7]", "/DSI0_D*"); a KiCad sheet prefix ("/") is ignored
    kind: Literal["length_match", "diff_pairs"] = "length_match"
    tolerance_mm: float = 1.0  # length_match: longest - shortest; diff_pairs: P/N skew within each pair
    impedance_ohm: float | None = None  # single-ended target (length_match groups)
    diff_impedance_ohm: float | None = None  # differential target (diff_pairs groups)
    source: str = ""  # where the numbers come from (SoC hardware design guide section, interface spec)
    # board.ddr: the DDR role of every net in the group when its name does not say it (DQ5, DQS0_P, CK_t, CA3...)
    role: Literal["dq", "dm", "dqs", "ck", "wck", "ca", "cke", "cs", "odt", "reset"] | None = None
    max_vias: int | None = None  # board.ddr: vias allowed per net (default 2)


class Electrical(_M):
    mcu: str
    power: str
    blocks: list[Block]
    nets_must_connect: list[list[str]] = Field(default_factory=list)  # [["U1.IO4", "SW1.1"], ...]
    high_speed: list[HighSpeedGroup] = Field(default_factory=list)
    ddr_rules: Literal["ti-am62x", "micron-tn4113-ddr3"] | None = None


class Hole(_M):
    x_mm: float
    y_mm: float
    drill_mm: float
    plated: bool = False


class Placement(_M):
    ref: str
    role: str
    side: Literal["top", "bottom"] = "top"
    x_mm: float
    y_mm: float
    rot_deg: float | None = None
    tolerance_mm: float = 0.5
    feature: str | None = None
    # Which way a connector mates, in board coords (y down), when its family/pads cannot say (board.connector_mating)
    mates: Literal["+x", "-x", "+y", "-y", "up", "down"] | None = None
    mates_source: str = ""  # the datasheet drawing that shows it


class HeightZone(_M):
    """An area of a board side where parts may be no taller than ``max_height_mm`` (0: no parts at all), e.g. under
    a camera or module on standoffs. Board coords: mm from the outline's top-left corner, y down (as placement).
    Checked by board.height_zones from the real 3D models; a 0 mm zone also needs a KiCad keepout rule area that
    forbids footprints, so KiCad's own DRC enforces it while the board is edited."""
    id: str
    side: Literal["top", "bottom"] = "top"
    rect_mm: list[float]  # [x0, y0, x1, y1]
    max_height_mm: float
    allow_refs: list[str] = Field(default_factory=list)  # parts that carry the overhead part (its standoffs)
    reason: str = ""  # the stack-up it comes from, e.g. "3.0 spacer + 0.5 washer - 1.85 camera back - 0.5 margin"
    source: str = ""  # the drawing / model the overhead part's numbers come from


class BoardSpec(_M):
    width_mm: float
    height_mm: float
    corner_radius_mm: float = 0.0
    mounting_holes: list[Hole] = Field(default_factory=list)
    placement: list[Placement] = Field(default_factory=list)
    max_component_height_mm: dict[str, float] = Field(default_factory=lambda: {"top": 6.0, "bottom": 6.0})
    keepouts: list[dict] = Field(default_factory=list)
    height_zones: list[HeightZone] = Field(default_factory=list)


class SubBoard(BoardSpec):
    """An additional PCB (a keyboard, a remote, a daughterboard). Its KiCad project lives at
    hardware/<id>/<slug>-<id>.kicad_pro and uses its own board coords (outline top-left at the origin). In the
    world frame its exported 3D model is rotated by ``world_rotation_deg`` (XYZ Euler, degrees) and then
    translated by ``world_position_mm``."""
    id: str
    name: str = ""
    layers: int | None = None
    world_position_mm: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    world_rotation_deg: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", v) or v == "main":
            raise ValueError("sub-board id must be short lowercase (not 'main')")
        return v


class Part(_M):
    refs: list[str]
    role: str
    mpn: str
    lcsc: str | None = None
    footprint: str = ""
    description: str = ""


class PartConnector(_M):
    """A connector on a bought part (a keyboard module's FPC tail, a display's eDP socket, a battery lead's plug)."""
    id: str  # e.g. "fpc_tail", "edp", "lead"
    at_mm: list[float]  # where the mating cable/connector meets it: world point, or offset from the part's position_mm
    pins: int
    pitch_mm: float = 0.0  # 0 for wire leads
    kind: str = ""  # e.g. "FPC tail, 0.5 mm, contacts down", "JST-SH 3-pin plug on 50 mm lead", "eDP 40-pin socket"
    # Flat-cable sockets and tails (required when an ffc/fpc cable ends here): the world direction the cable leaves
    # the part through the socket's mouth, and the socket's long axis (the ribbon's width runs along it). A 15-pin
    # camera socket along a camera's edge: mouth out through that edge, long_axis along the edge.
    mouth: list[float] | None = None
    long_axis: list[float] | None = None
    # Which way the plugged-in ribbon's exposed contacts face (a camera's underside socket: up, towards the camera
    # board), and where pin 1's contact sits (world point): `integration.cables` checks the cable type joins the
    # right faces and that pin 1 meets pin 1 (a mirrored camera cable puts 3.3 V on ground).
    contacts_face: list[float] | None = None
    pin1_mm: list[float] | None = None


class Lens(_M):
    """A camera's optics, for `integration.camera_view`: the view cone must leave the product without touching it."""
    at_mm: list[float]  # world point at the centre of the lens front
    axis: list[float]  # world direction the camera looks
    h_axis: list[float]  # world direction of the image's horizontal (the sensor's long side)
    hfov_deg: float  # from the datasheet (AI Camera: 66.3)
    vfov_deg: float  # (AI Camera: 52.3)
    tol_deg: float = 3.0  # datasheet tolerance added to each half-angle
    diameter_mm: float = 0.0  # lens front diameter: rays start across it, not just at its centre


class Purchased(_M):
    id: str
    description: str
    mpn: str = ""
    lcsc: str | None = None
    url: str | None = None
    datasheet: str | None = None
    dims_mm: list[float]  # [x, y, z] box in world frame before pose
    position_mm: list[float]  # world-frame minimum corner when seated
    connects_to: str | None = None
    dims_source: str = ""
    # Detailed geometry from the part's drawing, built by the mechanical agent with rea_hardware.cad (watertight STL,
    # world frame, seated, inside the dims_mm box). Without it the part is its dims_mm box.
    model: str | None = None  # e.g. case/purchased/keyboard_module.stl
    # Printed/visible detail drawn in a contrasting colour but not collision-checked (key legends, a panel's
    # active area), e.g. case/purchased/keyboard_module_legends.stl
    decor: str | None = None
    decor_color: str = "#f2f2f2"
    connectors: list[PartConnector] = Field(default_factory=list)
    lens: Lens | None = None
    # Meant to show through or stand out of the case (a label, a grip pad): `integration.containment` skips it.
    exposed: bool = False
    color: str = "#20242a"


class EnclosurePart(_M):
    id: str
    file: str  # e.g. case/out/front_shell.stl
    role: Literal["shell", "button", "door", "window", "strap", "other"] = "shell"
    # Parts that extend beyond the product body (wrist straps, stands, lanyards) are excluded from the
    # envelope size check; everything else must fit the envelope.
    in_envelope: bool = True
    # How this part is made (defaults to enclosure.process): fdm | sla | mjf | cnc | sheet_metal | injection
    process: str | None = None
    material: str | None = None  # e.g. "6061-T6 aluminium", "PETG", "silicone (cast)"
    finish: str = ""  # e.g. "bead blast + anodise", "sanded"
    qty: int = 1
    color: str = "#3b3f46"
    description: str = ""
    decor: str | None = None  # contrasting printed/embossed detail (legends) drawn but not collision-checked
    decor_color: str = "#f2f2f2"


class Enclosure(_M):
    process: Literal["fdm", "sla", "mjf", "cnc", "sheet_metal", "injection"] = "fdm"
    wall_mm: float = 1.6
    parts: list[EnclosurePart]
    clearance_floor_mm: float = 0.2
    pair_floors_mm: dict[str, float] = Field(default_factory=dict)  # "a|b": mm


class AssemblyStep(_M):
    part: str  # "pcba" | enclosure part id | purchased id
    direction: list[float] = Field(default_factory=lambda: [0.0, 0.0, 1.0])  # travel direction into seat
    travel_mm: float = 30.0
    may_touch: list[str] = Field(default_factory=list)  # parts it may rest against when seated
    note: str = ""
    # What keeps it there once it is in (`mech.retention` checks it on the meshes). base: the first part;
    # captured: a later part blocks its way out; snap: a barb clicks behind the part it snaps into (in held_with);
    # clip/screw: a bought clip or screw (in held_with) blocks it; adhesive: a bonded ledge (PSA in held_with);
    # press_fit: a small interference with held_with; solder: soldered to a board; strap_lock: a band's latch.
    held_by: Literal["base", "captured", "snap", "clip", "screw", "adhesive", "press_fit", "solder",
                     "strap_lock"] | None = None
    held_with: list[str] = Field(default_factory=list)


class Articulation(_M):
    """A hinged group of parts (laptop lid, flip cover, folding stand). Every part is modelled CLOSED (that is the
    pose the envelope, collision and opening gates check); renders and the build film show the use pose."""
    id: str
    parts: list[str]  # scene ids that move together: enclosure part ids, purchased ids, "pcba:<id>"
    pivot_mm: list[float]  # any point on the hinge axis, world frame
    axis: list[float]  # hinge axis direction; positive open_deg rotates by the right-hand rule about it
    open_deg: float  # use pose, e.g. 110 for a laptop lid
    # The hardware that makes it a hinge: purchased torque/friction hinges (or enclosure hinge parts) sitting on the
    # axis. They stay with the base; the moving leaf is part of the lid group or screwed to it.
    hinge_parts: list[str] = Field(default_factory=list)
    note: str = ""


class CableEnd(_M):
    part: str  # scene id: "pcba", "pcba:<board id>", or a purchased part id
    connector: str  # board connector refdes (e.g. "J9") or the purchased part's connector id (e.g. "edp")
    # A board flat-cable socket: which way the ribbon's contacts face in it (top-contact socket on a board's top:
    # [0, 0, 1]; bottom-contact: [0, 0, -1]).
    contacts_face: list[float] | None = None


class Waypoint(_M):
    at_mm: list[float]  # world frame, closed pose
    follows: str = ""  # part id whose motion this point follows (a point on the lid moves with the lid)
    # A flat cable's width direction here, to model a twist (only with the cable's max_twist_deg_per_mm set).
    width_axis: list[float] | None = None


class Cable(_M):
    """A flat flex / FFC / wire harness between two connectors, routed inside the enclosure."""
    id: str
    kind: Literal["ffc", "fpc", "harness", "coax", "direct"] = "ffc"  # direct: two connectors mate (mezzanine)
    a: CableEnd
    b: CableEnd
    pins: int
    pitch_mm: float = 0.5  # 0 for harnesses
    # An adapter ribbon with a different end at b (a 22 x 0.5 mm to 15 x 1 mm camera cable): b's count and pitch.
    pins_b: int | None = None
    pitch_b_mm: float | None = None
    length_mm: float = 0.0  # the cable you buy/make; must cover the route in every pose with sane slack
    route: list[Waypoint] = Field(default_factory=list)  # between a and b; must stay inside the enclosure cavity
    width_mm: float | None = None  # default: pins * pitch + 2 (ffc/fpc), 3 mm bundle (harness/coax)
    # Smallest radius the cable may bend to. When set, the route is the cable as it really lies: every turn fits an
    # arc of at least this radius (loops modelled with enough waypoints), and the route uses the whole length.
    min_bend_radius_mm: float | None = None
    # Stiffener tape at each end of a flat cable that sits outside the socket: the route runs straight for this long
    # from each end before it may bend (a 1 mm FFC with 10 mm stiffeners and 5 mm inserted: 5 mm).
    stiff_end_mm: float = 0.0
    # A flat cable may twist about its own length at most this fast (0: no twist). Twisted spans are modelled with
    # waypoint width_axis values.
    max_twist_deg_per_mm: float = 0.0
    # Flat cable contact sides: "same" (both ends' contacts on one face; Type 1/A) or "opposite" (Type 2/B).
    contacts: Literal["same", "opposite", ""] = ""
    mpn: str = ""
    lcsc: str | None = None
    url: str | None = None
    note: str = ""

    def width(self) -> float:
        if self.width_mm:
            return self.width_mm
        return self.pins * self.pitch_mm + 2.0 if self.kind in ("ffc", "fpc") else 3.0


class View(_M):
    """How a person looks at the product. Defaults suit things held upright facing you (front face +Z, Y up).
    A laptop lying on a desk with its keyboard facing +Z and its hinge at +Y uses up [0,0,1], front [0,-1,0]."""
    up: list[float] = Field(default_factory=lambda: [0.0, 1.0, 0.0])
    front: list[float] = Field(default_factory=lambda: [0.0, 0.0, 1.0])  # camera side for the front view


class ActuatorTarget(_M):
    part: str  # "pcba" / "pcba:<board id>" (with ref) or a purchased part id
    ref: str = ""  # refdes of the switch / encoder / sensor on that board


class Actuator(_M):
    """How a case part works an electrical part: a button cap pressing a switch, a crown turning an encoder shaft, a
    magnet passing a Hall sensor, a light pipe over an LED or a window over an optical sensor."""
    id: str
    feature: str  # the fidelity.must_match feature it implements
    case_part: str  # enclosure part (or purchased part) that moves / carries the magnet / is the window
    target: ActuatorTarget
    kind: Literal["push", "rotate", "slide", "magnetic", "optical"]
    # From the target part's datasheet, in the world frame (closed pose): push/slide - the direction the element is
    # pressed/moved; rotate - its shaft axis; magnetic/optical - the axis the sensor looks along.
    element_axis: list[float]
    travel_mm: float = 0.3  # push/slide travel of the element (datasheet)
    range_mm: float = 0.0  # magnetic/optical: the largest working distance (datasheet)
    source: str = ""  # datasheet / drawing the axis and travel come from


class Requirement(_M):
    """An explicit ask from the user's prompt. These outrank part availability and convenience."""
    id: str
    text: str  # the user's ask, quoted or closely paraphrased
    how_met: str  # the concrete design choice that satisfies it (part, dimension, mechanism)
    quantity: str = ""  # the measurable target, e.g. "display diagonal >= 1.9 in", "rotary encoder"


class Decision(_M):
    question: str
    choice: str
    reason: str = ""


class Band(_M):
    """A wrist band: a module (puck) that slides into a holder frame, and a loop band closed round the wrist
    (owner feedback on smart band i6: no loop, no frame, puck not first). Checked by `integration.band`."""
    band_part: str  # enclosure part id of the band, modelled closed round a ``wrist_mm`` wrist
    holder: str = ""  # enclosure part id of the clasp frame the module slides into
    module_parts: list[str] = Field(default_factory=list)  # the puck: shells, pcba, battery... assembled first
    slide_direction: list[float] = Field(default_factory=list)  # world direction the frame slides over the puck
    closure: Literal["hook", "magnetic", "buckle", "pin"] = "hook"
    wrist_mm: float = 165.0  # wrist circumference the band is modelled at
    adjust_mm: list[float] = Field(default_factory=lambda: [140.0, 200.0])  # wrists the band closes on
    sensor_feature: str = ""  # feature id of the sensor window that must face the wrist
    charger: str = ""  # purchased part id of a slide-on charger (optional)
    charger_contacts: str = ""  # pcba refdes of the puck's charging contacts the charger mates with


class Spec(_M):
    schema_version: Literal["rea-hardware/spec/v1"] = "rea-hardware/spec/v1"
    product: Product
    inputs: dict = Field(default_factory=dict)
    envelope: Envelope
    fidelity: Fidelity
    fab: Fab = Field(default_factory=Fab)
    electrical: Electrical
    board: BoardSpec
    sub_boards: list[SubBoard] = Field(default_factory=list)
    bom: list[Part] = Field(default_factory=list)
    purchased: list[Purchased] = Field(default_factory=list)
    enclosure: Enclosure
    assembly: list[AssemblyStep]
    requirements: list[Requirement] = Field(default_factory=list)
    articulations: list[Articulation] = Field(default_factory=list)
    cables: list[Cable] = Field(default_factory=list)
    actuators: list[Actuator] = Field(default_factory=list)
    view: View = Field(default_factory=View)
    band: Band | None = None
    decisions: list[Decision] = Field(default_factory=list)

    def part_ids(self) -> set[str]:
        return ({"pcba"} | {f"pcba:{b.id}" for b in self.sub_boards} | {p.id for p in self.enclosure.parts}
                | {p.id for p in self.purchased})

    def boards(self) -> list[tuple[str, BoardSpec, int]]:
        """(board id, spec, copper layers) for the main board and every sub-board."""
        out: list[tuple[str, BoardSpec, int]] = [("main", self.board, self.fab.layers)]
        out += [(b.id, b, b.layers or self.fab.layers) for b in self.sub_boards]
        return out


def load_spec(workspace: str | Path) -> Spec:
    path = Path(workspace) / SPEC_PATH
    data = yaml.safe_load(path.read_text())
    return Spec.model_validate(data)


# Ordinary words that make poor brand filters (they appear in normal engineering text). Use the distinctive
# form instead ("acme pixel", not "pixel").
COMMON_WORDS = {
    "pixel", "pro", "max", "mini", "plus", "air", "one", "go", "band", "watch", "pad", "phone", "pocket", "boy",
    "game", "play", "station", "switch", "touch", "smart", "fit", "pulse", "beat", "core", "edge", "note", "ultra",
    "lite", "neo", "x", "s", "classic", "retro", "micro", "nano", "deck", "box", "pen", "ring", "strap", "clip",
    "sense", "active", "sport", "charge", "flex", "spark", "wave", "zero", "prime", "studio", "home", "light",
}


def semantic_problems(spec: Spec) -> list[str]:
    """Checks a schema can't express. Empty list means the spec is usable."""
    problems: list[str] = []
    env, b = spec.envelope, spec.board
    if b.width_mm > env.width_mm or b.height_mm > env.height_mm:
        problems.append(
            f"board {b.width_mm}x{b.height_mm} mm does not fit the envelope {env.width_mm}x{env.height_mm} mm"
        )
    for bid, bs, _ in spec.boards():
        for p in bs.placement:
            if not (0 <= p.x_mm <= bs.width_mm and 0 <= p.y_mm <= bs.height_mm):
                problems.append(f"[{bid}] placement {p.ref} ({p.x_mm},{p.y_mm}) is outside the board")
    ids_seen = [b.id for b in spec.sub_boards]
    if len(ids_seen) != len(set(ids_seen)):
        problems.append("sub_boards ids must be unique")
    ids = spec.part_ids()
    seen = set()
    for step in spec.assembly:
        if step.part not in ids:
            problems.append(f"assembly step part '{step.part}' is not pcba/enclosure/purchased")
        if step.part in seen:
            problems.append(f"assembly step part '{step.part}' appears twice")
        seen.add(step.part)
        for t in step.may_touch:
            if t not in ids:
                problems.append(f"assembly step {step.part}: may_touch '{t}' unknown")
        if abs(sum(c * c for c in step.direction)) < 1e-9:
            problems.append(f"assembly step {step.part}: zero direction")
    for a in spec.articulations:
        for pid in a.parts:
            if pid not in ids:
                problems.append(f"articulation {a.id}: part '{pid}' is not pcba/enclosure/purchased")
        if len(a.pivot_mm) != 3 or len(a.axis) != 3 or sum(c * c for c in a.axis) < 1e-9:
            problems.append(f"articulation {a.id}: pivot_mm and axis must be 3-vectors, axis non-zero")
        if not 0 < abs(a.open_deg) <= 270:
            problems.append(f"articulation {a.id}: open_deg must be within (0, 270]")
    purchased = {p.id: p for p in spec.purchased}
    for a in spec.articulations:
        if not a.hinge_parts:
            problems.append(f"articulation {a.id}: hinge_parts is empty - name the purchased hinges that carry it")
        for h in a.hinge_parts:
            if h not in ids:
                problems.append(f"articulation {a.id}: hinge part '{h}' is not an enclosure/purchased part")
    cids = [c.id for c in spec.cables]
    if len(cids) != len(set(cids)):
        problems.append("cable ids must be unique")
    for c in spec.cables:
        for end in (c.a, c.b):
            if end.part not in ids:
                problems.append(f"cable {c.id}: end part '{end.part}' is not pcba/purchased")
            elif end.part in purchased and end.connector not in {k.id for k in purchased[end.part].connectors}:
                problems.append(f"cable {c.id}: purchased part {end.part} has no connector '{end.connector}' "
                                f"(declare it in purchased[].connectors)")
        if c.pins < 1 or (c.length_mm <= 0 and c.kind != "direct"):
            problems.append(f"cable {c.id}: pins and length_mm must be positive")
    from . import mech as _mech

    for pp in spec.purchased:
        for k in pp.connectors:
            if len(k.at_mm) == 3 and len(pp.position_mm) == 3 and len(pp.dims_mm) == 3:
                if _mech.connector_world(pp, k)[0] is None:
                    problems.append(f"{pp.id}.{k.id} at_mm {k.at_mm} is not on the part (world point, or offset from "
                                    f"position_mm {pp.position_mm}, within its {pp.dims_mm} box)")
    up, front = spec.view.up, spec.view.front
    dot = sum(a * b for a, b in zip(up, front, strict=False))
    if len(up) != 3 or len(front) != 3 or not any(up) or not any(front) or abs(dot) > 1e-6:
        problems.append("view.up and view.front must be non-zero, perpendicular 3-vectors")
    acts = {a.feature for a in spec.actuators}
    feats = {f.id for f in spec.fidelity.must_match}
    for f in spec.fidelity.must_match:
        if f.kind in ("button", "switch") and f.implement not in ("none", "case") and f.id not in acts:
            problems.append(f"feature {f.id} ({f.name}) is a {f.kind} but no `actuators` entry says how the case part "
                            "works its switch/encoder")
        if f.kind == "sensor" and f.implement == "pcb+case" and f.id not in acts:
            problems.append(f"feature {f.id} ({f.name}) is a sensor that works through the case (a window, a magnet, a "
                            "light pipe) but no `actuators` entry (kind optical/magnetic) says where its counterpart is")
    from .actuation import axis_problem, classify

    mpn_of: dict[tuple[str, str], str] = {}
    for part in spec.bom:
        refs = part.refs if isinstance(part.refs, list) else [r.strip() for r in str(part.refs).split(",")]
        for r in refs:
            mpn_of[(getattr(part, "board", None) or "main", r)] = part.mpn or ""
    for a in spec.actuators:
        if a.target.part.startswith("pcba") and a.target.ref and len(a.element_axis) == 3:
            bid = "main" if a.target.part == "pcba" else a.target.part.split(":", 1)[1]
            mpn = mpn_of.get((bid, a.target.ref)) or mpn_of.get(("main", a.target.ref), "")
            cls = classify(mpn)
            if cls:
                import math

                n = [0.0, 0.0, 1.0]
                if bid != "main":
                    sb = next((b for b in spec.sub_boards if b.id == bid), None)
                    if sb is not None:
                        import trimesh

                        rx, ry, rz = (math.radians(v) for v in (list(sb.world_rotation_deg) + [0, 0, 0])[:3])
                        n = list(trimesh.transformations.euler_matrix(rx, ry, rz, "sxyz")[:3, 2])
                ax = a.element_axis
                L = math.sqrt(sum(c * c for c in ax)) or 1.0
                prob = axis_problem(cls, a.kind, sum(x * y for x, y in zip(ax, n, strict=True)) / L, mpn)
                if prob:
                    problems.append(f"actuator {a.id}: {prob}")
    for a in spec.actuators:
        if a.feature not in feats:
            problems.append(f"actuator {a.id}: unknown feature '{a.feature}'")
        if a.case_part not in ids:
            problems.append(f"actuator {a.id}: case_part '{a.case_part}' is not an enclosure/purchased part")
        if a.target.part not in ids:
            problems.append(f"actuator {a.id}: target part '{a.target.part}' unknown")
        if a.target.part.startswith("pcba") and not a.target.ref:
            problems.append(f"actuator {a.id}: a board target needs its refdes")
        if len(a.element_axis) != 3 or not any(a.element_axis):
            problems.append(f"actuator {a.id}: element_axis must be a non-zero 3-vector")
        if a.kind in ("magnetic", "optical") and a.range_mm <= 0:
            problems.append(f"actuator {a.id}: {a.kind} needs range_mm from the sensor datasheet")
    problems += _placement_alignment(spec)
    for f in spec.fidelity.must_match:
        # A port, button or switch nobody asked for is invented, on any face (smart band i6: a USB-C on its
        # bottom edge and a pairing button the reference does not have). LEDs may still default to rear/bottom.
        invented = f.source == "default" and f.implement != "none" and (
            f.kind in ("port", "button", "switch") or (f.kind == "led" and f.view not in ("rear", "bottom", "any")))
        if invented:
            problems.append(f"feature {f.id} ({f.name}) is not in the photos or the request (source: default): a "
                            f"{f.kind} the reference does not have is invented; copy how the reference does it "
                            "(contacts, a slide-on charger, taps read by the IMU...) or cite research for it")
    missing = ids - seen
    if missing:
        problems.append(f"parts never assembled: {sorted(missing)}")
    problems += _band_problems(spec)
    feature_ids = {f.id for f in spec.fidelity.must_match}
    for bid, bs, _ in spec.boards():
        for p in bs.placement:
            if p.feature and p.feature not in feature_ids:
                problems.append(f"[{bid}] placement {p.ref} references unknown feature {p.feature}")
    if spec.fab.layers not in (1, 2, 4, 6, 8, 10, 12):
        problems.append(f"unsupported layer count {spec.fab.layers}")
    for pp in spec.purchased:
        if len(pp.dims_mm) != 3 or len(pp.position_mm) != 3:
            problems.append(f"purchased {pp.id}: dims_mm and position_mm must be [x,y,z]")
        if not pp.dims_source:
            problems.append(f"purchased {pp.id}: dims_source (datasheet/url) is required")
    for mark in spec.fidelity.brand_marks_excluded:
        if mark.strip().lower() in COMMON_WORDS:
            problems.append(f"brand_marks_excluded entry '{mark}' is an ordinary word; list the distinctive form "
                            "(e.g. the full product or company name) so normal text does not trip brand.clean")
    slug_text = f"{spec.product.slug} {spec.product.name}".lower()
    for mark in spec.fidelity.brand_marks_excluded:
        if mark and mark.lower() in slug_text:
            problems.append(f"product name/slug contains excluded brand mark '{mark}'")
    return problems


def validate_file(workspace: str | Path) -> tuple[Spec | None, list[str]]:
    path = Path(workspace) / SPEC_PATH
    if not path.exists():
        return None, [f"{SPEC_PATH} not found"]
    try:
        spec = load_spec(workspace)
    except yaml.YAMLError as exc:
        return None, [f"YAML error: {exc}"]
    except ValidationError as exc:
        return None, [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]
    return spec, semantic_problems(spec)


def json_schema() -> dict:
    """JSON schema with every $ref inlined and no `$`-prefixed keys. Some hosted agents fail on turns whose
    tool output contains raw `$defs`/`$ref` JSON-Schema text, so this is the only form rea ever emits."""
    raw = Spec.model_json_schema()
    defs = raw.get("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {k: walk(v) for k, v in node.items() if not k.startswith("$")}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(raw)


def field_reference() -> str:
    """Plain-text field list for prompts and CLI (no JSON-schema syntax)."""
    import typing

    lines: list[str] = []

    def walk(model, prefix: str, depth: int = 0) -> None:
        for name, f in model.model_fields.items():
            ann = f.annotation
            req = "required" if f.is_required() else "optional"
            origin = typing.get_origin(ann)
            args = [a for a in typing.get_args(ann) if a is not type(None)]
            inner = args[0] if origin in (list, typing.Union) and args else ann
            if origin is typing.Union and len(args) == 1:
                inner = args[0]
            tname = getattr(ann, "__name__", None) or str(ann).replace("typing.", "")
            lines.append(f"{'  ' * depth}{prefix}{name}: {tname} ({req})")
            sub = inner if isinstance(inner, type) else None
            if typing.get_origin(inner) is list:
                la = typing.get_args(inner)
                sub = la[0] if la and isinstance(la[0], type) else None
            if sub is not None and issubclass(sub, BaseModel) and depth < 3:
                walk(sub, "", depth + 1)

    walk(Spec, "")
    return "\n".join(lines)


def _placement_alignment(spec: Spec) -> list[str]:
    """Each port/button/switch placed on a board must sit across from its feature on the product face (the depth
    into the product is free). Rear-view coordinates are mirrored (seen from behind, u runs towards -X), which is
    easy to get wrong - catch it here, before any board is routed around the wrong positions."""
    import numpy as np

    from . import mech

    out = []
    feats = {f.id: f for f in spec.fidelity.must_match}
    boards = [("main", spec.board, None)] + [(sb.id, sb, sb) for sb in spec.sub_boards]
    for bid, bs, sb in boards:
        tf = mech.board_transform(sb) if sb is not None else np.eye(4)
        for pl in bs.placement:
            f = feats.get(getattr(pl, "feature", None) or "")
            # Front/rear only: side-view feature coordinates have no unambiguous convention yet, and side controls
            # are checked from real geometry by integration.actuators / integration.ports.
            if f is None or f.center_mm is None or f.view not in ("front", "rear") or f.kind not in (
                    "port", "button", "switch", "led", "display", "sensor"):
                continue
            origin, inward = (np.asarray(v, float) for v in mech.feature_ray(spec, f, 0.0))
            world = (tf @ np.array([pl.x_mm, -pl.y_mm, 0.0, 1.0]))[:3]
            d = world - origin
            d -= (d @ inward) * inward  # ignore depth
            # Only the in-plane axis that runs along the board counts for edge parts: also drop the board normal.
            n = tf[:3, :3] @ np.array([0.0, 0, 1])
            d_along = d - (d @ n) * n if abs(float(inward @ n)) < 0.5 else d
            tol = max(getattr(pl, "tolerance_mm", 2.0) or 2.0, 0.5 * max(f.size_mm or [0, 0])) + 3.0
            off = float(np.linalg.norm(d_along))
            if off > tol:
                hint = (" (rear-view u runs towards -X: world X = origin + width - u)" if f.view == "rear" else
                        " (side-view u runs towards -Y)" if f.view in ("left", "right") else "")
                out.append(f"[{bid}] {pl.ref} is {off:.0f} mm across the face from its feature {f.id} ({f.view} view)"
                           f"{hint}: move the placement or the feature so they line up")
    return out


def _band_problems(spec: Spec) -> list[str]:
    """The band contract: parts exist, the puck is assembled first, the frame slides over it, the charger goes last."""
    b = spec.band
    if b is None:
        return []
    out = []
    ids = spec.part_ids()
    for pid in [b.band_part, b.holder, b.charger, *b.module_parts]:
        if pid and pid not in ids:
            out.append(f"band: part {pid} does not exist")
    if b.sensor_feature and b.sensor_feature not in {f.id for f in spec.fidelity.must_match}:
        out.append(f"band: sensor_feature {b.sensor_feature} is not a feature")
    if len(b.adjust_mm) != 2 or not (b.adjust_mm[0] <= b.wrist_mm <= b.adjust_mm[1]):
        out.append("band: adjust_mm must be [min, max] wrist circumference and include wrist_mm")
    order = [s.part for s in spec.assembly]
    pos = {p: i for i, p in enumerate(order)}
    last_module = max((pos[p] for p in b.module_parts if p in pos), default=-1)
    for later in (b.holder, b.band_part):
        if later and later in pos and pos[later] < last_module:
            out.append(f"band: {later} is assembled before the puck is complete; build the puck first "
                       f"({', '.join(b.module_parts)}), then the frame, then the band")
    if b.holder and b.band_part and b.holder in pos and b.band_part in pos and pos[b.band_part] < pos[b.holder]:
        out.append("band: the band is attached before the clasp frame it hangs on")
    if b.charger and b.charger in pos and pos[b.charger] != len(order) - 1:
        out.append(f"band: the charger {b.charger} slides on last (after the band is on the wrist)")
    if b.holder and len(b.slide_direction) == 3 and any(b.slide_direction):
        step = next((s for s in spec.assembly if s.part == b.holder), None)
        if step and step.direction:
            d = np.asarray(step.direction, float)
            v = np.asarray(b.slide_direction, float)
            if abs(float(d @ v)) < 0.9 * np.linalg.norm(d) * np.linalg.norm(v):
                out.append(f"band: the frame {b.holder} must slide over the puck along slide_direction {b.slide_direction}"
                           f" (its assembly direction is {step.direction})")
    elif b.holder:
        out.append("band: slide_direction (the way the frame slides over the puck) is required")
    return out
