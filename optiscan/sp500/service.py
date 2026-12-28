"""The service menu of an SP-500: the tools of Fujifilm's maintenance program one by one, what each sets, where that is kept, and
what this driver does of it. `python -m optiscan.sp500 service` prints it; nothing here is sent to a scanner.

`sheet` is the same as plain data, for a service window: every tool with the unit's own values beside it, the steps of a session
that do its work, and for each step what has to be so before it and whether the scanner's last state says that it is so. A
session gives its own (`Session.sheet`); `service --json` prints one from what lies on the disk.

The numbers are those of Fujifilm's `MainteTool.ini`. The requests were read out of Fujifilm's maintenance program and the
scanner's main program on 2026-12-28 (docs/sp500.md, "Calibration and service"): none was seen on the wire. This driver has the
session's calibration, and two measurements as the step `measure` of a session: the LEDs' ran on a scanner (2026-12-28), the
drain voltage's too, and the scanner refused it both times; guard.py has no name
for the others, so they cannot go out."""

from __future__ import annotations

from dataclasses import dataclass

from . import requests as r
from . import unit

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

# What has to be so before a step in which the scanner adjusts itself. The first three are the session's own rules; the last two
# are Fujifilm's, from its maintenance program and its service manual (docs/sp500.md, "Measuring again").
JUST_ON = "the scanner just switched on, and no film taken in since"
WARM = "the light warm"
NO_FILM = "no film in the carrier"
CARRIER = "the automatic carrier in its place, seen by the scanner"
MASKS_OUT = "the carrier's masks taken out"
INITIALISED = "the scanner initialised in this session"


@dataclass(frozen=True)
class Action:
    """A step of a session that does a tool's work, or a part of it."""
    step: str                      # as it is typed in a session
    what: str
    needs: tuple[str, ...] = ()
    seconds: float = 0.0           # what it took on a scanner; for one that never passed, how long the scanner is given
    ran: str = ""                  # what came of it on a scanner


@dataclass(frozen=True)
class Tool:
    number: int
    name: str
    what: str
    kept: str
    here: tuple[str, ...]
    how: str = ""
    shows: tuple[str, ...] = ()    # which of the unit's values belong to it: keys of unit.Record.as_data
    actions: tuple[Action, ...] = ()


SCANNER = (
    Tool(109, "Dark and bright correction",
         "the scanner measures both tables by itself: dark 0x3390, bright 0x3391; in a session 0x311a does dark, bright, offset and the infrared",
         SESSION, (RUN,), "the scanner takes the dark table again by itself",
         actions=(Action("calibrate", "the tables of a session: dark, bright, the sensor's offset, the infrared; gone when the scanner is switched off",
                         (WARM, NO_FILM), 44, "passed on two units"),
                  Action("measure dark", "the dark table alone, taken again for the session (0x3390)", (JUST_ON, WARM, NO_FILM), 30, "sent to no scanner"))),
    Tool(104, "LED light amount adjustment",
         "the scanner finds seven currents by itself (0x3384): red, green, blue, infrared for film and three for the live picture; "
         "kept on 0x33c6 with flag 0x40",
         RECORD, (SHOWN, TRIAL, KNOWN), "the currents and their day; keeping them is not written", ("leds",),
         (Action("measure leds", "the scanner finds the seven currents again and tells them; it keeps nothing",
                 (JUST_ON, WARM, NO_FILM, CARRIER), 22, "ran twice on one unit, 2026-12-28, with the same numbers"),
          Action("currents", "currents typed in for negatives, slides or the live picture, until the next initialising or the switch (0x33bc); "
                 "the scanner keeps nothing for good", (INITIALISED, NO_FILM), 1, "sent to no scanner"),
          Action("table", "the currents the lights flash with now, read from their board (0x3399); nothing is changed",
                 (INITIALISED,), 1, "sent to no scanner"))),
    Tool(153, "CCD adjustment",
         "the scanner finds each by itself: sampling 0x33be, kept by 0x33bf; drain voltage 0x33c0, kept by 0x33c1; offset 0x338f, not kept; "
         "grey pixels 0x338e, the list comes up as a file and is kept on 0x33c6 with flag 0x100",
         RECORD, (SHOWN, TRIAL, KNOWN), "sampling, drain voltage and the count of grey pixels, with their days; "
         "the sampling Fujifilm's program finds only with the carrier off, so it is not written", ("drain", "sampling", "grey"),
         (Action("measure drain", "the scanner finds the sensor's two drain voltages again and tells them; it keeps nothing",
                 (JUST_ON, WARM, NO_FILM, CARRIER, MASKS_OUT), 300,
                 "refused twice on one unit with the masks in, 2026-12-28 (0xf4b5); not tried with them out"),
          Action("measure grey", "the scanner looks for grey pixels and gives the list as a file; it keeps nothing; the lens is left moved (0x338e)",
                 (JUST_ON, WARM, NO_FILM, CARRIER), 60, "sent to no scanner"),
          Action("measure offset", "the sensor's offset, one number; the shutter is left shut (0x338f)", (JUST_ON, WARM, NO_FILM), 15, "sent to no scanner"))),
    Tool(152, "CCD function setting",
         "which of the scanner's own corrections a scan gets: 1 dark, 2 grey pixels, 4 density table, 8 bright",
         COMPUTER, (PER_SCAN,), "`fine --trial --corrections N`; 15 is all four, 11 leaves the density table out. Not tried on a scanner"),
    Tool(108, "CCD data display",
         "frames straight from the sensor with one light, a chosen time and corrections (0x312c, 0x312e, 0x312f); its currents for the session are tool 104's step `currents`",
         NOWHERE, (TRIAL,), "one frame at a time, kept as it came and as a grey picture",
         actions=(Action("sensor", "one frame of 2100 x 1548 with one light and a shot of 1 to 511 ms; the scanner's maintenance mode is entered for it "
                         "and left again, and the calibration is wanted after it", (INITIALISED, NO_FILM), 5, "sent to no scanner"),)),
    Tool(100, "Optical axis adjustment",
         "from a chart: where the axis lies, and the true magnification, taken only from 0.581 to 0.587; kept on 0x33c6 with flag 0x08",
         RECORD, (SHOWN, KEPT), "the magnification and its day", ("optics",)),
    Tool(105, "Spectral calibration",
         "Fujifilm's chart and reference data, worked out on the computer; two colour profiles kept on 0x33c6 with flags 0x200 and 0x400",
         RECORD, (SHOWN, KEPT), "whether the two profiles are there; they serve Fujifilm's colour, not the scanner's data", ("colour",)),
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
         "`status` for the three programs' versions, `service PATH` for the unit's number", ("number",)),
    Tool(163, "Installation information", "the days the unit was sent out, set up and first used", RECORD, (SHOWN,), shows=("shipped", "set_up")),
    Tool(158, "Working information", "the four counters; the scanner keeps the larger of its own and what a computer hands it", RECORD, (SHOWN,),
         shows=("counters",)),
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

CARRIER_TOOLS = (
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

ACTIONS = {action.step: action for tool in (*SCANNER, *CARRIER_TOOLS) for action in tool.actions}


def menu() -> list[str]:
    lines = ["The service of an SP-500, by the tools of Fujifilm's maintenance program. This command sends nothing.",
             "  python -m optiscan.sp500 service PATH    the unit's sheet: a record the scanner gave, or a session's folder",
             "  python -m optiscan.sp500 service --json [PATH]    all of it as data, for a service window", ""]
    for title, tools in (("The scanner", SCANNER), ("The carrier", CARRIER_TOOLS)):
        lines.append(title)
        for tool in tools:
            lines.append(f"  {tool.number:>3}  {tool.name}")
            lines.append(f"       {tool.what}")
            here = ", ".join(("the rest of " if state == KNOWN and TRIAL in tool.here else "") + WORDS[state] for state in tool.here)
            lines.append(f"       kept {tool.kept}; here: {here}" + (f" ({tool.how})" if tool.how else ""))
            for action in tool.actions:
                lines.append(f"       step `{action.step}`, {action.seconds:g} s: {action.what}. Before it: {'; '.join(action.needs)}. "
                             f"On a scanner: {action.ran}")
        lines.append("")
    return lines[:-1]


def met(need: str, state: r.State | None, just_on: bool | None = None) -> bool | None:
    """Whether a need of an action holds, by the scanner's last state; None where that does not tell. `just_on` is the session's
    own knowledge: it began with the scanner just switched on and took no film in."""
    if need == JUST_ON:
        return just_on
    if need == INITIALISED:
        return None  # the state does not tell; the session knows
    if state is None:
        return None
    carrier = r.Carrier(state.carrier)
    seen = carrier.known and not carrier.lost
    if need == WARM:
        return state.ready
    if need == NO_FILM:
        return carrier.film == 0
    if need == CARRIER:
        return seen and carrier.automatic and carrier.seated
    if need == MASKS_OUT:
        return carrier.mask == 0 if seen and carrier.automatic else None
    raise ValueError(f"no such need: {need}")


def _found(step: str, numbers: tuple[int, ...], record: unit.Record | None) -> dict:
    """What a measurement gave, beside what the unit keeps."""
    def against(kept: tuple[int, ...], scale: int) -> list:
        return [None if old == 0xFFFF else (new - old) / scale if scale > 1 else new - old for new, old in zip(numbers, kept, strict=True)]

    if step == "measure leds":
        return {"names": list(unit.LED_NAMES), "mA": [value / 10 for value in numbers],
                "at_limit": [name for name, value, limit in zip(unit.LED_NAMES, numbers, unit.LED_LIMITS, strict=True) if value >= limit],
                "against_kept_mA": against(record.leds, 10) if record else None}
    if step != "measure drain":
        return {"values": list(numbers)}
    return {"values": list(numbers), "against_kept": against(record.drain, 1) if record else None}


def sheet(record: unit.Record | None = None, carrier: unit.Carrier | None = None, state: r.State | None = None,
          measured: dict[str, tuple[int, ...]] | None = None, just_on: bool | None = None,
          currents: dict[str, tuple[int | None, ...]] | None = None) -> dict:
    """Everything a service window shows, as plain data that goes into JSON as it is. `record` and `carrier`: what the unit and its
    carrier keep (unit.py). `state`: the scanner's last, in a session. `measured`: what the session's `measure` found, by the
    names of requests.MEASURES. `just_on`: as in `met`. `currents`: what the session's `currents` set, by the names of requests.SETS. An action is `ready` when every need of it is known to hold, not ready when
    one is known not to, and None when the state does not tell."""
    values = record.as_data() if record else None
    now = None
    if state is not None:
        at = r.Carrier(state.carrier)
        seen = at.known and not at.lost
        now = {"carrier": {"seen": seen, "lost": at.lost, "automatic": at.automatic if seen else None, "seated": at.seated if seen else None,
                           "mask": at.mask if seen else None, "mask_name": r.MASKS.get(at.mask, str(at.mask)) if seen else None,
                           "film": at.film, "film_name": r.FILM.get(at.film, str(at.film)), "bytes": state.carrier.hex()},
               "currents_set": {name: [None if value is None else value / 10 for value in values] for name, values in (currents or {}).items()},
               "light_warm": state.ready, "calibration_wanted": state.calibration_wanted, "box": state.box}
    tools = []
    for part, listed in (("scanner", SCANNER), ("carrier", CARRIER_TOOLS)):
        for tool in listed:
            actions = []
            for action in tool.actions:
                needs = [{"need": need, "met": met(need, state, just_on)} for need in action.needs]
                told = [need["met"] for need in needs]
                name = action.step.removeprefix("measure ")
                actions.append({"step": action.step, "what": action.what, "seconds": action.seconds, "ran": action.ran, "needs": needs,
                                "ready": False if False in told else None if None in told else True,
                                "found": _found(action.step, measured[name], record) if measured and name in measured else None})
            tools.append({"part": part, "number": tool.number, "name": tool.name, "what": tool.what, "kept": tool.kept,
                          "here": list(tool.here), "how": tool.how,
                          "values": {name: values[name] for name in tool.shows} if values else None, "actions": actions})
    return {"unit": values, "carrier": carrier.as_data() if carrier else None, "state": now, "tools": tools, "words": dict(WORDS)}
