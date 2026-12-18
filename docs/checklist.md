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
