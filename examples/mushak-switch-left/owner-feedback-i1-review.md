Owner changes for mushak-switch-left i1 (16 Nov). Open: 4 P1 in build/rea/review-main.json, and the look-alike judge
at 4/10 (requirement R1: the board outline is a plain rounded rectangle, but the spec's 52 x 36 mm board needs the
R12 mm bar-clearance notch so it fits the clamshell on the 22.2 mm handlebar).

1. Board outline: add the R12 mm handlebar notch per the spec, and check the board fits the 60 x 44 x 45 mm
   clamshell around the bar.
2. ILLUM_EN (J1.7): reverse-polarity and +12 V overvoltage protection for the backlight LEDs and their resistors.
3. J1: a positive-locking connector per requirement R5 (not the friction-lock JST-PH), matching the spec BOM.
4. Switch-channel clamps (D3-D7, J1.2-J1.6): clamp a +12 V harness short at the connector without back-feeding
   +5V_DIAG.
5. J1.1 (+5V_DIAG): current-limit the shunt clamps D8/D9 and add an ESD TVS.

Keep everything else.
