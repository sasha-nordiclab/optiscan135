"""The passes of a frame joined into one (app/joins.py): what is on the disk while and after it is done."""

import json
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "app")]
import joins  # noqa: E402
sys.path.insert(0, str(ROOT / "tools"))
import merge  # noqa: E402
sys.path.remove(str(ROOT / "tools"))  # it has a dust.py of its own

W, LINES = 5184, 1400


class FilesLetGo(unittest.TestCase):
    def test_a_pass_is_no_longer_open_when_it_is_removed(self):
        """Windows does not remove a file that is mapped: the join of two exposures ended with WinError 32 there (issue 26)."""
        rng, opened, still = np.random.default_rng(1), {}, []
        picture = np.repeat(rng.normal(9000, 900, (LINES, W // 4, 3)), 4, axis=1)
        load, remove = merge.bt.load, joins.atomic.remove

        def loading(path, *args):
            data = load(path, *args)
            whole = data
            while isinstance(whole.base, np.ndarray):
                whole = whole.base
            opened[Path(path).name] = weakref.ref(whole.base)  # the mapping itself
            return data

        def removing(path, **kwargs):
            still.extend(name for name, ref in opened.items() if name == Path(path).name and ref() is not None)
            remove(path, **kwargs)

        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            passes = [{"frame": 1, "pass_of_frame": i, "exposure": i + 1, "lines": LINES} for i in range(2)]
            for n in (1, 2):
                np.clip(picture + rng.normal(0, 60, picture.shape), 0, 65535).astype("<u2").tofile(d / f"frame-{n}.raw")
            (d / "passes.json").write_text(json.dumps({"passes": passes}))
            with mock.patch.object(merge.bt, "load", loading), mock.patch.object(joins.atomic, "remove", removing):
                said = joins.join_passes(d, passes, 1)
            self.assertEqual((said[0]["joined"], said[0]["placed"], sorted(p.name for p in d.iterdir())), (2, ["fine"], ["part-1.raw", "passes.json"]))
        self.assertEqual((sorted(opened), still), (["frame-1.raw", "frame-2.raw"], []))


if __name__ == "__main__":
    unittest.main()
