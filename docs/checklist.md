# Release checklist

Put a JSON array in rea/checklist.json. Set checklist_sha256 in
rea/critical.json to its SHA-256 hex digest. Keep both files under review.
The critical profile is required. Without it, the generic critical gates are
inapplicable and the release wrapper must stop. Example item:

    {"id":"01.05","title":"KiCad","criteria":"Clean ERC, parity, saved and refilled DRC","evidence":"Full reports","stage":"design"}

Use stage design before prototype release, approval for prototype authorization
after the design verdict, and physical for evidence obtained on hardware.
board.prototype defers the last two stages. board.critical requires all three.
The reports include metrics.checklist.inputs_sha256 and item states.

For each item save a review in rea/reviews/ID.md describing measurements,
applicable limits, artifacts with hashes and the reviewer conclusion. Write
rea/reviews/ID.json with id, inputs_sha256, reviewer, date (YYYY-MM-DD),
accepted (boolean) and sha256 of that Markdown file. Keep raw supporting
files under rea/evidence. Reviews are attestations, not digital signatures.
The input digest covers named files and contents in hardware, rea and fab
except review records, locks and local KiCad view settings. Changes to external
documents, environments or firmware require refreshing pinned references.
A historical fab directory must never be used for ordering. Identify actual
candidate exports by hash and require a separate fab.package comparison.

A review cannot override existing automatic checks. Prototype readiness does
not grant permission to place an order.

## Cold startup

An optional startup object in rea/critical.json runs in both board gates.
Use an explicit map of physical pins to PCB net names and a list of time
relations. This example keeps an enable dependency separate from the order
the radio requires.

```json
{
  "pins": {"R1.1":"IO", "U1.5":"BAT", "U2.1":"BAT", "U2.2":"IO"},
  "relations": [
    {"id":"enable","role":"dependency","before":"R1.1@rise","after":"U1.5@rise",
     "min_ns":0,"strict_min":true,"source":"Cold, discharged buck enabled from IO"},
    {"id":"radio","role":"requirement","before":"U2.1@rise","after":"U2.2@rise",
     "min_ns":0,"source":"Example radio power-up order"}
  ]
}
```

Check metrics.startup for pin mismatches, a conflicting cycle if found, and
individual bounds with their contributing relation IDs. Use exact PCB net
names, including hierarchical prefixes. At most 128 named events per
profile bound the cubic graph calculation. Events on one net with the same
suffix share a time under the lumped assumption. Different suffixes remain
independent. Define thresholds, compound events, applicability and unit
conversions in the accompanying review.

Each bound applies to after minus before. Use nonnegative integer ns.
Specify min_ns, max_ns or both. A strict minimum of zero requires positive
elapsed time without choosing an arbitrary delay. Dependencies describe
the stated circuit or observed behavior. Only these can imply a requirement.
Unproven and contradicted requirements fail. Recommendations are reported
as information. A set of individually possible requirements can jointly be
impossible. Inspect the cycle and test alternatives on the real pins.

Source strings document assumptions. Verify component values, discharge,
prebias, threshold crossings, clock counts, local rail drops, actual waveforms
and firmware separately. A shared node does not prove any ramp rate.

## Saved reference copper

A board may specify filled_reference in rea/critical.json. For example,
this four-layer design screens all declared group nets plus its RF feed.

```json
{
  "layers": {"F.Cu":"In1.Cu", "B.Cu":"In2.Cu"},
  "net":"GND",
  "extra_nets":["RF_LINE"],
  "via_exit_mm":0.3,
  "max_gap_mm":0.5
}
```

Select the reference net and a layer for every signal layer that the board
uses for these nets. Both gates stop on a missing fill, missing critical net
route or unmapped layer. Save and verify a fresh refill independently.
The profile uses project limits in mm. The example values are engineering
screens, without vendor authority. Derive them from the local escape,
plane clearances and permitted discontinuities. Never use an oversized
via exit to waive a real split.

Inspect metrics.filled_reference. The total projected centerline length
outside the named fill includes antipads. The second measure removes only
the stated radius around same-net vias that span both layers. Contiguous
gaps are joined through track vertices, then the longest run is compared
with max_gap_mm. Locations identify where to inspect. The check treats
routed arcs as the board reader's chords, uses unique linework, and skips
explicit islands. It cannot prove that copper is grounded or decide where
return current flows. Check connectivity, nearby reference conductors,
intervening layers, plane changes, stitching, coupling and field behavior
independently. A project using a power plane must validate its return path
and bypass network even if a more distant ground layer covers the trace.

## Saved copper DC voltage drop

Both board gates run `dc_drop` when the design declares it in `rea/critical.json`. Use a named case with balanced **amperes per physical pin** on each rail. A positive value draws current and a negative value injects it. Include the return current and any conversion between voltage domains. An explicit group of equipotential lands can model contacts joined by an ideal plug. The copper paths between them must already exist on the board.

```json
{
  "rails": {
    "+3V3": {"pitch_mm": 0.15},
    "GND": {"pitch_mm": 0.4}
  },
  "cases": [{
    "name": "Radio TX",
    "role": "required",
    "copper_C": 85,
    "wall_um": 20,
    "currents_A": {
      "+3V3": {"L1.2": -0.32, "U1.1": 0.32},
      "GND": {"U1.2": -0.32, "U2.3": 0.32}
    },
    "budgets": [{
      "name": "Supply and return",
      "available_mV": 60,
      "fixed_mV": 5,
      "path": {"+3V3": ["R1.1", "U1.1"], "GND": ["U1.2", "R2.2"]}
    }]
  }]
}
```

Every pair of pins measures the signed drop from the first pin to the second. The example includes remote feedback at R1 and R2. The solver subtracts the path sum and any separately calculated fixed losses from the available budget. Zero or negative margin fails a required case. A sensitivity case records that result for investigation. A bad model input fails either case. Use finer pitches until the variation in results is small compared with the margin. The pitch controls boundary segmentation and subdivision of wide sheets, with finer features preserved.

The mesh combines traces, pad shapes, annuli and the selected net's **saved** fill polygons per layer. Linear triangles solve in-plane conduction. Each barrel connects successive copper midplanes using nominal drill perimeter times assumed wall thickness. Circular SMD contacts have half the radius of the largest centered disk fitting the land. Overlapping contact regions are ideal conductors. Through-hole contacts start at the upper copper layer. Slots assume the long axis of the pad. Repeated pin numbers and unsupported geometry require review. Keep the separate saved/refill and open-circuit checks.

The calculation assumes isothermal bulk copper, 1.7241 × 10⁻⁵ Ω mm at 20 °C and a 0.00393/°C temperature coefficient, per [NBS copper wire tables](https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular31e4.pdf#page=17). It reports pad potentials relative to the reference, layer and barrel losses and peak modeled barrel current. It checks current residual and power balance. Include real plating and finished copper thickness, load sharing, fabricator tolerances, regulator corners, connector, solder and device losses in design review. This steady-state screen cannot establish junction temperature, inrush, switching stability, transient PDN response or supply sequencing.

## Reference planes and local power pours

When KiCad declares power layers, use the nearest declared plane on each side of an internal signal layer for the nominal stripline model. Keep a missing designated plane visible to coverage checks. If one side has no designated plane, the existing zone search on that side still applies. Outer microstrips use the adjacent copper layer. This stops a small patch on another signal layer from changing the propagation speed assigned to an entire layer.

A local patch can still affect impedance and coupling where it approaches a trace. Set `filled_reference.local_pours` to an object with positive `coplanar_widths` and `adjacent_mm` to check every selected trace against the saved local pours on non-power layers. Choose limits for the design. Both fields measure projected clearance from the trace edge. The first is in trace widths and the second in millimetres on the immediately adjacent layer. A negative projected clearance means that the trace projection overlaps the fill. Different layers have dielectric separation. A violation requires engineering review and cannot be read as a short. The report gives the worst location for each signal and pour net and layer combination. Keep the actual reference coverage, power drop, fill connectivity and electrical validation checks separate.

## Capacitor connections on mixed routing

For boards with explicit KiCad power layer roles, the release check follows a capacitor land to a same-net via through copper inside the 0.7 mm search disk. For a power plane, that via must overlap the freshly refilled plane copper within its span. A signal-layer pour alone cannot establish this contact. For a routed rail with no dedicated plane, the via must also reach a different contact on another layer via copper. The gate records the entry coordinates, distance and the exit layer for routed feeds. Legacy boards without layer roles keep the existing filled-zone and proximity checks.

The 0.7 mm radius is an engineering screen. A continuous feed to a second contact alone cannot establish inductance or rail impedance. Check the complete KiCad net, the electrical path to the load, the return path, capacitance under bias and transient performance independently.

### Resistor-programmed load switches

Use `protection` in the critical board profile when an input eFuse or port
switch governs available current. Declare input and load connector contacts
and sourcing identities, ordered switch chains, the output voltage floor
and minimum currents on each additional load. Key the paths by the budget
names in `dc_drop`. Include input and return currents at the same contacts.
Each rail must have a single source. A port budget includes the complete
return to the input connector. Its fixed loss in mV must equal the sum of
each switch current in A times its own resistance in mΩ.

Define `gain_A`, `exponent` and `domain_kohm` for each fitted switch. The
law is gain × (resistance in kΩ) raised to the negative exponent. Use the
controller data at the relevant voltage and temperature. Apply independent
resistor tolerance and TCR to both endpoints before applying the device
error fraction. Supply evidenced limits or label assumed bounds in
`assumptions`. Declare an upper protection ceiling when the port has one.
A separate supply model may be more conservative than the input device.
It must cover all declared output currents. The gate assumes no quiescent
current difference between switch terminals. Account for this in the
allocation or use a different model for converters and shared feeds.

Review `metrics.protection` for current headroom, the minimum voltage at
the input connector and the equivalent extra series resistance at the
solved current. These are fixed-current estimates. Re-solve the load line
for constant-power loads and include cable, contacts, transient input,
inrush, fault response, reverse current, temperatures and droop. ILIM length
sums all segments on the isolated setting net. Bound its vias independently.
Local bypass distance is between pad centers on the same side. Verify the
actual path, ground loop and biased capacitance separately. A nominal
capacitance screen alone cannot establish transient performance.
