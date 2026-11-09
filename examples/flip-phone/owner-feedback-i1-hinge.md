Owner changes for flip-phone i1 (resumed). The lid board's design review has two P0s that need both boards and the
hinge flex to change together, which the lid-board agent alone could not do. Amend the spec (the hinge_fpc cable,
the main board's and the lid board's blocks), then bring both boards in line.

1. **Hinge flex pin order (P0).** Main J4 and lid J201 are both the same 40-pin 0.5 mm bottom-contact connector with
   identical pin assignments. A straight flex that is not flipped then lands pin 1 on pin 40.
   - Decide how the flex runs between the two connectors: contact side at each end, and whether it twists or folds.
   - Choose the contact side of each connector (top or bottom) and the pin order so that every conductor meets the
     same signal at both ends.
   - Write that decision in `decisions` and in the hinge_fpc cable note: which connector is top contact and which
     is bottom contact, and whether pins run 1-to-1 or 1-to-40.
   - `board.cable_pinout` checks it; the physical flex must agree with it.
2. **Interrupts reach the module directly (P0).** The touch controller's interrupt (/TP_INT) must have its own flex
   conductor to the SC200E's TP_INT pin (30), and the display's tearing-effect line (/LCD_TE) to its LCD_TE pin (50).
   - If the lid's I/O expander keeps an interrupt output, give it its own module GPIO; otherwise leave it unused and
     say so.
   - If 40 conductors are not enough for this and for item 3, move both ends to a larger 0.5 mm FPC connector (45 or
     50 pins) that is in stock at JLCPCB, and update the cable's pin count.
3. **Hinge flex power and returns (P1).** VBAT for the lid is the camera LDOs, the LCD/AF LDO and the flash LED, up
   to about 0.4 A peak. Carry it on at least three conductors, with ground returns spread through the flex: next to
   the power pins, and between the DSI pairs, the camera clocks and the I2C.
4. **Lid board power-on state (P1).**
   - /LCD_RST and /TP_RST must hold a defined level from power-up until software drives them: pull resistors, or
     drive them from module GPIOs.
   - Follow the GT911 datasheet's power-on sequence for its I2C address strap on TP_INT/TP_RST.
5. **Lid LDO enables (P1).** The camera core LDO (U201) and the LCD/AF LDO (U202) are switched by module GPIOs (or
   the expander), not tied to the always-on 1.8 V rail. That way the camera's power-up order can be met and the LDOs
   are off when the lid is idle.
6. **Speaker lines (P1).** Remove the shunt capacitance after the ferrite beads on /SPK_P and /SPK_N (or follow the
   NS4150B datasheet's recommended EMI filter values), so the filterless Class-D output does not drive about 1 nF.
7. **Camera clocks (P1).** Add a 22-33 ohm series damping resistor at the SC200E end of /CAM0_MCLK and /CAM1_MCLK, and
   keep the two clocks apart, with ground between them, on both boards and in the flex.

Keep everything else: the size, the parts that already pass, and the placements and routes these changes do not
touch.
