"""Check the motor stop on the scanner: run the vendor's cold start with a
holder in and send the motor stop of optiscan/plustek/chip/sequence.py half a second into
the start-up move, which is harmless when run in full. Prints how reg 0x101
goes afterwards. The scanner has to be switched off and on after this.

    python tools/trials/stop_test.py [SECONDS_INTO_THE_MOVE]
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from optiscan.plustek.sequences import start  # noqa: E402
from optiscan.plustek.driver import vendor_app_running  # noqa: E402
from optiscan.plustek.chip.sequence import MOTORENB, REG_STATUS, Aborted  # noqa: E402
from optiscan.plustek.chip.usbio import UsbIo  # noqa: E402


class Interrupted(start.ColdStart):
    stop_after = 0.5

    def run_motor(self, time_limit, watch=None):
        return super().run_motor(
            time_limit, lambda status, seconds: "stop test" if seconds >= self.stop_after else None
        )


def main() -> int:
    rq = start.BREQUEST
    if vendor_app_running():  # the same check as the command line's: QuickScan Plus must be quit, and `ps` must answer
        print("QuickScan Plus is running (or the process list cannot be read); quit it first.", file=sys.stderr)
        return 3
    io = UsbIo.open()
    try:
        state = (io.read_gpio(rq), io.read_reg(0x01, rq), io.read_reg(0x03, rq), io.read_reg(0x101, rq))
        reason = start.cold_state_problem(*state)
        if reason is None and state[3] != 0x48:
            reason = "no holder at the slot: there would be no move to stop"
        if reason:
            print(f"nothing sent: {reason}", file=sys.stderr)
            return 7
        io.open_like_vendor()
        time.sleep(start.PAUSE_AFTER_OPEN)
        run = Interrupted(io)
        if len(sys.argv) > 1:
            run.stop_after = float(sys.argv[1])
        t0 = time.monotonic()
        try:
            run.run()
        except Aborted as e:
            print(f"aborted as planned: {e}")
        else:
            print("the move was not interrupted", file=sys.stderr)
            return 1
        stopped_at = time.monotonic()
        trail, last = [], None
        while time.monotonic() - stopped_at < 3.0:
            v = io.read_reg(REG_STATUS, rq)
            if v != last:
                trail.append("%02x at +%.3f s" % (v, time.monotonic() - stopped_at))
                last = v
        print("reg 0x101 before the stop: " + "  ".join(f"{v:02x} ({where})" for where, v in run.status))
        print("reg 0x101 after the stop:  " + "  ".join(trail))
        print("motor bit after 3 s: " + ("SET" if last & MOTORENB else "clear"))
        print("after: " + " ".join(f"{r:03x}={io.read_reg(r, rq):02x}" for r in (0x01, 0x02, 0x09, 0x0F, 0x31, 0x32, 0x100, 0x101)))
        return 0
    finally:
        io.close()


if __name__ == "__main__":
    sys.exit(main())
