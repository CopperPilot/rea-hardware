Owner changes for flip-phone i1 (second resume). The hinge-flex changes from the previous feedback are already in
the spec. Keep them, and the board work done since.

1. **Side-view feature coordinates are swapped (spec only).** `integration.ports` reports the SIM tray (F_SIM) and
   microSD tray (F_SD) connectors 76-98 mm behind their openings, but the connectors are where they should be.
   - Left/right view features use `center_mm: [u, v]` with u = distance down from the top edge and v = distance in
     from the front face. `size_mm` is [along the height, through the thickness].
   - The spec has them the other way round. Swap `center_mm` and `size_mm` for every left/right feature: F_VOL_UP,
     F_VOL_DOWN, F_SIM, F_SD, and any other side feature.
   - Read the swapped way, J2 is about 2 mm from the SIM opening. Check that the case openings (case generator) were
     cut where the real slots are, and move them only if they are not.
   - Do not move the boards for this.
2. **Remaining integration findings are real; fix them on the boards and the case:**
   - **Hinge connector J4:** its mouth faces -Y, into the board, not out over the top edge towards the hinge. Rotate
     or replace it so the flex leaves over the top edge, and keep the hinge-flex pin-order decision consistent.
   - **Battery and vibration-motor headers:** J5 must sit at the left edge with its mouth facing out, and J6's
     mouth must face out over the bottom edge.
   - **Flash LED:** D201 must sit behind the rear flash window, on its axis and within 4 mm. If the lid board's
     position or rotation in the spec is wrong, fix that first.

Keep everything else.
