"""What the scanner tester knows: Plustek's film scanners and two of Pacific Image by USB id and what is known of each, the scanning programs it
can record, and the checks of a test. Data and texts only; nothing here touches the Mac or the scanner. Where each
model's line comes from: tools/tester/README.md, "The models"."""

from __future__ import annotations

from typing import NamedTuple

VENDOR_ID = 0x07B3                    # Plustek
SQ, GENESYS = 0x2770, 0x05E3          # the ids Pacific Image's scanners go by

# How much is known of a model, from least to most.
NOTHING, PARTLY, SCANS, OURS = "nothing", "partly", "scans", "ours"
LEVELS = {NOTHING: "Not studied yet", PARTLY: "Partly studied", SCANS: "An open driver scans with it", OURS: "OptiScan drives it"}


class Model(NamedTuple):
    name: str
    infrared: bool | None           # None: not known, the person is asked to look
    chip: str = ""                  # "" where nobody has published it
    level: str = NOTHING
    known: str = ""                 # what is known, in a sentence
    loader: bool = False            # the scanner pulls the strip holder in by itself (135, 135i)
    medium: bool = False            # takes 120 film (120, 120 Pro)
    top: int = 7200                 # the highest resolution its programs offer, dpi
    names: tuple = ()               # what may be written on it, where one id is sold under several names
    wanted: bool = False            # its recordings are wanted most
    vendor: int = VENDOR_ID
    programs: tuple = ("QuickScan Plus", "VueScan")   # the kinds of program that drive it
    windows_only: bool = False      # no program for it runs on a Mac of today
    strip: bool = False             # the scanner pulls the bare film in by itself; there is no holder


_SANE = "SANE has register tables for it."
MODELS = {
    0x0807: Model("OpticFilm 7200", False, "GL842", SCANS, _SANE),
    0x0C04: Model("OpticFilm 7200i", True, "GL843", SCANS, _SANE),
    0x0C07: Model("OpticFilm 7200 (v2)", False, "GL843", SCANS, _SANE),
    0x0C12: Model("OpticFilm 7300", False, "GL843", SCANS, _SANE),
    0x0C13: Model("OpticFilm 7500i", True, "GL843", SCANS, _SANE),
    0x0C3A: Model("OpticFilm 7400", False, "GL843 or GL845", SCANS, "Two versions under one USB id. " + _SANE),
    0x0C3B: Model("OpticFilm 7600i", True, "GL843 or GL845", SCANS, "Two versions under one USB id; pyopticfilm scans with both."),
    0x130C: Model("OpticFilm 8100", False, "GL845", SCANS, "SANE and pyopticfilm scan with it."),
    0x130D: Model("OpticFilm 8200i", True, "GL845", SCANS, "SANE and pyopticfilm scan with it.", names=("OpticFilm 8200i SE", "OpticFilm 8200i Ai")),
    0x1406: Model("OpticFilm 120", True, "", PARTLY, "Only Plustek's settings file has been seen; no recording.", medium=True, top=5300, wanted=True),
    0x1422: Model("OpticFilm 135", False, "GL126", OURS, "Fully recorded and driven by OptiScan.", loader=True),
    0x1436: Model("OpticFilm 135i", True, "GL128", SCANS, "pyopticfilm scans with it; a recording of Plustek's own program with infrared is missing.", loader=True, wanted=True),
    0x181F: Model("OpticFilm 8300i", True, "GL128", SCANS, "pyopticfilm scans with the SE; no recording is known to come from an Ai. OptiScan's own driver has scanned with one owner's SE.",
                  names=("OpticFilm 8300i Ai", "OpticFilm 8300i SE"), wanted=True),
    0x1820: Model("Film scanner 1820", True, "", PARTLY, "Only a settings file of Plustek's, close to the 8300i's; its name is not known.", wanted=True),
    0x1824: Model("OpticFilm 8100 (V2)", False, "GL128", SCANS, "pyopticfilm scans with it."),
    0x1825: Model("OpticFilm 8200i (new)", True, "GL128", SCANS, "pyopticfilm scans with it; SANE without infrared. OptiScan's own driver has scanned with it on two owners' scanners.",
                  names=("OpticFilm 8200i SE", "OpticFilm 8200i Ai"), wanted=True),
    0x182F: Model("OpticFilm 9000i Ai", True, "", PARTLY, "Plustek's settings file is almost the 8300i's; no recording.", wanted=True),
    0x1B00: Model("OpticFilm 120 Pro", True, "", NOTHING, "Only its USB id is known. On a Mac use Plustek's own program: VueScan does not support it there.", medium=True, top=5300, wanted=True),
    # Pacific Image. The product ids are no Plustek scanner's, so that the product alone goes on naming a model (`ours`).
    0x0119: Model("PrimeFilm 1800 AFL", False, "SQ Scan08", PARTLY, "Also sold as MediaX SilverScan 1800AFL. Its commands have been described by others; no whole recording is published. It is tested on Windows only.",
                  top=1800, wanted=True, vendor=SQ, programs=("CyberView X", "VueScan"), windows_only=True, strip=True),
    0x0121: Model("PrimeFilm 1800 AFL (id 05e3:0121)", False, "", NOTHING, "One source gives a PrimeFilm 1800 AFL this id; nobody has shown such a scanner. It is tested on Windows only.",
                  top=1800, vendor=GENESYS, programs=("CyberView X", "VueScan"), windows_only=True, strip=True),
    0x0144: Model("Reflecta RPS 10M", True, "", SCANS, "Made by Pacific Image, who sell it as PrimeFilm XAs; the Reflecta RPS 10S has the same USB id. SANE's pieusb has scanned with one owner's; no recording of its own program is published.",
                  top=10000, names=("Reflecta RPS 10M", "Pacific Image PrimeFilm XAs", "Reflecta RPS 10S"), wanted=True, vendor=GENESYS, programs=("CyberView X", "VueScan"), strip=True),
}
# One id, two machines: the version number of the USB device tells them apart (SANE, pyopticfilm).
VERSIONS = {(0x0C3A, 0x0400): ("v1", "GL843"), (0x0C3A, 0x0605): ("v2", "GL845"),
            (0x0C3B, 0x0400): ("v1", "GL843"), (0x0C3B, 0x0605): ("v2", "GL845")}
# Plustek's office scanners in the same settings files: they feed or lie on paper, this test does not fit them.
PAPER = {0x1301, 0x131C, 0x131E, 0x1320, 0x140E, 0x141F, 0x1426, 0x143D, 0x1443, 0x1801, 0x1802, 0x181B, 0x1823, 0x1826}


def vendor_of(product: int) -> int:
    known = MODELS.get(product)
    return known.vendor if known else VENDOR_ID


def ours(vendor: int, product: int) -> bool:
    """Whether a device on USB is one the tester looks at: any of Plustek's, and of other makers those of the list."""
    return vendor == vendor_of(product)


def model(product: int, version: int = 0) -> Model:
    known = MODELS.get(product)
    if not known:
        return Model(f"Plustek scanner {product:04x}", None, known="Not in our list.", wanted=product not in PAPER)
    if (product, version) in VERSIONS:
        tag, chip = VERSIONS[product, version]
        return known._replace(name=f"{known.name} ({tag})", chip=chip)
    return known


def catalogue() -> list[dict]:
    """Every film scanner of the list, the wanted ones first."""
    rows = [{"product": p, "name": m.name, "names": list(m.names), "chip": m.chip, "level": LEVELS[m.level], "known": m.known,
             "wanted": m.wanted, "infrared": m.infrared} for p, m in MODELS.items()]
    return sorted(rows, key=lambda r: (not r["wanted"], r["name"]))


# Names an application starts with -> what it is called in the steps.
PROGRAMS = {"QuickScan Plus": "QuickScan Plus", "SilverFast": "SilverFast", "VueScan": "VueScan",
            "CyberView": "CyberView X", "PfsLoader": "CyberView X"}   # CyberView X runs as PfsLoader.exe
# Known, so that it is noticed when it is open, but never offered, copied or recorded: after a recording of its copy on a Mac an
# owner's installed SilverFast 9 showed a licence error (2026-12-17; the author's decision: hands off it on every system).
NOT_OFFERED = {"SilverFast"}


def program_kind(app_name: str) -> str | None:
    return next((kind for start, kind in PROGRAMS.items() if app_name.lower().startswith(start.lower())), None)


class Step(NamedTuple):
    id: str
    title: str
    kind: str                   # scanner, program, checks, cycle, record, pack
    why: str
    todo: tuple = ()
    needs_image: bool = False   # a recording without image data does not count
    usual: bool = True          # ticked in the choice of checks from the start
    infrared: bool | None = None   # whether the recording must hold an infrared scan; None: the tester cannot tell
    hint: str = ""              # what to try when it does not
    commands: tuple = ()        # kind "drive": the commands of OptiScan's own driver, in order (tools/tester/drive.py)
    least: int = 5_000_000      # bytes of image data below which a recording with `needs_image` is no scan
    rounds: int = 1             # kind "drive": how often the commands are gone through


# OptiScan's own driver as the "program" of a test: nothing is recorded, the driver's commands are tried one at a time
OWN = "OptiScan driver"
OWN_PROGRAM = {"path": "optiscan:driver", "name": "OptiScan's own driver (trial)", "kind": OWN, "version": ""}
DRIVEN = {0x1436, 0x1825, 0x181F}   # the models it has commands for that still have to be tried on a scanner


_WATCH = "If the scanner grinds or knocks, or the motor does not stop, switch it off with its button."
_HOLDER = "Put the holder with a colour negative into the scanner, a frame with a picture in place."
_START = "Press Read the state. If Start the scanner is highlighted then, press it; nothing moves."
_QUIET = "Press {} and do not touch the holder until it is done."


def _trials_8200i() -> list[Step]:
    """The 8200i: the holder is pushed by hand, a carriage moves inside. First what has run on two owners' scanners, from
    reading to a whole scan, then what has run on one, last what never has."""
    ran = "It has gone through on two 8200i: skip it if yours has done it. "
    once = "It has gone through on one 8200i: skip it if that was yours. "
    return [
        Step("state", "Read the scanner's state", "drive", "Reads a few registers and writes nothing: it tells where the scanner stands.",
             ("Do not open VueScan.", "Press Read the state."), commands=("stage",)),
        Step("preview", "Scan a preview", "drive", ran + "The first move of the carriage: to its reference, over the frame at 600 dpi and back. It sounds like a preview of VueScan.",
             (_HOLDER, _START, _QUIET.format("Scan a preview"), _WATCH), usual=False, commands=("start8200", "scan8200:600")),
        Step("low", "Scan at 1200 dpi", "drive", ran + "The frame at 1200 dpi, about 15 seconds.",
             (_HOLDER, _START, _QUIET.format("Scan at 1200 dpi"), _WATCH), usual=False, commands=("start8200", "scan8200:1200")),
        Step("cancel", "Scan and stop early", "drive", ran + "The driver ends a scan at 3600 dpi by itself after a quarter of it, and the carriage has to come home.",
             (_HOLDER, _START, _QUIET.format("Scan and stop early"), _WATCH), usual=False, commands=("start8200", "scan8200:cancel")),
        Step("plain", "Scan at 3600 dpi", "drive", ran + "The scan OptiScan makes, about half a minute.",
             (_HOLDER, _START, _QUIET.format("Scan at 3600 dpi"), "Leave the holder where it is for the next step.", _WATCH), usual=False, commands=("start8200", "scan8200:3600")),
        Step("infrared", "Scan with infrared", "drive", ran + "The same frame by infrared light, which dust removal needs. It shows how exactly the two scans lie on each other.",
             ("Leave the holder as it was in the scan at 3600 dpi.", _START, _QUIET.format("Scan with infrared"), _WATCH), usual=False, commands=("start8200", "scan8200:infrared")),
        Step("restart", "Start a scanner that is started already", "drive", once + "What OptiScan does when it is closed and opened again. VueScan does it every time it opens.",
             (_HOLDER, _START, "Press Start again. Nothing should move. The scanner then reads as ready.",
              _QUIET.format("Scan at 1200 dpi") + " It should sound as it always does, about 15 seconds.",
              "If Start again stops, or the motor runs in it, switch the scanner off, wait 30 seconds, switch it on, and write so in the note.", _WATCH),
             usual=False, commands=("start8200", "restart8200", "scan8200:1200")),
        Step("middle", "Scan at 1800 dpi", "drive", once + "A resolution VueScan has. The carriage goes at a speed between those of 1200 and 3600 dpi, about 20 seconds.",
             (_HOLDER, _START, _QUIET.format("Scan at 1800 dpi"), "If it stops half-way, press the button that is highlighted then.", _WATCH), usual=False, commands=("start8200", "scan8200:1800")),
        Step("longer", "Scan with twice the light", "drive", once + "The frame at 1200 dpi with every line exposed twice as long: the carriage goes at half its speed, about 20 seconds. An ordinary scan follows at once, because a scan after a long one is where a scanner of this kind has hung.",
             (_HOLDER, _START, _QUIET.format("Scan with twice the light"), "Then press Scan at 1200 dpi. It should sound as it always does.",
              "If the second scan stands still and says nothing for half a minute, switch the scanner off, and write so in the note.", _WATCH),
             usual=False, commands=("start8200", "scan8200:exposure2", "scan8200:1200")),
        Step("home", "Bring the carriage home", "drive", once + "Sometimes a scan ends with the carriage away from home, and before only switching off helped. Here the driver gives a scan up on purpose before its pass, which leaves the carriage a little way out, and then brings it home. About every third time the carriage stays out; else it comes home by itself, and Stop before the pass is highlighted again.",
             ("Only if the scans before went well.", _HOLDER, _START, "Press Stop before the pass. The scan ends by itself after a few seconds.",
              "Press Bring the carriage home when it is highlighted. The motor runs for some seconds and stops. If the scanner reads as ready already, nothing has to be brought home: press Stop before the pass once more, or skip this step.",
              "Press Scan at 1200 dpi at once. It should sound as it always does, and the frame should lie where it did before.",
              "If the motor runs for more than ten seconds, or it knocks at the end, switch the scanner off with its button, wait 30 seconds and switch it on.", _WATCH),
             usual=False, commands=("start8200", "scan8200:halt", "home8200", "scan8200:1200")),
        Step("infraredlow", "Infrared at 1200 dpi", "drive", once + "The infrared scan the OptiScan app makes for dust removal. About 15 seconds.",
             ("Only if Scan with infrared went well on your scanner.", _HOLDER, _START, _QUIET.format("Infrared at 1200 dpi"),
              "If it stops half-way, press the button that is highlighted then, and write in the note what you heard.", _WATCH), usual=False, commands=("start8200", "scan8200:infrared1200")),
        Step("quiet", "A slow scan with a quieter motor", "drive", "OptiScan's longer passes move the carriage very slowly, and the motor is loud in them. Here is such a pass twice: as it is, then with the motor in steps of half the size, which made the OpticFilm 135 quiet. No program has done that on an 8200i. About three minutes.",
             ("Only if Scan with twice the light went well on your scanner. Stay beside the scanner, with a hand near its switch.", _HOLDER, _START,
              _QUIET.format("The slow scan as it is") + " Listen to it: this is the sound to compare with.",
              _QUIET.format("The slow scan in smaller steps") + " The carriage should go as fast as before.",
              "Then press Scan at 1200 dpi. It should sound as it always does.",
              "Write in the note which of the two slow scans was quieter.",
              "If the carriage stands still, or the motor howls or rattles, switch the scanner off with its button, wait 30 seconds and switch it on. Leave the scan in smaller steps out then."),
             commands=("start8200", "scan8200:slow", "scan8200:fine", "scan8200:1200")),
        Step("top", "Scan at 7200 dpi", "drive", "The whole frame at 7200 dpi, about a minute and a half. On an 8200i Ai no scan of ours at 7200 has gone to its end yet.",
             (_HOLDER, _START, _QUIET.format("Scan at 7200 dpi"), "Write in the note whether it is louder than the scan at 3600 dpi.", _WATCH), commands=("start8200", "scan8200:7200")),
    ]


def _trials_8300i() -> list[Step]:
    """The 8300i, on which our driver has run once (an SE, 2026-12-26): from reading to the longest scan. The early stop comes before the longer
    scans, because the driver ends every scan that goes wrong in the same way."""
    off = ("If the motor grinds, knocks or whines, or does not stop, cut the power at once: the scanner's switch, or the plug of its power supply. "
           "That is always safe, for the scanner and for the film. Then wait 30 seconds, switch it on and press Read the state.")
    other = "If a command stops half-way, do not press it again. Do what this page says then, and write in the note what you saw and heard."
    start = "Press Read the state. If Start the scanner is highlighted then, press it."
    return [
        Step("state", "Read the scanner's state", "drive", "Reads a few registers and writes nothing. Nothing moves and the lamp stays as it is.",
             ("Do not open VueScan or QuickScan Plus.", "Press Read the state.", "If the scanner cannot be reached, check its cable, and that no other program for it is open."), commands=("stage",)),
        Step("begin", "The first start", "drive", "The first thing our driver writes to the scanner: the block of settings its recordings begin with.",
             ("Take the holder out of the scanner.", start, "Nothing should move, but for a carriage that is not at home: it goes there within a few seconds. The scanner then reads as ready.", other, off),
             commands=("start8300",)),
        Step("low", "Scan at 1200 dpi", "drive", "The first scan, about 15 seconds. The steps of its motor and its settings are those of the recordings.",
             ("Only if the first start went well. Stay beside the scanner, with a hand near its switch.", _HOLDER, start, _QUIET.format("Scan at 1200 dpi"),
              "You should hear what a scan of your own program sounds like: a short move, a pause while it measures its light, the pass, and the way back.", other, off),
             commands=("start8300", "scan8300:1200")),
        Step("cancel", "Scan and stop early", "drive", "The driver ends a scan at 1200 dpi by itself after a quarter of it, and the carriage has to come home. One 8300i has taken that well. The driver ends a scan the same way when anything goes wrong in it, so this has to be known before the longer scans.",
             ("Only if Scan at 1200 dpi went well. Stay beside the scanner, with a hand near its switch.", _HOLDER, start, _QUIET.format("Scan and stop early"),
              "The pass should end soon after it has begun, and the carriage should come home within about three seconds. The scanner then reads as ready.",
              "If it does not read as ready, switch it off, wait 30 seconds, switch it on, and leave the steps after this one out.", other, off),
             commands=("start8300", "scan8300:cancel")),
        Step("longer", "Scan with twice the light", "drive", "The frame at 1200 dpi with every line exposed twice as long, about 20 seconds, and an ordinary scan right after it. The recordings have four times the light, not twice, and a scan after a long one is where an 8300i once hung.",
             ("Only if Scan and stop early went well.", _HOLDER, start, _QUIET.format("Scan with twice the light"), "Then press Scan at 1200 dpi. It should sound as it did before.",
              "If the second scan stands still and says nothing for half a minute, cut the power.", other, off),
             commands=("start8300", "scan8300:exposure2", "scan8300:1200")),
        Step("infraredlow", "Infrared at 1200 dpi", "drive", "The frame by infrared light, which dust removal needs. The colour lamp stays dark in the pass. About 15 seconds.",
             ("Only if Scan and stop early went well.", _HOLDER, start, _QUIET.format("Infrared at 1200 dpi"), other, off), commands=("start8300", "scan8300:infrared1200")),
        Step("plain", "Scan at 3600 dpi", "drive", "The scan OptiScan would make, slower than the others: about half a minute.",
             ("Only if Scan and stop early went well.", _HOLDER, start, _QUIET.format("Scan at 3600 dpi"), other, off), commands=("start8300", "scan8300:3600")),
    ]


def _checks_8200i(opens: str, quit_it: str, by_hand: bool) -> list[Step]:
    """What the recordings of the first owner (2026-12-20) do not hold: the states between programs, a program that died
    in a scan and what the next one does about it, the light with no holder."""
    read = ("Do not open VueScan.", "Press Read the state. It only reads.")
    kill = ("When the carriage has been moving for about 10 seconds at 3600 dpi, "
            + ("open the Task Manager (Ctrl+Shift+Esc), choose VueScan and press End task, then press Finish the recording here." if by_hand
               else "press Cmd+Option+Esc, choose VueScan and press Force Quit."))
    out = [
        Step("state", "Read the state after switching on", "drive", "What the scanner says before any program has spoken to it. Nothing is written to it.", read, commands=("stage",)),
        Step("noholder", "Scan with no holder", "record", "The light alone over the whole width. In the first recordings VueScan had cropped this scan to almost nothing.",
             (opens, "Take the holder out of the scanner.", "On the Input tab choose 1200 dpi; on the Filter tab set Infrared clean to None; on the Crop tab set Crop size to Maximum.",
              "Press Scan and wait until it is done.", quit_it, "Set Crop size back the next time you open VueScan."), True),
        Step("killed", "End VueScan in the middle of a scan", "record", "What the scanner does when a program dies while the carriage is away. It is what happens when a program crashes; leave the step out if you would rather not.",
             (opens, "Choose 3600 dpi, put the holder in and press Scan.", kill, "Wait a minute. If the motor still runs then, switch the scanner off, and write so in the note.",
              "Do not open VueScan again before the next steps.")),
        Step("killedstate", "Read the state after that", "drive", "Where the interrupted scan has left the scanner. Nothing is written to it.", read, commands=("stage",)),
        Step("recover", "Open VueScan after that", "record", "How VueScan finds the carriage again and brings it home.",
             ("If the scanner is off, switch it on.", opens, "Wait until it shows the scanner as ready, then scan one frame at 1200 dpi.", quit_it), True),
    ]
    return [s for s in out if not by_hand or s.kind != "drive"]   # our driver cannot reach the scanner under Windows


def trials(m: Model) -> list[Step]:
    """The trials of OptiScan's own driver, from the least to the most that is asked of the scanner. Every command is
    started by the person, and writes only when the scanner reads as it does in the recordings."""
    if not m.loader:
        return _trials_8300i() if m is MODELS[0x181F] else _trials_8200i()
    watch = _WATCH
    # a start is on record from power-on with no holder, and after a quit, with the holder left at the slot or taken out:
    # not from power-on with a holder in the slot; after an eject the quit comes first
    fresh = "take the holder out, switch the scanner off, wait 30 seconds, switch it on and press Read the state again"
    start = f"Press Read the state. If Start the scanner is highlighted then, press it. If not, {fresh}."
    load = ("Press Take the holder in and push the holder gently into the slot until the scanner pulls it in. If it stands in the slot already, "
            "take it out and push it in again. You have a minute and a half.")
    out = "Press {} and wait until the holder has come out."
    leave = "Leave the holder standing in the slot. Do not switch the scanner off."
    failed = f"If Take the holder in says that the rollers did not take the holder, press it again and push the holder in until it stops. If it stops in another way, write so in the note, and to try again {fresh}."
    wait = "Press {} and wait. Do not touch the holder."
    film = "Put a strip of colour negative film into the holder."
    way = "Bring the holder out"
    ran = "It has gone through on one 135i: skip it if yours has done it. "
    once = "It has gone through on one 135i, on 2026-12-22. "
    stops = "If one of them stops half-way, press the button that is highlighted then, and write in the note what you saw and heard."
    return [
        Step("state", "Read the scanner's state", "drive", "Reads a few registers and writes nothing: it tells whether the scanner answers our driver at all and where it stands.",
             ("Press Read the state.",), commands=("stage",)),
        Step("moves", "Start, take the holder in, bring it out", "drive", ran + "The three moves around every scan, without a scan: the start-up, the load of the holder and its way out.",
             (start, load, out.format(way), leave, failed, watch), usual=False, commands=("start", "load", "quit")),
        Step("again", "The same three times without switching off", "drive", "The rollers did not take the holder in 4 of 18 tries on one scanner. Now the load can be tried again without switching the scanner off, and that has never run on a real one. If it happens to you, the step is worth twice as much.",
             ("Three rounds, one after another. Do not switch the scanner off between them.", start, load, out.format(way), leave, failed, watch),
             commands=("start", "load", "quit"), rounds=3),
        Step("backin", "Take the holder out and put it back", "drive", "What people do between two films. Our driver did not know the scanner after it and gave up.",
             ("Take the holder out of the slot, wait ten seconds and put it back into the slot, about 10 to 15 mm deep, without pushing it further.", start,
              "Now take the holder out once more and wait ten seconds.", load, out.format(way), leave, failed, watch),
             commands=("start", "load", "quit")),
        Step("slot", "Start with the holder in the slot, and close", "drive", ran + "What OptiScan does when it is opened and closed again without a scan. The holder is not taken in.",
             ("Leave the holder in the slot as the step before left it.", start, out.format(way), watch), usual=False, commands=("start", "quit")),
        Step("slotted", "Switch on with the holder in the slot", "drive", "Many people leave the holder in the slot and switch the scanner on. The driver then moves it an inch out first and takes it in after that. " + once,
             ("Take the holder out and switch the scanner off. Wait 30 seconds, put the holder into the slot, about 10 to 15 mm deep, without pushing it further, and switch the scanner on.",
              "Press Read the state, then Move the holder an inch out. The motor turns for a moment, and the holder stays in the slot or slides out a little.",
              "If Take the holder in is highlighted now, take the holder out, press the button and push the holder in until the scanner pulls it in. If Move the holder an inch out is highlighted again, "
              "the step ends here: take the holder out, switch the scanner off, wait 30 seconds, switch it on, and press Skip.",
              out.format(way), leave, failed, watch), commands=("out", "load", "quit")),
        Step("ejected", "Scan, eject, and the next strip", "drive", "A scan at 1200 dpi (about a minute) and the eject as the scanner's button does it, then the same again without switching the scanner off. After an eject our driver could not go on before.",
             (film, start, load, wait.format("Scan at 1200 dpi"), out.format("Eject the holder"),
              "Then press Bring the holder out once more: it closes the scanner, and the holder does not move.",
              "Now the same once more, with another strip if you have one, beginning with Read the state.", failed, watch),
             commands=("start", "load", "scan:1200", "eject", "quit"), rounds=2),
        Step("cancel", "Scan and stop early, twice", "drive", "The driver ends a scan at 3600 dpi by itself after a quarter of it, and the scanner brings the holder home (about a minute). The second round is the new part: a start after a stopped scan, without switching off.",
             (film, start, load, wait.format("Scan and stop early"), out.format(way), leave, "Now the same once more, beginning with Read the state.", failed, watch),
             commands=("start", "load", "scan:cancel", "quit"), rounds=2),
        Step("low", "Two strips in a row at 1200 dpi", "drive", ran + "Calibration, one pass over the strip and the way back, twice.",
             (film, start, load, wait.format("Scan at 1200 dpi"), out.format(way), "Now the same once more: Start the scanner, Take the holder in, scan, Bring the holder out.", failed, watch),
             usual=False, commands=("start", "load", "scan:1200", "quit"), rounds=2),
        Step("twice", "Two scans with the holder left inside", "drive", "Plustek's program scans again without bringing the holder out. " + once + "About three minutes.",
             ("Only if a scan at 1200 dpi went well on your scanner.", film, start, load, wait.format("Scan at 1200 dpi"),
              "When it is done the holder stays inside. " + wait.format("Scan again at 1200 dpi") + " It should sound like the first: a few seconds in place, the pass, the way back.",
              out.format(way), leave, stops, failed, watch), commands=("start", "load", "scan:1200", "again:1200", "quit")),
        Step("stopagain", "A scan after a stopped one", "drive", "The driver ends a scan at 3600 dpi by itself after a quarter of it, the holder comes home and stays inside, and the next scan starts from there. " + once,
             ("Only if the two scans before it went well.", film, start, load, wait.format("Scan and stop early"), wait.format("Scan again at 1200 dpi"), out.format(way), leave, stops, failed, watch),
             commands=("start", "load", "scan:cancel", "again:1200", "quit")),
        Step("next", "The next strip straight after an eject", "drive", "After an eject the next strip is taken in at once, without Bring the holder out and Start the scanner in between. A recording of Plustek's program has it. " + once,
             ("Only if Scan, eject, and the next strip went well.", film, start, load, wait.format("Scan at 1200 dpi"), out.format("Eject the holder"),
              "Take the holder out and change the strip if you have another. Press Take the next strip in, and push the holder gently into the slot until the scanner pulls it in.",
              wait.format("Scan the next strip"), out.format(way), leave, stops, failed, watch),
             commands=("start", "load", "scan:1200", "eject", "reload", "scan:next", "quit")),
        Step("plain", "Scan at 3600 dpi", "drive", ran + "The full scan as Plustek's program makes it (about three minutes, 1.1 GB on disk).",
             (film, start, load, wait.format("Scan at 3600 dpi"), out.format(way), failed, watch), usual=False, commands=("start", "load", "scan:3600", "quit")),
        Step("infrared", "Scan with infrared", "drive", ran + "The scan with an infrared line after every colour line (about five minutes, 2.3 GB on disk).",
             (film, start, load, wait.format("Scan with infrared"), out.format(way), failed, watch), usual=False, commands=("start", "load", "infrared", "quit")),
        Step("strip", "Make a preview", "drive", ran + "The first of OptiScan's own passes, which Plustek's program does not make: quickly over the whole strip to its far end, a stop there, and the way home. It sounds different from the scans before.",
             (film, start, load, wait.format("Make a preview"), out.format(way), failed, watch), usual=False, commands=("start", "load", "strip:preview", "quit")),
        Step("previews", "Two previews in a row", "drive", "What OptiScan does when Preview is pressed again: a second preview with the holder left inside. " + once + "About a minute.",
             ("Only if the preview and the two scans with the holder left inside went well.", film, start, load, wait.format("Make a preview"),
              wait.format("Make another preview") + " It should sound like the first.", out.format(way), leave, stops, failed, watch),
             commands=("start", "load", "strip:preview", "again:preview", "quit")),
        Step("frames", "Scan two frames", "drive", "How OptiScan scans: a preview to the far end, then frame 5 and frame 2 on the way back, frame 2 a second time forwards (about three minutes). The holder changes direction several times. In the first run the edge of frame 2 was cut off; since the plan of the passes was corrected the frames came whole on that scanner.",
             (film, start, load, wait.format("Scan two frames"), out.format(way), failed, watch),
             commands=("start", "load", "strip:frames", "quit")),
        Step("six", "Scan six frames", "drive", "A whole strip as OptiScan scans it: a preview, then the six frames one after another on the way back, with a stop between them (about three minutes, 1.2 GB on disk). It has gone through on one 135i.",
             ("Only if the two frames before it went well.", "Put a strip of six frames into the holder if you have one.", start, load, wait.format("Scan six frames"), out.format(way), failed, watch),
             commands=("start", "load", "strip:six", "quit")),
        Step("sweeps", "Scan a frame three times", "drive", "A preview, then frame 5 three times with longer and longer light, back, forth and back, and frame 2 once (about four minutes, 1 GB on disk). OptiScan joins such scans into one with less noise. It has gone through on one 135i.",
             ("Only if the two frames before it went well.", film, start, load, wait.format("Scan a frame three times"), out.format(way), failed, watch),
             commands=("start", "load", "strip:sweeps", "quit")),
        Step("light", "Scan a frame and its infrared", "drive", ran + "A preview, one frame in colour and then the same frame by infrared light alone (about two minutes): the faster way to find dust.",
             ("Only if the two frames went well.", film, start, load, wait.format("Scan a frame and its infrared"), out.format(way), failed, watch), usual=False,
             commands=("start", "load", "strip:infrared", "quit")),
        Step("stopstrip", "Preview and stop early", "drive", ran + "The driver ends a preview by itself after a quarter of it, and the scanner has to bring the holder home. OptiScan's Stop button does the same.",
             ("Only if the preview went well.", film, start, load, wait.format("Preview and stop early"), out.format(way), failed, watch), usual=False,
             commands=("start", "load", "strip:cancel", "quit")),
        Step("deep", "Switch off with the holder inside", "drive", "What happens when the power goes in the middle of a scan: the holder stays inside, and the driver has to bring it out an inch at a time. On one 135i it did so after a scan that had stopped.",
             ("Only if Switch on with the holder in the slot went well. An empty holder is best.", start, load,
              "When the motor is quiet, switch the scanner off with the holder inside. Wait 30 seconds and switch it on.",
              "Press Read the state, then Move the holder an inch out. The holder moves outwards for a moment.",
              "Take the holder if it comes easily. If not, press the button again, up to ten times. Do not pull it by force.",
              "When it is out, switch the scanner off, wait 30 seconds and switch it on.", failed, watch), commands=("start", "load", "out")),
        Step("ultra", "Scan at 7200 dpi", "drive", "The highest resolution, with both rows of the sensor. The holder goes very slowly: about ten minutes, and the scan takes 4.6 GB on your disk. Only a small piece of it goes into the file you send. "
             "Plustek's program makes such a scan. " + once,
             ("Only if Scan at 3600 dpi went well.", "See that 6 GB are free on your disk. Connect the Mac to its power supply and do not let it sleep.", film, start, load,
              wait.format("Scan at 7200 dpi"), out.format(way), leave, "If you have to end it, press Stop the scan: the scanner brings the holder home.", stops, failed, watch),
             commands=("start", "load", "scan:7200", "quit")),
        Step("stuck", "Only if the holder stays inside", "drive", "Skip this step when the holder has come out. It moves a holder that a stopped command left inside an inch outwards at a time. On one 135i it brought the holder out.",
             ("Do not pull the holder by force.", "Switch the scanner off, wait 30 seconds and switch it on again, with the holder as it is.",
              "Press Read the state. If Move the holder an inch out is highlighted then, press it.",
              "Take the holder if it comes easily. If not, press the button again, up to ten times.",
              "When it is out, switch the scanner off, wait 30 seconds and switch it on.", watch), usual=False, commands=("out",)),
    ]


def checks(m: Model, program: str, by_hand: bool = False) -> list[Step]:
    """The recordings that make sense for a model with the chosen program, in the order they are made. `by_hand`: the
    person opens and closes the program and ends the recording (Windows)."""
    if program == OWN:
        return trials(m)
    if m.strip:
        return _checks_strip(m, program, by_hand)
    quit_it = f"Quit {program} with Cmd+Q. Closing its window is not enough."
    opens = f"Press Start recording. {program} opens by itself; do not open it yourself."
    if by_hand:
        quit_it = f"Close {program}, come back here and press Finish the recording."
        opens = f"Press Start recording and answer Yes when Windows asks. When this page says Recording, open {program}."
    insert = ("Put the holder with the film into the scanner the way you always do." if m.loader or m.medium
              else "Push the holder into the scanner so that a frame with a picture is in place.")
    quick = program == "QuickScan Plus"
    dust_off = ("Open Preference and untick Remove Scratch/ Dust, if it is there." if quick
                else "Switch off infrared, dust removal (iSRD, Infrared clean) and multi-exposure.")
    dust_on = ("Open Preference and tick Remove Scratch/ Dust." if quick
               else "Switch on the infrared dust removal (Infrared clean in VueScan).")
    same = "Leave everything else as in the scan at 3600 dpi."
    near = " If 3600 is not offered, take the nearest and write it in the note." if m.medium else ""
    if m.loader and m.infrared:
        return _checks_135i(m, program, opens, quit_it, insert)
    new = _checks_8200i(opens, quit_it, by_hand) if program == "VueScan" and m is MODELS[0x1825] else []
    out = [
        Step("open", "Open and close the program", "record", "What the program sends before any scan: it wakes the scanner and reads its state.",
             (opens, "Wait until it shows the scanner as ready. Do not preview or scan.", quit_it), usual=m.level != OURS),
        Step("plain", "Scan at 3600 dpi", "record", "The basic scan: warm-up, calibration, motor and colour.",
             (opens, "Choose colour negative, 3600 dpi. Leave the rest as it is." + near, dust_off, insert,
              "Scan" + (" all frames of the strip and wait until the pictures appear." if m.loader else " one frame and save it."), quit_it), True),
    ]
    if m.infrared is not False:
        unsure = " Skip this step if your scanner has no infrared." if m.infrared is None else ""
        out.append(Step("infrared", "Scan with infrared", "record", "Shows how the infrared lamp is switched and read." + unsure,
                        (opens, dust_on, "Scan the same film at 3600 dpi again." + near, quit_it), True))
    out.append(Step("low", "Scan at 1200 dpi", "record", "A second resolution shows which settings change with it.",
                    (opens, dust_off, "Choose 1200 dpi, with everything else as before.", "Scan the same film.", quit_it), True))
    out.append(Step("top", f"Scan at {m.top} dpi", "record", "The highest resolution: the slowest motor and the whole sensor. The recording can be several GB.",
                    (opens, dust_off, f"Choose the highest resolution, {m.top} dpi if it is offered. {same}", "Scan one frame." if not m.loader else "Scan the same film.", quit_it), True,
                    usual=m.level in (NOTHING, PARTLY)))
    if m.medium:
        out.append(Step("medium", "Scan 120 film", "record", "Another holder and a wider part of the sensor than 35 mm film.",
                        (opens, dust_off, "Put in the holder for 120 film and choose its frame size in the program.", "Scan one frame at 1200 dpi.", quit_it,
                         "Write the frame size (6x6, 6x9 and so on) in the note."), True))
        out.append(Step("strip", "Scan a whole 35 mm strip", "record", "How the holder travels from frame to frame.",
                        (opens, dust_off, "Put in the holder for 35 mm strips with a strip of several frames.", "Choose all frames and 1200 dpi, then scan.", quit_it,
                         "Write the number of frames in the note."), True))
    if m.loader:
        out.append(Step("panorama", "Scan a panorama", "record", "One long picture instead of six frames: how far the holder travels in one go.",
                        (opens, dust_off, "Put in the panoramic holder. If you have none, use the usual strip holder.",
                         "Choose the panorama mode in the program. If it has none, quit it and skip this step.", "Scan at 1200 dpi.", quit_it,
                         "Write in the note which holder you used."), True))
    if m.loader or m.medium:
        out.append(Step("slides", "Scan mounted slides", "record", "The holder for slides is found and moved differently.",
                        (opens, dust_off, "Put in the holder with mounted slides and choose positive.", "Scan one slide at 1200 dpi.", quit_it), True, usual=False))
    else:
        out.append(Step("slides", "Scan as positive", "record", "The exposure for slides differs from the one for negatives.",
                        (opens, dust_off, "Choose positive, 1200 dpi. A negative in the holder is fine.", "Scan one frame.", quit_it), True, usual=False))
    if not quick:
        out.append(Step("exposure", "Scan with multi-exposure", "record", "The second, longer exposure shows how far the sensor and lamp can go.",
                        (opens, dust_off, "Switch on multi-exposure (Multi exposure in VueScan).", "Scan one frame at 1200 dpi.", quit_it,
                         "Switch multi-exposure off again the next time you open the program."), True, usual=m.level in (NOTHING, PARTLY)))
    out.append(Step("ladder", "Scan at other resolutions", "record", "Each resolution has its own motor speed and sensor timing.",
                    (opens, dust_off, "Scan the same frame at 600, 1800 and 2400 dpi, one after another. Leave out what is not offered.", quit_it,
                     "Write the resolutions you scanned, in order, in the note."), True, usual=False))
    out.append(Step("empty", "Scan with an empty holder", "record", "The lamp alone: how even the light is and how much the sensor takes.",
                    (opens, dust_off, "Put the holder in without film.", "Scan one frame at 1200 dpi.", quit_it), True, usual=False))
    out.append(Step("cancel", "Cancel a scan", "record", "How the program stops a running scan and brings the scanner home safely.",
                    (opens, "Start a scan at 3600 dpi and press Cancel in the program after about 20 seconds." + near,
                     "Wait until the scanner is quiet.", quit_it), usual=False))
    out.append(Step("buttons", "Press the buttons", "record", "Shows which signal each button on the scanner sends.",
                    (opens, "Press each button on the scanner once, from left to right, 5 seconds apart.",
                     "If a scan starts, let it finish.", quit_it, "Write the names of the buttons, in the order you pressed them, in the note.")))
    return new + [s._replace(usual=False) for s in out] if new else out   # an owner has sent all the others


# A scanner that feeds the strip itself, by its highest resolution: the basic scan, the second resolution, the other ones,
# and what its program has been seen to say while it hangs.
_STRIP = {1800: (1800, 900, "300, 450 and 600", " (CyberView X may say Preparing film scanner)"),
          10000: (5000, 2500, "1250, 2000 and 3333", "")}


def _checks_strip(m: Model, program: str, by_hand: bool = True) -> list[Step]:
    """The PrimeFilm 1800 AFL (on Windows only) and the Reflecta RPS 10M: no holder, the scanner pulls the strip in and moves
    it from frame to frame. There is no scan without film: the 1800 AFL's driver waits for a sensor of the film's way without
    an end. The RPS 10M has infrared; the tester cannot read from a recording whether it was on."""
    vue = program == "VueScan"
    basic, low, others, says = _STRIP[m.top]
    if by_hand:
        opens = f"Press Start recording and answer Yes when Windows asks. When this page says Recording, open {program}."
        if not vue:
            opens += " If yours opens only from inside another program, such as Photoshop, open it there."
        quit_it = f"Close {program}, come back here and press Finish the recording."
        ends = "close the program, press Finish the recording"
    else:
        opens = f"Press Start recording. {program} opens by itself; do not open it yourself."
        quit_it = f"Quit {program} with Cmd+Q. Closing its window is not enough."
        ends = "quit the program"
    film = "Put a strip of colour negative into the slot the way you always do and let the scanner pull it in. Take a strip you can spare."
    out = f"Bring the film out with {program}'s eject command. Do not pull it."
    stuck = (f"If nothing moves and nothing changes for five minutes{says}, switch the scanner off, {ends} "
             "and write so in the note: that is worth knowing too. Then switch it on, bring the film out and record the step again.")
    colour = "Choose colour negative and 16 bits per colour (48 bit), if they are offered."
    near = "" if basic == m.top else ", or the nearest that is offered"
    if vue:
        plain = "Switch off multi-exposure, dust removal and every other correction you can."
        ir_on = ("On the Input tab set Media to Color negative. On the Filter tab set Infrared clean to Medium. "
                 "If there is no Filter tab, press More at the bottom of the window.")
        many = "On the Input tab tick Multi exposure."
    elif m.infrared:
        plain = "Switch off every correction of the picture you can (Magic Touch, multiple exposure, auto colour)."
        ir_on = "Switch on Magic Touch, the dust removal with infrared, in the program's scan settings."
        many = "Switch on multiple exposure in the program's scan settings. If it is not there, quit the program and skip this step."
    else:
        plain = "Switch off every correction of the picture you can (GEM, ROC, auto colour)."
    lone = "Scan one frame and save it."
    again = "Scan the same frame and save it."
    out_steps = [
        Step("open", "Open and close the program", "record", "What the program sends before any scan: it wakes the scanner and reads its state.",
             ("Leave the film out.", opens, "Wait until it shows the scanner as ready. Do not preview or scan.", quit_it)),
        Step("load", "Take a strip in and bring it out", "record", "The two moves of the film around every scan, without a scan.",
             (opens, film, "Wait until the scanner is quiet. If the program begins a preview by itself, let it finish.", out, quit_it, stuck)),
        Step("preview", "Preview one frame", "record", "The warm-up, the calibration and the focus, with little image data after them.",
             (opens, film, "Make one preview of the first frame. Do not scan.", out, quit_it, stuck), True, least=300_000),
        Step("plain", f"Scan at {basic} dpi", "record", "The scan that matters most: the full resolution with its calibration, focus and exposure." if basic == m.top
             else "The basic scan: warm-up, calibration, exposure and colour.",
             (opens, film, f"Choose {basic} dpi{near}. {colour}", plain, lone, out, quit_it, stuck), True),
    ]
    if m.infrared:
        out_steps.append(Step("infrared", "Scan with infrared", "record", "Shows how the infrared light is switched and read.",
                              (opens, film, f"Choose {basic} dpi{near}. {colour}", ir_on, again, out, quit_it,
                               "Switch the dust removal off again the next time you open the program.", stuck), True))
    out_steps.append(Step("low", f"Scan at {low} dpi", "record", "A second resolution shows which settings change with it.",
                          (opens, film, f"Choose {low} dpi, or the nearest that is offered. {colour}", plain, again, out, quit_it, stuck), True, least=1_000_000))
    if basic != m.top:
        out_steps.append(Step("top", f"Scan at {m.top} dpi", "record", "The highest resolution: the slowest motor and the whole sensor. The recording can be several GB.",
                              (opens, film, f"Choose {m.top} dpi. {colour}", plain, lone, out, quit_it, stuck), True))
    out_steps.append(Step("frames", "Scan three frames in a row", "record", "How the film goes from one frame to the next and how the scanner finds the edge of a frame.",
                          (opens, film, f"Choose {low} dpi and scan the first three frames one after another, as a batch if the program can.", out, quit_it,
                           "Write in the note whether the frames were cut right.", stuck), True, least=1_000_000))
    if vue:
        out_steps.append(Step("lock", "Scan with two exposures", "record", "The same frame with the usual and with twice the exposure shows how the scanner sets its light.",
                              (opens, film, f"Choose {low} dpi and press Preview.",
                               "On the Input tab tick Lock exposure. If it is not there, set Options on the Input tab to Professional; if it still is not there, close VueScan and skip this step.",
                               "Scan one frame.", "Under Lock exposure there is now RGB exposure with a number. Type a number twice as large and scan the same frame again.",
                               out, quit_it, "Write both numbers in the note. Untick Lock exposure the next time you open VueScan.", stuck), True, least=1_000_000))
    if m.infrared:
        out_steps.append(Step("exposure", "Scan with multi-exposure", "record", "The second, longer exposure shows how far the sensor and the light can go.",
                              (opens, film, f"Choose {low} dpi. {colour}", many, lone, out, quit_it,
                               "Switch multi-exposure off again the next time you open the program.", stuck), True, usual=False, least=1_000_000))
    out_steps += [
        Step("slides", "Scan a mounted slide", "record", "A slide goes in another way and is exposed differently.",
             (opens, "Put a mounted slide in the way you always do and choose positive.", f"Scan it at {basic} dpi.", "Take the slide out.", quit_it, stuck), True, usual=False),
        Step("ladder", "Scan at other resolutions", "record", "Each resolution has its own motor speed and sensor timing.",
             (opens, film, f"Scan the same frame at {others} dpi, one after another. Leave out what is not offered.", out, quit_it,
              "Write the resolutions you scanned, in order, in the note.", stuck), True, usual=False, least=300_000),
        Step("cancel", "Cancel a scan", "record", "How the program stops a running scan.",
             (opens, film, f"Start a scan at {m.top} dpi. When the picture begins to come, press Cancel in the program.", "Wait until the scanner is quiet.", out, quit_it, stuck), usual=False),
    ]
    return out_steps


def _checks_135i(m: Model, program: str, opens: str, quit_it: str, insert: str) -> list[Step]:
    """The 135i: its infrared is what is wanted most, and the tester reads from each recording whether it was on
    (tools/tester/infrared.py), so every scan says whether it has to be."""
    quick = program == "QuickScan Plus"
    if quick:
        ir_off = "Open Preference and make sure that Remove Scratch/ Dust is not ticked."
        ir_on = "Open Preference, tick Remove Scratch/ Dust and close Preference with OK."
        hint = ("Open Preference again and look whether Remove Scratch/ Dust is still ticked; a scan with infrared takes clearly longer than one "
                "without. Some versions of QuickScan Plus never switch infrared on: if it fails a second time, keep the recording and write so "
                "in the note. VueScan does switch it on; its free trial is enough for the test.")
        preview = "Make one preview (prescan) of the strip and do not scan. If your program has no preview, quit it and skip this step."
        one = "Scan the strip."
    else:
        ir_off = "On the Filter tab set Infrared clean to None."
        ir_on = ("On the Input tab set Media to Color negative. On the Filter tab set Infrared clean to Medium. "
                 "If there is no Filter tab, press More at the bottom of the window.")
        hint = ("Infrared clean is on the Filter tab, and VueScan shows it only while Media on the Input tab is a colour film (Color negative), "
                "not B/W negative. Set it to Medium and scan again.")
        preview = "Press Preview once and wait until the picture appears. Do not press Scan."
        one = "Scan one frame."
    told = "When the program has quit, the tester reads the recording and tells you whether infrared was really on."
    out = [
        Step("open", "Open and close the program", "record", "What the program sends before any scan: it wakes the scanner and reads its state.",
             (opens, "Wait until it shows the scanner as ready. Do not preview or scan.", quit_it)),
        Step("plain", "Scan at 3600 dpi", "record", "The basic scan: warm-up, calibration, motor and colour.",
             (opens, "Choose colour negative, 3600 dpi. Leave the rest as it is.", ir_off, insert, one + " Wait until the picture appears.", quit_it),
             True, infrared=False),
        Step("infrared", "Scan with infrared", "record", "Shows how the infrared light is switched and read. This is the recording we need most.",
             (opens, ir_on, "Scan the same film at 3600 dpi again.", quit_it, told), True, infrared=True, hint=hint),
        Step("irpreview", "Preview with infrared", "record", "A preview is a quick scan of its own, and with infrared it is set up differently.",
             (opens, "Leave infrared on, as in the step before.", preview, quit_it), infrared=True, hint=hint),
        Step("low", "Scan at 1200 dpi", "record", "A second resolution shows which settings change with it.",
             (opens, ir_off, "Choose 1200 dpi, with everything else as before.", "Scan the same film.", quit_it), True, infrared=False),
        Step("top", f"Scan at {m.top} dpi", "record", "The highest resolution: the slowest motor and the whole sensor. The recording can be several GB.",
             (opens, ir_off, f"Choose {m.top} dpi. Leave everything else as in the scan at 3600 dpi.", "Scan one frame, or the strip if the program scans only whole strips.", quit_it),
             True, usual=False, infrared=False),
        Step("panorama", "Scan a panorama", "record", "One long picture instead of six frames: how far the holder travels in one go.",
             (opens, ir_off, "Put in the panoramic holder. If you have none, use the usual strip holder.",
              "Choose the panorama mode in the program. If it has none, quit it and skip this step.", "Scan at 1200 dpi.", quit_it,
              "Write in the note which holder you used."), True, infrared=False),
    ]
    if not quick:
        out.append(Step("lock", "Scan with two exposures", "record", "The same frame with the usual and with twice the exposure shows how the scanner sets its exposure time.",
                        (opens, ir_off, "Choose 1200 dpi and press Preview.",
                         "On the Input tab tick Lock exposure. If it is not there, set Options on the Input tab to Professional; if it still is not there, quit VueScan and skip this step.",
                         "Scan one frame.", "Under Lock exposure there is now RGB exposure with a number. Type a number twice as large and scan the same frame again.",
                         quit_it, "Write both numbers in the note. Untick Lock exposure the next time you open VueScan."), True, infrared=False))
    out += [
        Step("bw", "Scan black-and-white film", "record", "Silver in the film stops infrared light, so dust removal fails on it. One scan without and one with infrared show how the scanner sees such film. Skip it if you have no such film.",
             (opens, "Put in a strip of true black-and-white film (not one developed in colour chemistry, such as Ilford XP2).",
              "Scan one frame at 3600 dpi with infrared off, as in the step Scan at 3600 dpi.",
              ("Tick Remove Scratch/ Dust in Preference" if quick else "Keep Media on Color negative, or VueScan hides the infrared; set Infrared clean on the Filter tab to Medium")
              + " and scan the same frame again.", quit_it, "Write the name of the film in the note."), True, usual=False, infrared=True, hint=hint),
        Step("slides", "Scan mounted slides", "record", "The holder for slides is found and moved differently.",
             (opens, ir_off, "Put in the holder with mounted slides and choose positive.", "Scan one slide at 1200 dpi.", quit_it), True, usual=False, infrared=False),
        Step("ladder", "Scan at other resolutions", "record", "Each resolution has its own motor speed and sensor timing.",
             (opens, ir_off, "Scan the same frame at 600, 1800 and 2400 dpi, one after another. Leave out what is not offered.", quit_it,
              "Write the resolutions you scanned, in order, in the note."), True, usual=False, infrared=False),
        Step("empty", "Scan with an empty holder", "record", "The lamp alone: how even the light is and how much the sensor takes.",
             (opens, ir_off, "Put the holder in without film.", "Scan one frame at 1200 dpi.", quit_it), True, usual=False, infrared=False),
        Step("cancel", "Cancel a scan", "record", "How the program stops a running scan and brings the scanner home safely.",
             (opens, "Start a scan at 3600 dpi and press Cancel in the program after about 20 seconds.", "Wait until the scanner is quiet.", quit_it), usual=False),
        Step("buttons", "Press the buttons", "record", "Shows which signal each button on the scanner sends.",
             (opens, "Press each button on the scanner once, from left to right, 5 seconds apart.",
              "If a scan starts, let it finish.", quit_it, "Write the names of the buttons, in the order you pressed them, in the note.")),
    ]
    # What owners have already sent with this program (2026-12-18) is offered unticked, what is still missing is ticked.
    # "open" and "plain" stay ticked: the other scans are told apart by what differs from them in the same sitting.
    wanted = _WANTED_135I["QuickScan Plus" if quick else "VueScan"]
    return [s._replace(usual=s.id in wanted) for s in out]


# The recordings of a 135i still wanted, by program. QuickScan Plus (the vendor's driver): the highest resolution, the
# other resolutions, a cancelled scan, the lamp alone, a preview with infrared and the panorama are on record from
# VueScan only or not at all. VueScan: its two exposures and its preview with infrared are missing.
_WANTED_135I = {"QuickScan Plus": {"open", "plain", "irpreview", "top", "panorama", "ladder", "empty", "cancel"},
                "VueScan": {"open", "plain", "irpreview", "lock"}}


def steps(m: Model, program: str = "the scanning program", chosen: list | None = None, by_hand: bool = False) -> list[Step]:
    """The checklist for a model. `chosen` holds the ids of the checks to make; None stands for the usual ones."""
    if program == OWN:
        return [
            Step("scanner", "Find the scanner", "scanner", "Reads the model from the USB bus. Nothing is sent to the scanner."),
            Step("program", "Choose the scanning program", "program", "The tester listens while a program that already works with your scanner drives it, or tries OptiScan's own driver on it."),
            Step("checks", "Choose the checks", "checks", "The ticked ones are what we need most for your scanner now. The others have gone through on a scanner of this "
                 "model already, or come after the ticked ones; tick them if you want to try them too."),
            Step("cycle", "Start the scanner afresh", "cycle", "The driver's start is on record from a scanner that was just switched on.",
                 ("Quit every scanning program.", "Take the film holder out of the scanner.", "Switch the scanner off with its button or unplug its power.",
                  "Wait until this page tells you to switch it on again.")),
            # ("stuck" is always there: what the scanner says of a holder left inside sends the owner to it)
            *[s for s in trials(m) if s.id == "stuck" or (s.usual if chosen is None else s.id in chosen)],
            Step("pack", "Make the file to send", "pack", "Puts the logs of every command and your answers into one file."),
        ]
    return [
        Step("scanner", "Find the scanner", "scanner", "Reads the model from the USB bus. Nothing is sent to the scanner."),
        Step("program", "Choose the scanning program", "program", "The tester listens while a program that already works with your scanner drives it."),
        *([Step("recorder", "Install the recorder", "recorder", "USBPcap is a free, open-source recorder for USB on Windows. The tester needs it to listen.",
                ("Press Open the download page and get the installer, USBPcapSetup, from there.", "Run it and leave its settings as they are.",
                 "Restart Windows, open the tester again and choose your scanner: it goes on from here."))] if by_hand else []),
        Step("checks", "Choose the checks", "checks", "The ticked ones are what we need most for your scanner. Any of them can be skipped later."),
        Step("cycle", "Start the scanner afresh", "cycle", "The first commands after power-on matter most, so the scanner has to start from cold.",
             ("If film is inside, bring it out with the eject command of the scanning program, then close the program." if m.strip else "Take the film holder out of the scanner.",
              "Switch the scanner off with its button or unplug its power.",
              "Wait until this page tells you to switch it on again.")),
        *[s for s in checks(m, program, by_hand) if (s.usual if chosen is None else s.id in chosen)],
        Step("pack", "Make the file to send", "pack", "Puts the recordings and your answers into one file."),
    ]
