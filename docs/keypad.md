# Keys, and a pad of keys and knobs

OptiScan can be worked from the keyboard, or from a small pad of keys and knobs that sends keys as a keyboard does. The program
needs no driver or plugin for such a pad. Every key is listed and changed in Settings › Keys: click the key of an action, then
press the new one, on the keyboard or on the pad. On Windows and Linux ⌥ is Alt.

## The keys the program comes with

| In every window | Key |
| --- | --- |
| Scan, Cut, Edit, Dust, Export | ⌥1 to ⌥5 |
| Next window, window before | ⌥Page Down, ⌥Page Up |
| Connect, Preview, Scan the ticked frames | ⌥C, ⌥P, ⌥S |
| Stop (the holder stays inside), Eject | ⌥. , ⌥E |
| Previous and next frame | ← → , in Edit Page Up, Page Down |
| Tick the frame, for the scan or for the export | ⌥X |
| Move the picture (in Edit with the mouse) | ⌥← ⌥→ ⌥↑ ⌥↓ |
| Closer, further away, whole, 100 % | ⌥= ⌥- ⌥0 ⌥Z |

| In Scan | Key |
| --- | --- |
| Exposure of the frame, longer and shorter by 0.1 | ⌥] ⌥[ |
| OptiScan of the frame | ⌥O |

| In Edit | More | Less |
| --- | --- | --- |
| Brightness | ↑ | ↓ |
| Contrast | → | ← |
| Highlights | ⌥↑ | ⌥↓ |
| Shadows | ⌥→ | ⌥← |
| Saturation | Y | H |
| Red, green, blue, by the chosen step | Q, W, E | A, S, D |

| In Edit | Key |
| --- | --- |
| Step 20, 10, 5, 2.5 | 1, 2, 3, 4 |

- In Scan the arrow keys alone move along the film; Page Up and Page Down go from frame to frame. An arrow given to an action in
  the settings by hand goes before this. In Dust the plain keys are the tools of that window.
- Preview and Scan only begin a pass. Pressed again during it they do nothing, so a double press does not end a scan; Stop has its own key.
  Preview, Scan or Stop pressed in another window works too, and you stay there.
- Scan does not ask again: it scans the ticked frames with the settings the Scan window has.
- Export the ticked frames, and Dust: repair this frame, have no key at first.
- An OpticFilm 8200i or 8300i has no Eject; Preview and Scan take the frame that stands in the scanner.

## Which pad

Any pad that presents itself as a USB or Bluetooth keyboard works. A knob is best set to a pair of keys, one for each direction. These
have open firmware (QMK), in its repository as of December 2026; none has been tried with OptiScan:

| Pad | Keys and knobs | Notes |
| --- | --- | --- |
| [Adafruit MacroPad RP2040](https://www.adafruit.com/product/5128) | 12 keys, 1 knob, a small screen | Its board files are [public](https://github.com/adafruit/Adafruit-MacroPad-RP2040-PCB) too. Keys are set in VIA or in CircuitPython |
| [Keebio BDN9](https://keeb.io/products/bdn9-rev-3-pcb-3x3-9-key-macropad-rotary-encoder-and-rgb) | 9 places, up to 3 of them knobs | A kit to solder. Keys are set in VIA |
| DOIO KB16 | 16 keys, 3 knobs | Sold assembled. The firmware is open, the board is not known to be. Keys are set in VIA |
| [ANAVI Macro Pad 10](https://github.com/AnaviTechnology/anavi-macro-pad-10) | 9 keys, 1 knob | An open board |

[VIA](https://usevia.app) sets the keys of a pad in the browser (Chrome or Edge) and keeps them in the pad.

## A layout to begin with

For 12 keys and a knob. In VIA a key with ⌥ is entered under Special › Any, as below.

| | | |
| --- | --- | --- |
| Scan window `LALT(KC_1)` | Edit window `LALT(KC_3)` | Export window `LALT(KC_5)` |
| Preview `LALT(KC_P)` | Scan `LALT(KC_S)` | Stop `LALT(KC_DOT)` |
| Tick the frame `LALT(KC_X)` | Whole picture `LALT(KC_0)` | 100 % `LALT(KC_Z)` |
| Without corrections `KC_BSLS` | Move left `LALT(KC_LEFT)` | Move right `LALT(KC_RGHT)` |

The knob: previous and next frame (`KC_LEFT`, `KC_RGHT`). In Scan the plain arrows move the film and in Edit they are the contrast: give Previous and Next frame F13 and F14 in
Settings › Keys and the knob the same (`KC_F13`, `KC_F14`), and it turns the frames in every window. With more knobs: brightness
(`KC_DOWN`, `KC_UP`) and closer or further away (`LALT(KC_MINS)`, `LALT(KC_EQL)`).

F13 to F20 are good keys for a pad, as nothing else uses them. A Mac does not know F21 to F24.
