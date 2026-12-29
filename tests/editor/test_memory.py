"""app/system/memory.py: what the program takes, the limit the person sets, and what is let go to stay under it."""

import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from app.scans import dust, openscan, orient
from app.system import memory
from optiscan.picture import threads

ROOT = Path(__file__).resolve().parents[2]
GB = memory.GB


class Numbers(unittest.TestCase):
    def test_what_is_taken_follows_what_is_held(self):
        before = memory.used()
        self.assertGreater(before, 5 << 20)
        self.assertLess(before, memory.total())
        held = np.ones(300 << 20, dtype=np.uint8)
        self.assertGreater(memory.used() - before, 250 << 20)
        del held
        memory.hand_back()
        self.assertLess(memory.used() - before, 100 << 20)

    @unittest.skipUnless(sys.platform == "darwin", "the allocator of macOS")
    def test_freed_blocks_are_handed_back(self):
        memory.hand_back()
        before = memory.used()
        blocks = [np.ones((40 + k) << 20, dtype=np.uint8) for k in range(12)]
        del blocks
        memory.hand_back()
        self.assertLess(memory.used() - before, 60 << 20)

    def test_the_limit_is_held_to_its_bounds(self):
        with mock.patch.object(memory, "total", return_value=24 * GB):
            self.assertEqual(memory.bounds(), (2, 24, 12))
            for chosen, limit in ((None, 12), (6, 6), (1, 2), (100, 24), ("8", 12), (True, 12), (float("nan"), 12), (3.5, 3.5)):
                self.assertEqual(memory.limit_of(chosen), int(limit * GB), chosen)
        with mock.patch.object(memory, "total", return_value=2 * GB):
            self.assertEqual(memory.bounds(), (2, 2, 2))


class Look(unittest.TestCase):
    """Keeper.look with the numbers made up: `now` is what the program takes, `freed` how much of it the allocator keeps."""

    def setUp(self):
        self.now, self.freed, self.clock, self.handed = 1 * GB, 0, 0.0, 0
        for target, name, value in ((memory, "used", lambda: self.now), (memory, "hand_back", self.hand_back),
                                    (memory, "total", lambda: 16 * GB), (memory.time, "process_time", lambda: self.clock)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.keeper = memory.Keeper(lambda: 4)

    def hand_back(self):
        self.now, self.freed, self.handed = self.now - self.freed, 0, self.handed + 1

    def works(self):
        self.clock += 2.0

    def test_nothing_is_handed_back_while_the_program_works_and_all_of_it_when_it_rests(self):
        self.now, self.freed = 3 * GB, 2 * GB
        for _ in range(5):
            self.works()
            self.keeper.look()
        self.assertEqual(self.handed, 0)
        for _ in range(3):
            self.keeper.look()
        self.assertEqual((self.handed, self.now), (1, 1 * GB))
        for _ in range(10):  # nothing new gathered: not again and again
            self.keeper.look()
        self.assertEqual(self.handed, 1)

    def test_a_little_that_gathered_after_a_handing_back_over_the_limit_goes_at_rest_too(self):
        self.now, self.freed = 5 * GB, GB // 2
        self.works()
        self.keeper.look()
        self.assertEqual((self.handed, self.keeper.short), (1, True))
        self.now, self.freed = 3 * GB, 2 * GB  # the work let go of what it held
        for _ in range(3):
            self.keeper.look()
        self.assertEqual((self.handed, self.now), (2, 1 * GB))

    def test_over_the_limit_it_is_handed_back_at_once(self):
        self.now, self.freed = 5 * GB, 3 * GB
        self.works()
        self.keeper.look()
        self.assertEqual((self.handed, self.now, self.keeper.short), (1, 2 * GB, False))

    def test_what_can_be_made_again_goes_in_its_order_until_there_is_room(self):
        gone = []

        def spare(name, size):
            def let_go(short):
                if not short or name in gone:
                    return False
                gone.append(name)
                self.now -= size
                return True
            return let_go

        for name in ("pictures", "model", "more"):
            self.keeper.spare(spare(name, GB))
        self.now = 5 * GB + GB // 2
        self.keeper.look()
        self.assertEqual(gone, ["pictures", "model"])
        self.assertFalse(self.keeper.short)
        self.now = 9 * GB
        self.keeper.look()
        self.assertTrue(self.keeper.short)

    def test_the_room_counts_what_the_allocator_keeps_as_free(self):
        self.now, self.freed = 4 * GB, 2 * GB
        self.assertEqual(self.keeper.room(GB), GB)
        self.now, self.freed = 6 * GB, 0
        self.assertEqual(self.keeper.room(GB), 0)

    def test_fewer_frames_are_made_side_by_side_when_there_is_little_room(self):
        with mock.patch.object(memory, "keeper", self.keeper), mock.patch.object(openscan.os, "cpu_count", return_value=8):
            self.assertEqual(openscan.workers(200 << 20), 4)
            self.now = 4 * GB - (450 << 20)
            self.assertEqual(openscan.workers(200 << 20), 2)
            self.now = 9 * GB
            self.assertEqual(openscan.workers(200 << 20), 1)


class LetGo(unittest.TestCase):
    def test_the_model_stays_between_repairs_and_goes_when_it_has_rested(self):
        with mock.patch.object(dust, "_lama", object()), mock.patch.object(dust, "_lama_used", 1000.0), mock.patch.object(dust, "_lama_done", False), \
                mock.patch.object(dust.time, "monotonic") as now:
            now.return_value = 1000.0 + dust.LAMA_WAITS + 1
            self.assertFalse(dust.let_lama_go())
            now.return_value = 1000.0 + dust.LAMA_WAITS - 1
            self.assertFalse(dust.let_lama_go(True))
            now.return_value = 1000.0 + dust.LAMA_WAITS + 1
            self.assertTrue(dust.let_lama_go(True))
            self.assertIsNone(dust._lama)
            self.assertFalse(dust.let_lama_go(True))

    def test_after_an_export_the_model_goes_soon_unless_it_is_asked_again(self):
        with mock.patch.object(dust, "_lama", object()), mock.patch.object(dust, "_lama_used", 1000.0), mock.patch.object(dust, "_lama_done", False), \
                mock.patch.object(dust, "_lama_chip", None), mock.patch.object(dust.time, "monotonic", return_value=1000.0) as now:
            dust.lama_done()
            self.assertFalse(dust.let_lama_go())
            dust.lama()  # another repair
            now.return_value = 1000.0 + dust.LAMA_WAITS + 1
            self.assertFalse(dust.let_lama_go())
            dust.lama_done()
            self.assertTrue(dust.let_lama_go())

    def test_the_model_that_turns_the_frames_goes_when_it_has_rested(self):
        with mock.patch.object(orient, "_session", object()), mock.patch.object(orient, "_used", 1000.0), mock.patch.object(orient.time, "monotonic") as now:
            now.return_value = 1000.0 + orient.RESTS - 1
            self.assertFalse(orient.let_go())
            now.return_value = 1000.0 + orient.RESTS
            self.assertTrue(orient.let_go())
            self.assertIsNone(orient._session)
            self.assertFalse(orient.let_go())

    def test_the_pieces_of_a_repair_go_when_it_has_ended_and_not_before(self):
        marks = SimpleNamespace(shared={"crops": {1: b"png"}}, job={"running": True, "at": time.monotonic() - dust.PIECES_REST - 1})
        with mock.patch.object(dust, "_open", {Path("a"): marks}):
            self.assertFalse(dust.let_pieces_go())
            marks.job["running"] = False
            self.assertTrue(dust.let_pieces_go())
            self.assertEqual(marks.shared["crops"], {})
            self.assertFalse(dust.let_pieces_go())

    def test_blocks_are_made_one_at_a_time_when_memory_is_short_with_the_same_result(self):
        import threading
        lock, now, most = threading.Lock(), [0], [0]

        def work(k):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            memory.time.sleep(0.01)
            with lock:
                now[0] -= 1
            return k * k

        with mock.patch.object(threads, "tight", lambda: True):
            self.assertEqual(list(threads.in_order(work, range(12))), [k * k for k in range(12)])
        self.assertEqual(most[0], 1)


if __name__ == "__main__":
    unittest.main()
