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
