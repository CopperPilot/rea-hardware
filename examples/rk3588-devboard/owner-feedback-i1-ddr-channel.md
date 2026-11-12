Owner changes for rk3588-devboard i1 (12 Nov). The thinner stackup is in and DRC passes; what fails is DDR length
matching (136 findings: byte lanes spread 11-16 mm against 1.5 mm, DQS P/N up to 60 ps), plus 4 P0 and 4 P1 from the
datasheet review and the look-alike judge (5/10).

1. **Make room for length tuning.** Each LPDDR4X sits about 2.3 mm from the SoC's ball field (about 3.9 mm ball to
   ball), and the DDR nets run almost entirely inside the ball fields, so there is nowhere to add serpentines. Move
   each DRAM about 4 mm further from the SoC, opening a tuning channel of about 6 mm between the packages, keeping
   each DRAM's orientation and its decoupling with it. Check the move against the case, the heatsink, the connectors
   and the board contract (`board.placement`); if a contract position has to change, record it in
   `rea/spec_changes.yaml` with the reason.
2. **Re-route the DDR lanes through the channel**, keeping the rules that already pass:
   - impedance (the HS_* net classes from the stackup);
   - a solid reference plane under every DDR run;
   - at most 2 vias per net;
   - each byte lane on as few layers as possible.
3. **Match lengths:** the `length-tune` skill in `.copperpilot/skills/` adds serpentines in that channel from the
   gates' own targets (DQ/DM to their DQS within 16 ps, CA/CS/CKE to CK within 16 ps, DQS and CK P/N within 1 ps)
   and reports what still needs room. Finish what it leaves.
4. **Datasheet review:** fix the 4 P0 and 4 P1 in `build/rea/review-main.json`.
5. **Look:** the USB 3.0 port insert should be blue, like the reference; the judge flagged it.

Keep everything else.
