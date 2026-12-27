"""A thread of its own for what is done with the lines of a pass once they are read: the files, the log of the transfers,
the picture of the page (optiscan/plustek/driver.py, Driver._recorded).

A scanner whose lines are not taken in time fills its buffer, and a 135i's holder then ended elsewhere (docs/protocol.md,
"An infrared pass read too slowly"). A write to a file now and then takes 0.3 s and more, whatever its size, and used to
hold up the next read. Here the thread that reads gives the lines away and reads on. What is sent to the scanner, and in
what order, does not change.
"""

from __future__ import annotations

import threading
from collections import deque

PATIENCE = 0.02  # seconds the reading waits for the work on the lines just read: at 8.4 MB/s a read has 59 ms, a third of it for the transfer
ROOM = 128 * 2**20  # bytes waiting at most: 7 s of the quickest pass of a 135i, whose lines are made twice as wide


class Behind:
    """`do(number, data)` for every piece of data `put`, in their order, in one thread. As long as it keeps up, `put`
    returns when the piece is done with, as if there were no thread: whoever ends the pass from inside `do` ends it before the
    next read. Only when a piece takes longer than PATIENCE does the reading go on without it, until the thread has
    caught up. With ROOM bytes waiting `put` waits for room, and the scanner waits as it did before.

    An exception in `do` is raised by the `put` that waits for it, or by the next one; nothing is done with the pieces after
    it. `log` (runlog.Logged): its lines are kept in memory from the first piece of a pass to the last, and written here."""

    def __init__(self, do, log=None):
        self._do, self._log = do, log
        self._todo, self._bytes = deque(), 0  # the piece being worked on is the first of them
        self._failed, self._said, self._ended = None, False, False
        self._changed = threading.Condition()
        self._thread = threading.Thread(target=self._work, name="lines of a pass", daemon=True)
        self._thread.start()

    def put(self, number: int, data: bytes, last: bool = False) -> None:
        """`last`: the last piece of a pass. The scanner has nothing left to give, so all is waited for: what goes wrong with
        the lines of a pass ends that pass, and the next one begins with nothing waiting."""
        if self._log and not last:
            self._log.hold()
        try:
            with self._changed:
                late = bool(self._todo)
                self._changed.wait_for(lambda: self._failed or not self._todo or self._bytes + len(data) <= ROOM)
                self._raise()
                self._todo.append((number, data))
                self._bytes += len(data)
                self._changed.notify_all()
                if last or not late:
                    self._changed.wait_for(lambda: self._failed or not self._todo, None if last else PATIENCE)
                self._raise()
        except BaseException:
            self.log_on()
            raise
        if last:
            self.log_on()

    def _raise(self) -> None:
        if self._failed:
            self._said = True
            raise self._failed

    def log_on(self) -> None:
        """The pass is over or is being ended: the log is written line by line again."""
        if self._log:
            self._log.release()

    def close(self) -> None:
        """Waits until everything put is done (after a failure: dropped) and the thread has ended."""
        with self._changed:
            self._ended = True
            self._changed.notify_all()
        self._thread.join()
        self.log_on()

    @property
    def unsaid(self) -> BaseException | None:
        """After `close`: a failure no `put` has raised, because the pass was ended before it."""
        return None if self._said else self._failed

    def _work(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._todo or self._ended)
                if not self._todo:
                    return
                piece = self._todo[0]
            failed = self._failed
            if not failed:
                try:
                    self._do(*piece)
                except BaseException as e:  # raised where the pass is read
                    failed = e
            if self._log:
                self._log.write_held()
            with self._changed:
                self._failed = failed
                self._bytes -= len(piece[1])
                self._todo.popleft()
                del piece
                self._changed.notify_all()
