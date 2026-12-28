"""The service menu of an SP-500: the tools of Fujifilm's maintenance program one by one, what each sets, where that is kept, and
what this driver does of it. `python -m optiscan.sp500 service` prints it; nothing here is sent to a scanner.

The numbers are those of Fujifilm's `MainteTool.ini`. The requests were read out of Fujifilm's maintenance program and the
scanner's main program on 2026-12-28 (docs/sp500.md, "Calibration and service"): none was seen on the wire. This driver has the
session's calibration, and two measurements as the step `measure` of a session: the LEDs' ran on a scanner (2026-12-28), the
drain voltage's too, and the scanner refused it both times; guard.py has no name
for the others, so they cannot go out."""

from __future__ import annotations

from dataclasses import dataclass

# Where a tool's result stays
RECORD = "in the scanner for good, in the unit's record"
BOARD = "in the scanner for good, in a board's own record"
SESSION = "in the scanner until it is switched off"
COMPUTER = "on the computer"
NOWHERE = "nowhere"

# What this driver does of a tool
SHOWN = "shown"        # `service PATH` prints what the scanner keeps of it
RUN = "run"            # a step of `session` does it
PER_SCAN = "per scan"  # a setting of a scan covers it
TRIAL = "trial"        # a step of `session` that ran on a scanner once or never
KNOWN = "known"        # its requests are known and not sent
KEPT = "kept"          # needs Fujifilm's chart, jig or data: the unit's own values are shown and left as they are
NOT_READ = "not read"


@dataclass(frozen=True)
class Tool:
    number: int
    name: str
    what: str
    kept: str
    here: tuple[str, ...]
    how: str = ""


SCANNER = (
    Tool(109, "Dark and bright correction",
         "the scanner measures both tables by itself: dark 0x3390, bright 0x3391; in a session 0x311a does dark, bright, offset and the infrared",
         SESSION, (RUN,), "the step `calibrate` of a session, 44 s without film; the scanner takes the dark table again by itself"),
    Tool(104, "LED light amount adjustment",
         "the scanner finds seven currents by itself (0x33bb, 0x3384): red, green, blue, infrared for film and three for the live picture; "
         "kept on 0x33c6 with flag 0x40",
         RECORD, (SHOWN, TRIAL, KNOWN), "the currents and their day; `measure leds` finds them again and tells (ran twice, 22 s); keeping them is not written"),
    Tool(153, "CCD adjustment",
         "the scanner finds each by itself: sampling 0x33be, kept by 0x33bf; drain voltage 0x33c0, kept by 0x33c1; offset 0x338f, not kept; "
         "grey pixels 0x338e, the list comes up as a file and is kept on 0x33c6 with flag 0x100",
         RECORD, (SHOWN, TRIAL, KNOWN), "sampling, drain voltage and the count of grey pixels, with their days; `measure drain` finds the "
         "voltage again and tells (ran twice with the carrier's masks in, where Fujifilm's manual has them out: the scanner refused, its message 0xf4b5); the sampling Fujifilm's program finds only with the carrier off, so it is not written"),
    Tool(152, "CCD function setting",
         "which of the scanner's own corrections a scan gets: 1 dark, 2 grey pixels, 4 density table, 8 bright",
         COMPUTER, (PER_SCAN,), "`fine --trial --corrections N`; 15 is all four, 11 leaves the density table out. Not tried on a scanner"),
    Tool(108, "CCD data display",
         "frames straight from the sensor with one light, a chosen time and corrections (0x312c, 0x312e, 0x312f); currents for the session 0x33bc",
         NOWHERE, (KNOWN,)),
    Tool(100, "Optical axis adjustment",
         "from a chart: where the axis lies, and the true magnification, taken only from 0.581 to 0.587; kept on 0x33c6 with flag 0x08",
         RECORD, (SHOWN, KEPT), "the magnification and its day"),
    Tool(105, "Spectral calibration",
         "Fujifilm's chart and reference data, worked out on the computer; two colour profiles kept on 0x33c6 with flags 0x200 and 0x400",
         RECORD, (SHOWN, KEPT), "whether the two profiles are there; they serve Fujifilm's colour, not the scanner's data"),
    Tool(102, "Optical magnification calibration",
         "lens tables worked out on the computer from scans at several magnifications; a board's whole record written by 0x338c",
         BOARD, (KEPT,)),
    Tool(103, "Focus calibration", "as 102, for the focus", BOARD, (KEPT,)),
    Tool(101, "Lens registration", "six stretches of the unit's record put back from saved files, by 0x33c6", RECORD, (KNOWN,)),
    Tool(159, "Parameter check and update",
         "the scanner's record against the computer's files, and either made like the other: 0x33c6 with a file of the whole record, "
         "0x33bf, 0x33c1, 0x338c",
         RECORD, (SHOWN, KNOWN), "`service PATH --against OTHER` lists what differs; nothing is written"),
    Tool(160, "Data backup", "the unit's files copied", COMPUTER, (RUN,),
         "every session's folder keeps the record and the carrier's files as the scanner gave them"),
    Tool(164, "FD data management", "the unit's record put back from a floppy, by 0x33c6", RECORD, (KNOWN,)),
    Tool(157, "ID information display", "the boards' names and versions, from a file of the computer", COMPUTER, (SHOWN,),
         "`status` for the three programs' versions, `service PATH` for the unit's number"),
    Tool(163, "Installation information", "the days the unit was sent out, set up and first used", RECORD, (SHOWN,)),
    Tool(158, "Working information", "the four counters; the scanner keeps the larger of its own and what a computer hands it", RECORD, (SHOWN,)),
    Tool(156, "Focus position adjustment", "an offset of the focus for each mask, 0.01 mm", COMPUTER, (PER_SCAN,), "`fine --focus-offset`"),
    Tool(161, "AF action setting", "when the scanner focuses: every frame, every film, every carrier", COMPUTER, (PER_SCAN,),
         "the step `focus`, and a scan's own focusing"),
    Tool(154, "Mask opening correction", "where the mask's opening lies on the sensor, two numbers for each mask", COMPUTER, (PER_SCAN,),
         "`fine --window`"),
    Tool(162, "Image scan condition setting", "how a strip is gone through", COMPUTER, (NOT_READ,)),
    Tool(155, "Carrier inclination display", "the focus at several places of a frame", NOWHERE, (NOT_READ,)),
    Tool(106, "Input check", "the state of every sensor", NOWHERE, (NOT_READ,)),
    Tool(107, "Input and output check", "motors, fans and sensors one by one", NOWHERE, (NOT_READ,)),
    Tool(303, "Log condition setting", "what Fujifilm's program writes down", COMPUTER, (NOT_READ,)),
)

CARRIER = (
    Tool(114, "Carrier: sensor calibration", "the carrier's film sensors, their light and thresholds", "in the carrier for good", (SHOWN, NOT_READ),
         "the carrier's adjustment file is kept with every session; only its number is read"),
    Tool(115, "Carrier: fixed feeding", "how far the film goes for a frame", COMPUTER, (RUN,), "sent in every start: 38.10 mm, 19.40 mm for half frames"),
    Tool(122, "Carrier: working information", "its faults, counted and with their time", "in the carrier for good", (SHOWN,),
         "`service FOLDER` of a session"),
    Tool(129, "Carrier: monitor frame ratio", "how much of a frame the preview shows", COMPUTER, (PER_SCAN,), "the whole preview is kept"),
    Tool(131, "Carrier: focus offset", "an offset of the focus for each mask", COMPUTER, (PER_SCAN,), "`fine --focus-offset`"),
    Tool(113, "Carrier: machine data and the other carrier tools", "its own adjustment and tests (111 to 141, 201 to 212)", "in the carrier for good",
         (NOT_READ,)),
)

WORDS = {SHOWN: "its values are shown", RUN: "done", PER_SCAN: "a setting of a scan", TRIAL: "a step of a session, hardly tried",
         KNOWN: "the requests are known and not sent",
         KEPT: "left as the unit has it", NOT_READ: "not read"}


def menu() -> list[str]:
    lines = ["The service of an SP-500, by the tools of Fujifilm's maintenance program. This command sends nothing.",
             "  python -m optiscan.sp500 service PATH    the unit's sheet: a record the scanner gave, or a session's folder", ""]
    for title, tools in (("The scanner", SCANNER), ("The carrier", CARRIER)):
        lines.append(title)
        for tool in tools:
            lines.append(f"  {tool.number:>3}  {tool.name}")
            lines.append(f"       {tool.what}")
            here = ", ".join(("the rest of " if state == KNOWN and TRIAL in tool.here else "") + WORDS[state] for state in tool.here)
            lines.append(f"       kept {tool.kept}; here: {here}" + (f" ({tool.how})" if tool.how else ""))
        lines.append("")
    return lines[:-1]
