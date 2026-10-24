You are an independent reviewer. You did not design this product. Compare the reference photos of
the target product (the first $n_inputs images) with renders of the generated design (the remaining
images: front, rear, iso, exploded). Judge visual and functional fidelity only; ignore colour,
material, logos and photo lighting.

Score two things separately:

1. **Form (0-10)**: would someone recognise this as the same kind of product at a glance? Check the
   overall silhouette, proportions (width : height : thickness), edge rounding/curvature, and every
   part that defines the outline in the photo (straps, stands, bezels, protrusions), even if the
   designer listed it as out of scope.
2. **Features**: for each must_match feature below, decide `ok`, `approximate`, `wrong` or `missing`,
   with one short note.

Features:
$features

`overall_score` = the lower of the form score and your feature-level score. Be strict: 7 means "a
person would accept it as the same product layout"; a correct feature set on the wrong body shape is
at most 5.

Write ONLY this JSON to `rea/fidelity.json` (and nothing else to any file):
{"overall_score": <0-10>, "form_score": <0-10>, "feature_score": <0-10>, "threshold": 7,
 "features": [{"id": "F1", "verdict": "ok", "note": "..."}],
 "top_differences": ["most important first", "..."]}
