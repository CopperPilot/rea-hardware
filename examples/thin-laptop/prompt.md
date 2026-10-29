Build a thin laptop like the one in these photos: aluminum chassis, clean keyboard, thin display, big
trackpad, similar dimensions. Use a Raspberry Pi Compute Module 5 as the brain; our main PCB is a small
carrier board that handles the module, keyboard, trackpad, USB-C charging and data, speakers, mic,
headphone jack, a lid sensor and a webcam above the display. Ports: 2 USB-C on the left, 1 headphone jack on
the right. Focus on battery life (standard LiPo packs fill the rest of the body). Daughter boards connect to
the main board with ribbon cables. Every part must be real and assemblable by JLCPCB.

It must open and close like a laptop: the lid carries the display and webcam on real torque hinges, and the
build video must show it opening and closing. Show every ribbon cable and how it connects: display to the main
board through the hinge, keyboard and trackpad to the main board, daughter boards to the main board, and the
battery. The USB-C ports and headphone jack must be visible on the edges.

Decisions already made:
- Keyboard: a bought laptop keyboard module (scissor switches, printed legends, FPC tail into the carrier
  board). Specify it in detail from a dimensioned drawing (outline, key layout, mounting tabs, tail position,
  pin count and pitch) so the assembly and collision checks are real. Every key's legend must be readable.
- Hinge: a pair of bought laptop torque hinges.
- Battery: standard LiPo packs with their wire lead into a board connector (no ribbon needed there).
- USB-C: the front-left port is the charging port (USB-C PD sink, about 45-65 W, using one integrated PD charger
  chip with its reference design) and also carries data; the second left port is data plus 5 V out for
  accessories. Both look identical on the edge.

Owner feedback on run i11:
- **Battery.** Fill the base with battery the way the reference's teardown does. Use several flat Li-Po cells in
  parallel around and under the trackpad; empty floor is wasted runtime.
- **CM5 flashing port.** Put it on test or pogo pads, or behind a service opening. Never a USB-C buried inside the
  case.
- **CM5 model.** Use the real module model from `rea-hw ref cm5`.
- **Cables.** The display and camera cables run inside the lid, behind the bezel, never along its outside edge.
