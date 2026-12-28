"""What may be sent to an SP-500: every request by name, addressee and step; nothing else leaves this driver.

As on the Plustek models (optiscan/plustek/chip/usbio.py), reading is always open, and whatever moves, lights, switches or writes
belongs to a step that the caller names for the time it takes (`Client.step`). A code that is not listed is refused in
every step: the scanner has some that nobody has understood, and some that erase and write its programs.

The programs in the scanner are out of reach four times over: the loader's codes for them are not listed; the pipe they
would go by is never written to (link.py); the carrier is given an empty table of versions, so it finds nothing to
update; and when a carrier asks for its program all the same (0x3125), it gets no answer.
"""

from __future__ import annotations

import struct

from . import message as m
from .message import Message
from .requests import (
    KEEP,
    LIGHTS,
    LONGEST_SHOT,
    MOST,
    SENSOR_LINES,
    SENSOR_WIDTH,
    is_trial,
    measure,
    plain,
)

ALWAYS = "read"
STEPS = {
    "start": "start the application of a scanner just switched on (USB goes and comes back)",
    "power": "power, carrier, the unit's files, the light warming up",
    "calibrate": "the calibration without film, 45 s",
    "measure": "the scanner finds its LEDs' currents, its sensor's drain voltage or offset, or its dark table again; it is not told to keep them",
    "currents": "LED currents until the scanner is initialised again or switched off; nothing is kept for good",
    "table": "the lights' board tells the currents it flashes with; nothing is changed",
    "sensor": "frames straight from the sensor, in the scanner's maintenance mode, which is left again",
    "film": "take a strip in, find its frames, preview them",
    "frames": "focus and scan the frames",
    "trial": "a fine scan with fields set as nobody was seen to set them",
    "eject": "give the strip back",
    "off": "switch off",
}

_REQUESTS = {  # code: addressee, step
    m.VERSIONS: (m.LOADER, ALWAYS),
    m.START_APPLICATION: (m.LOADER_START, "start"),
    m.POWER_ON: (m.MAIN, "power"),
    m.CARRIER_ON: (m.MAIN, "power"),
    m.CARRIER_FEED: (m.MAIN, "power"),
    m.MODE: (m.MAIN, "power"),
    m.INITIALISE: (m.MAIN, "power"),
    m.ENGINE_START: (m.MAIN, "power"),
    m.CALIBRATE: (m.MAIN, "calibrate"),
    m.MEASURE_LEDS: (m.MAIN, "measure"),
    m.MEASURE_DRAIN: (m.MAIN, "measure"),
    m.SET_LEDS: (m.MAIN, "currents"),
    m.MAINTENANCE_MODE: (m.MAIN, "sensor"),
    m.FRAMES_BEGIN: (m.MAIN, "sensor"),
    m.FRAME_GET: (m.MAIN, "sensor"),
    m.FRAMES_END: (m.MAIN, "sensor"),
    m.READ_LEDS: (m.MAIN, "table"),
    m.MEASURE_OFFSET: (m.MAIN, "measure"),
    m.MEASURE_DARK: (m.MAIN, "measure"),
    m.MEASURE_GREY: (m.MAIN, "measure"),
    m.LIVE_START: (m.MAIN, "film"),
    m.LIVE_GET: (m.MAIN, "film"),
    m.LIVE_END: (m.MAIN, "film"),
    m.TAKE_FILM: (m.MAIN, "film"),
    m.SET_FRAME: (m.MAIN, "film"),
    m.PREVIEW: (m.MAIN, "film"),
    m.FOCUS: (m.MAIN, "frames"),
    m.FINE: (m.MAIN, "frames"),
    m.EJECT: (m.MAIN, "eject"),
    m.ENGINE_STOP: (m.MAIN, "eject"),
    m.POWER_OFF: (m.MAIN, "off"),  # not reading, though it has the look of a question: it did switch a scanner off
}
_ANSWERS = {  # code: sender; what the scanner itself asked for
    m.reply_to(m.TIME): m.CLOCK,
    m.reply_to(m.TIME_FOR): m.CLOCK,
    m.reply_to(m.UPLOAD): m.SCAN_PROGRAM,
}


class Refused(Exception):
    """Not sent."""


def check(message: Message, steps: frozenset[str] | set[str]) -> None:
    """Raise Refused unless `message` may go while `steps` are open."""
    code = message.code
    if code in (m.RESOLVE, m.NOTIFY):
        if (message.sender, message.to) != (m.ROUTER, m.OUR_GATEWAY):
            raise Refused(f"not sent: {message}")
        return
    if code in _ANSWERS:
        if message.sender != _ANSWERS[code]:
            raise Refused(f"not sent: {message}")
        return
    if code not in _REQUESTS:
        raise Refused(f"not sent, this driver has no use for the code: {message}")
    to, step = _REQUESTS[code]
    if (message.sender, message.to) != (m.SCAN_PROGRAM, to):
        raise Refused(f"not sent, wrong address: {message}")
    if code == m.MAINTENANCE_MODE and not any(message.body[4:]) and steps & {"sensor", "eject", "off"}:
        return  # leaving the mode: whenever the scanner is left
    if step != ALWAYS and step not in steps:
        raise Refused(f"not sent, it belongs to the step \"{step}\" ({STEPS[step]}), which was not asked for: {message}")
    if code == m.CARRIER_ON and any(message.body[4:]):
        raise Refused("not sent: a table of versions that is not empty makes the carrier ask for a new program")
    if code in (m.MEASURE_LEDS, m.MEASURE_DRAIN, m.MEASURE_OFFSET, m.MEASURE_DARK, m.MEASURE_GREY, m.READ_LEDS) and message.body != measure(code):
        raise Refused("not sent: a measurement is asked for with who asks and the engine, and what Fujifilm's program adds, nothing more")
    if code == m.MAINTENANCE_MODE and message.body[4:] not in (bytes(4), b"\0\0\0\2"):
        raise Refused("not sent: the maintenance mode is entered with 2, the engine alone told, and left with 0")
    if code in (m.FRAME_GET, m.FRAMES_END) and message.body != plain():
        raise Refused("not sent: a frame is asked for, and their end, with who asks and the main object, and nothing more")
    if code == m.FRAMES_BEGIN:
        if len(message.body) != 60:
            raise Refused("not sent: frames are asked for with fourteen words")
        words = struct.unpack(">14I", message.body[4:])
        mode = words[9]
        if (words[0] > 15 or words[1:4] != (0, 0, SENSOR_WIDTH) or mode > 2 or words[4] != SENSOR_LINES[mode] or words[5] not in (1, 2, 3)
                or words[6:9] != (0, 0, 1) or words[10] or not 1 <= words[11] <= LONGEST_SHOT or words[12] or words[13] not in LIGHTS.values()):
            raise Refused("not sent: frames are asked for as Fujifilm's window of the sensor's data does, the whole window, a shot of 1 to 511 ms")
    if code == m.SET_LEDS:
        if len(message.body) != 28 or message.body[:4] != struct.pack(">2H", m.SCAN_PROGRAM, m.ENGINE):
            raise Refused("not sent: currents go as who asks, the engine and twelve words")
        words = struct.unpack(">12H", message.body[4:])
        if words[11] or any(word != KEEP and word > MOST[at % 4] for at, word in enumerate(words[:11])):
            raise Refused("not sent: a current over what Fujifilm's own program lets be typed (30, 20, 20, 30 mA)")
        if all(word == KEEP for word in words[:11]):
            raise Refused("not sent: no current to set")
    if code == m.FINE and len(message.body) != 0x64:
        raise Refused(f"not sent: a fine scan of {len(message.body)} bytes")
    if code == m.FINE and is_trial(message.body) and "trial" not in steps:
        raise Refused(f"not sent, it belongs to the step \"trial\" ({STEPS['trial']}), which was not asked for: {message}")
    if code == m.INITIALISE and not any(message.body[4:]):
        raise Refused("not sent: this request hands the unit its own counters and date back (requests.UnitRecord), and these are zeros")
    if code == m.INITIALISE and message.body[12:28] == b"\xff" * 16:
        raise Refused("not sent: counters of all ones are Fujifilm's for a unit without a record, and what the scanner keeps of them is not known")
