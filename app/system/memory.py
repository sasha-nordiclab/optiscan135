"""How much memory the program takes, and the limit the person sets for it (Settings › General, "Memory").

Measured 2026-12-25 on macOS 27: the editor lets everything go when a scan is closed (20 MB alive in Python and numpy after a
7200 dpi scan), but the system's allocator keeps freed blocks for the next asking, 2 to 6 GB of them, and gives them back only
when it is made to. So a thread here (Keeper) looks once a second:

  the program rests   what the allocator keeps is handed back (hand_back); work goes on at full speed, because nothing is
                      handed back between two steps of it while there is room
  a while unused      what nobody has asked for lately is let go whatever the limit (each of Keeper.spares knows its own time)
  over the limit      handed back at once, and when that is not enough, what can be made again is let go, in the order it
                      was named (Keeper.spare): pictures kept for the page, then the model of the dust repair when it rests
  no room left        less is done side by side (room(), asked by openscan.workers and threads.in_order)

The limit is an aim, not a wall: one very large frame may take the program over it for a moment. It is about this process;
the window's page is drawn by a process of the system.
"""

from __future__ import annotations

import ctypes
import gc
import os
import sys
import threading
import time

GB = 1 << 30
LEAST = 2 * GB  # less than this and the work itself does not fit (the repair's model and one frame)
KEPT = 50 << 20  # over the limit: what must have gathered since the last time before it is handed back again
EVERY = 1.0  # seconds between two looks
REST = 3  # looks in a row with next to no work before the program is taken to rest
WORK = 0.15  # of one processor core: below this it does next to nothing


def total() -> int:
    """The memory of this computer, in bytes; 8 GB when it cannot be told."""
    try:
        if sys.platform == "win32":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [(k, ctypes.c_uint64) for k in "abcdefg"]
            s = Status(length=ctypes.sizeof(Status))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                return int(s.a)
        else:
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        pass
    return 8 * GB


def used() -> int:
    """What this program takes now, in bytes, as the system counts it (on a Mac "Memory" in Activity Monitor); 0 when it cannot be told."""
    try:
        if sys.platform == "darwin":
            numbers = (ctypes.c_uint64 * 64)()  # rusage_info_v0: 16 bytes of uuid, then the numbers; the eighth is ri_phys_footprint
            return int(numbers[9]) if _library("/usr/lib/libproc.dylib").proc_pid_rusage(os.getpid(), 0, numbers) == 0 else 0
        if sys.platform == "win32":
            class Counters(ctypes.Structure):
                _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [(k, ctypes.c_size_t) for k in "abcdefghi"]
            c, k = Counters(size=ctypes.sizeof(Counters)), ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
            return int(c.i) if k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.size) else 0  # i: PrivateUsage
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError, IndexError):
        return 0


_libraries: dict = {}


def _library(name):
    if name not in _libraries:
        _libraries[name] = ctypes.CDLL(name)
    return _libraries[name]


def hand_back() -> None:
    """Freed memory given back to the system. macOS keeps large freed blocks in a queue of a fixed number of places and has no
    call that empties it (malloc_zone_pressure_relief gives nothing back); as many small blocks as it has places, taken and
    freed, push the large ones out. 256 were enough for 5 GB on macOS 27, in 0.1 s. Linux has a call for it, Windows gives large
    blocks back by itself."""
    try:
        if sys.platform == "darwin":
            c = _library(None)
            c.malloc.restype, c.malloc.argtypes, c.free.argtypes = ctypes.c_void_p, [ctypes.c_size_t], [ctypes.c_void_p]
            blocks = [c.malloc((64 << 10) + (k << 14)) for k in range(256)]
            for b in blocks:
                c.free(b)
        elif sys.platform.startswith("linux"):
            _library(None).malloc_trim(0)
    except (OSError, AttributeError):  # another C library: nothing is handed back sooner than it does itself
        pass


def bounds() -> tuple[int, int, int]:
    """(the least limit, the most, the one that holds when nothing is chosen), in whole GB."""
    most = max(LEAST // GB, round(total() / GB))
    return LEAST // GB, most, max(LEAST // GB, most // 2)


def limit_of(chosen) -> int:
    """The limit in bytes for what the settings say ("memory", in GB)."""
    least, most, usual = bounds()
    if isinstance(chosen, bool) or not isinstance(chosen, (int, float)) or chosen != chosen:
        chosen = usual
    return int(min(max(chosen, least), most) * GB)


class Keeper:
    """The one look a second. `chosen()`: what the settings say now."""

    def __init__(self, chosen=lambda: None):
        self.chosen = chosen
        self.spares: list = []
        self.level = used()  # after the last handing back: over the limit, what gathers above it is worth another
        self.busy = False  # whether it has worked since it last handed back at rest
        self.still, self.worked = 0, time.process_time()
        self.short = False  # whether the last look found it over the limit (threads.tight)
        self.thread = None

    def spare(self, let_go) -> None:
        """`let_go(short)`: called every look, `short` when the program is over its limit; lets go what can be made again and is not in
        use, and says whether it did. Called in the order they were named, until there is room."""
        self.spares.append(let_go)

    def limit(self) -> int:
        return limit_of(self.chosen())

    def room(self, wanted: int) -> int:
        """How many of `wanted` bytes there is room for below the limit. What the allocator keeps is handed back first when there
        seems to be less, because it counts as taken."""
        left = self.limit() - used()
        if left < wanted:
            hand_back()
            left = self.limit() - used()
        return max(0, min(left, wanted))

    def look(self) -> None:
        now, limit = used(), self.limit()
        worked = time.process_time()
        self.still = self.still + 1 if worked - self.worked < WORK * EVERY else 0
        self.worked = worked
        self.busy = self.busy or not self.still
        rests = self.busy and self.still >= REST  # once after every work
        if rests or now > max(limit, self.level + KEPT):
            hand_back()
            self.level = now = used()
            self.busy = self.busy and not rests
        for let_go in self.spares:
            if let_go(now > limit):
                gc.collect()
                hand_back()
                self.level = now = used()
        self.level = min(self.level, now)
        self.short = now > limit

    def start(self) -> None:
        if self.thread is not None:
            return

        def run():
            while True:
                time.sleep(EVERY)
                try:
                    self.look()
                except Exception as e:  # memory is looked after or it is not: the program goes on
                    print(f"memory: {type(e).__name__}: {e}", file=sys.stderr, flush=True)

        self.thread = threading.Thread(target=run, daemon=True, name="optiscan-memory")
        self.thread.start()


keeper = Keeper()
