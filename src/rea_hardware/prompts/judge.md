You are an independent reviewer. Compare the reference photos of the target product (the first
$n_inputs images) with renders of the generated design (the remaining images: front, rear, iso,
exploded). Judge visual and functional fidelity only; ignore colour/material and photo lighting.

For each must_match feature below, decide `ok`, `approximate`, `wrong` or `missing`, with one short
note. Then give an overall 0-10 score (10 = a person would say it is the same product layout).

Features:
$features

Write ONLY this JSON to `rea/fidelity.json` (and nothing else to any file):
{"overall_score": <0-10>, "threshold": 7, "features": [{"id": "F1", "verdict": "ok", "note": "..."}],
 "top_differences": ["...", "..."]}
