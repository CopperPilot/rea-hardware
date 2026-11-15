Owner changes for flip-phone i1 (13 Nov, fourth resume). The last run applied most of the third list: proportions,
card tray, collisions, lid and hinge. Three items from that list are still open after two runs. These are about
making each of them concrete:

1. **Volume keys (R5 still not met; the judge failed it twice).**
   - **What the judge sees:** SW28/SW29 (Alps SKRTLAE010, side-push) sit on top of the main board at the left edge,
     and their bodies poke up through the keypad deck. The case's volume buttons sit below the board plane, so they
     never touch the plungers. The switch is the right kind; the case and the switch do not meet.
   - **Read the geometry, don't assume it:** from the switch's datasheet drawing and its 3D model (placed as in
     hardware/), take the plunger axis height above the board top and the plunger tip position at the board edge.
   - **The fix:**
     - Each case button's axis sits at exactly that height, with the button's inner end touching the plunger tip
       (about 0.1-0.2 mm of pre-travel, no gap).
     - The button travels in a guide in the left wall.
     - The keypad deck gets a pocket over the switch bodies (at least 0.3 mm clear all round), so nothing shows
       through it.
     - If the deck is too thin over the switch, lower the switch: a lower-profile side-push part with a published
       drawing and STEP model, or the board edge notched for a mid-mount.
   - **Check:** `render-actuators` must show each button cap touching its switch's plunger, and `render-front` must
     show no switch body above the deck.
2. **Film explode pass-throughs (asked for last time, still there):** base_rear_shell vs lid_outer_shell at 5.7 s,
   base_rear_shell vs cam_front at 6.3 s, and ant_gnss vs lid_inner_bezel at 6.9 s.
   - Fix the explode order, directions and offsets so that no part passes through another at any frame.
   - Parts move along their own assembly axis: the lid shells move apart from each other before the base shell
     moves, and the antenna leaves before the bezel closes.
   - Then re-render and check `film.motion`.
3. **Datasheet review:** fix every open P0 and P1. Main board: 3 P0, 4 P1. Lid board: 0 P0, 5 P1. The findings are in
   `build/rea/review-main.json` and `build/rea/review-lid_board.json`.
4. **`board.high_speed`:** fix what the gate lists. The `length-tune` skill in `.copperpilot/skills/` can match
   pair skew and group lengths.
5. **README:** regenerate it from this run's gates; it still shows an older run's table.

Keep everything else.
