Owner changes for flip-phone i1 (third resume, 11 Nov). The v131 run ended with 8 failing gates (27 errors) and a
judge score of 5. Fix every one of them; keep the hinge-flex and side-view changes already in the spec, and the board
work done since.

1. **Proportions: rebalance base and lid, keep the 1950 mAh battery.**
   - The closed phone is 15.2 mm at the edge (reference 13.5 +/- 1.5 mm) and the base is about 3x the lid's thickness;
     the reference splits it about 1:1.
   - Move the display stack and the lid board into a thicker lid and thin the base, so the closed edge is at most
     15.0 mm (aim for 13.5 mm) with base and lid within 1.3:1 of each other. Keep the 1950 mAh cell.
2. **Volume keys (requirement R5, not met).** SW28 and SW29 sit on top of the main board and poke up through the
   keypad deck; the side buttons sit below the board plane and miss them. Use side-actuated (right-angle) switches
   at the left board edge, on the button axis, so the case buttons press them. Nothing may protrude through the deck.
3. **SIM and microSD: one flush ejectable tray.** Replace the open troughs on the right wall with a single flush
   pin-eject tray carrying both cards, like the reference. Pick a bought tray-type SIM + microSD connector with a
   published drawing and STEP model; cut the tray opening and the eject pinhole in the case.
4. **Mechanical collisions.**
   - Keypad keycaps are 0.06 mm from the lid inner bezel when closed; the floor is 0.2 mm.
   - The front camera flex (front_cam_fpc) passes through lid_outer_shell near [42.2, -17.8, 6.6]. Re-route it inside
     the lid, and make sure no flex clips through the rear camera, flash or speaker areas (the judge saw that in
     render-inside-under).
   - J4 sits under the recent-apps key and its flex pokes through the top key gap; J5 overlaps the messages key.
     Move them, or route their flexes so nothing shows through key gaps.
5. **Lid and display.** Close the notch in the left bezel that shows the green lid board, remove the sunken step
   above the display, and give the display a cover glass flush with the bezel.
6. **Hinge.** Close the open cutout on the left third of the hinge barrel that shows the clutch, and remove the
   tilted block below the left hinge side.
7. **Rear camera.** Add the reference's raised rounded-square bezel ring round the rear camera window.
8. **Renders.** render-inside and render-inside-under must hide the shells properly; nothing (battery, antennas,
   audio parts) may float detached from its mount.
9. **Datasheet review: fix every P0 and P1.**
   - Main: lid 1.8 V switch Q3 (inverted reset gate logic, GPIO contention, back-powering); missing I2C pull-ups on
     TP_I2C_SCL/SDA; double USB-C CC termination (drop R1/R2 or the internal Rd, not both); overcurrent,
     reverse-polarity and surge protection on J5 (VBAT) and J1 (USB VBUS).
   - Lid board: the 1.2 V camera LDO U201 is fed from the 1.8 V rail, below its 2.0 V minimum VIN; feed it from a rail
     that meets VIN and sequence the camera rails per the sensor datasheet (DOVDD, AVDD, DVDD; VCM not on the LCD
     2.8 V). Fix the R201 10R/27R BOM mismatch, its power margin, and add ESD at the flash window. Guard the
     backlight boost rail LCD_BL_A from LCD_TE on J201. Resolve the GT911 address strap vs TP_RST/TP_INT conflict.
10. **Brand marks.** `brand.clean` finds "samsung" in the board file: it comes from datasheet-link file names on the
    Samsung capacitors (e.g. SAMSUNG_CL05B224KO5NNNC...html). Keep the MPNs, but strip the maker's name from those
    fields.
11. **Film.** Fix the explode-sequence pass-throughs (base_rear_shell vs lid_outer_shell at 5.7 s, base_rear_shell vs
    cam_front at 6.3 s, ant_gnss vs lid_inner_bezel at 6.9 s) and re-render; then the judge must pass.

Keep everything else.
