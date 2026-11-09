Build an Android flip phone that looks and works like the one in these photos: a clamshell with a touchscreen
inside the lid and a full physical keypad in the base. The brand in the photos must never appear on the design
(no name, logo or wordmark anywhere; the brand gate enforces this).

It must open and close like the photos: the lid swings on a real hinge from closed (screen against the keypad)
to about 160 degrees open, and the build video must show it opening and closing. Every part must be real and
assemblable by JLCPCB (the cellular module may be a consigned part).

**What it does (all decided with the owner):**
- **Android with a touchscreen.** Inner display about 3.8-4.0 inches, 480 x 800, capacitive touch, in the lid.
  No outer display (the closed lid shows the camera, flash and speaker grille, like the photos).
- **Phone, Wi-Fi, Bluetooth, GNSS.** The owner will run Android apps such as Google Pay to make UPI payments in
  India, which register by sending an SMS from the phone's own SIM: it needs LTE with the Indian bands and a SIM.
  Use a Quectel SC200E-EM smart module (Qualcomm QCM2290, Android 12; LTE-FDD B1/2/3/4/5/7/8/20/28, LTE-TDD
  B38/40/41, Wi-Fi 5, Bluetooth 5.0, GNSS), not a chip-down processor plus modem. Its symbol, footprint and pin
  table are a verified part (`rea-hw ref sc200e`); use them.
- **Cameras.** Rear 8 MP autofocus camera with an LED flash on the outside of the lid (it scans UPI QR codes),
  and a 5 MP front camera above the inner display.
- **A working keypad.** Every key in the photos is a real switch the phone reads: the 12 number keys (1-9, *, 0,
  #) with printed legends, call (green handset), end, clear, the three keys above the navigation pad (recent apps,
  home, back), the two keys on each side of the navigation pad, and the square navigation pad itself (up, down,
  left, right and its centre OK key). Volume up and down on the left side of the base. The end key is also the
  power key (long press), so it drives the module's PWRKEY as well. The keypad is backlit.
- **USB-C** on the bottom edge of the base for charging and data (USB 2.0 is enough; the module charges the
  battery itself).
- **Nano-SIM and microSD.** One nano-SIM and one microSD card, in a side card tray (a bought nano-SIM + microSD
  holder with an ejectable tray) reachable without opening the phone.
- **Audio.** An earpiece above the inner display, a loudspeaker behind the grille on the outside of the lid
  (as in the photos), a microphone at the bottom of the base, and a vibration motor.
- **Lid sensor.** A magnet in the lid and a Hall sensor in the base turn the screen off when the phone closes.
- **Battery.** An internal single-cell Li-ion pouch of about 1950 mAh (the reference's capacity), not removable,
  in the base.

**Size: stay within the reference's size.** The reference is about 122 x 60.2 x 15.4 mm closed. The owner says
this phone is already on the larger side: aim for that size. Only if real parts cannot fit may it grow, and never
by more than 15% on any axis (at most 140 x 69 x 17.7 mm closed); record any growth and the part that forced it
in `decisions`.

**Look (match the photos, without the brand):**
- Champagne-gold metal finish. The lid's outer face has a fine textured (cross-hatch) pattern with the camera
  and flash near the top centre and a speaker grille beside them; the base's back is plain and slightly rounded.
- A chrome cylindrical hinge barrel across the top of the base, with round end caps.
- The inner display sits in a glossy bezel with the earpiece slot and front camera above it.
- The keypad: metallic keys in the photo's layout and proportions, the square navigation pad in the middle, the
  call and end keys either side of the clear key, and the number keys below. Legends are readable.

**Construction (decided):**
- **Enclosure:** CNC aluminium lid and base shells (anodised champagne gold), with plastic antenna windows (an
  end cap or bands) where the antennas sit; the lid's outer face has the textured pattern.
- **Boards:** the main board in the base (the module, power, SIM/microSD, USB-C, audio, keypad scanning and the
  keypad's dome switches on its top face, or on a keypad sub-board stacked over it), and a lid board for the
  display connector, touch, both cameras, the flash, earpiece and loudspeaker. They are joined by a flexible
  printed circuit that runs through the hinge (wrapped round the hinge axis so it flexes, not folds, as the lid
  opens). Show every cable and flex in the build video.
- **Antennas:** bought flex (FPC) antennas for LTE main, LTE diversity, Wi-Fi/Bluetooth and GNSS, on plastic, away
  from the battery, the display and the metal shell, each on a U.FL coax lead or a spring contact to the board.
- **Hinge:** a bought friction hinge with detents for closed and open.

Record these as bring-up risks in `decisions`:
- Google Pay and other UPI apps check that the phone runs Google-certified Android; a one-off device built on the
  module's Android may fail those checks. The hardware has everything UPI needs (SIM, SMS, camera for QR codes);
  passing the app's checks is a software and certification task.
- The SC200E is not stocked at JLCPCB; it must be consigned (bought from a Quectel distributor and supplied).
- Antenna performance needs tuning on the built phone (matching networks are placed for it).
