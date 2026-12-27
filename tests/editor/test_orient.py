"""The turn of frames by a model (app/scans/orient.py) and Scan.upright / turn_upright in app/scans/openscan.py: with a stub in place of
the model that answers from where the bright band of a made-up picture is."""

import json
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.scans import openscan, orient
from tests.editor.test_dustexport import Bed

ROOT = Path(__file__).resolve().parents[2]
openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread


def lying(k, h=120, w=160):
    """A picture with a bright band at its top, turned k quarter turns counter-clockwise: how it can lie."""
    a = np.full((h, w, 3), 30, np.uint8)
    a[: h // 5] = 250
    return np.ascontiguousarray(np.rot90(a, k))


def sure_logits(k, p=0.99):
    out = np.zeros(4)
    out[k] = np.log(p * 3 / (1 - p))
    return out


def scorer(p=0.99):
    """In place of the model: the class is the side the bright band is on (top 0, left 1, bottom 2, right 3)."""
    def score(batch):
        out = []
        for x in batch:
            m = x.mean(axis=0)
            sides = [m[:48].mean(), m[:, :48].mean(), m[-48:].mean(), m[:, -48:].mean()]
            out.append(sure_logits(int(np.argmax(sides)), p))
        return np.array(out)
    return score


class Turn(unittest.TestCase):
    def test_each_way_a_picture_lies_gives_the_turn_that_puts_it_upright(self):
        for k in range(4):
            degrees, confidence = orient.turn(lying(k), scorer())
            self.assertEqual(degrees, 90 * k, k)  # clockwise, as the editor's rotation
            self.assertGreater(confidence, 0.98)
            upright = np.rot90(lying(k), -degrees // 90)  # what the editor does with the rotation
            self.assertTrue((upright[:20] > 200).all() and (upright[-20:] < 100).all())

    def test_the_four_answers_must_agree(self):
        degrees, _ = orient.turn(lying(1), lambda batch: np.array([sure_logits(0)] * 4))  # whatever the turn, "upright"
        self.assertIsNone(degrees)

    def test_the_mean_probability_must_reach_ninety_percent(self):
        self.assertEqual(orient.turn(lying(2), scorer(0.93))[0], 180)
        degrees, confidence = orient.turn(lying(2), scorer(0.85))
        self.assertIsNone(degrees)
        self.assertAlmostEqual(confidence, 0.85, places=2)

    def test_the_model_file_is_beside_the_dust_model(self):
        self.assertEqual(orient.MODEL.parent, orient.dust.MODEL.parent)


class Turning(Bed):
    def pictures(self, ks):
        """The small render of frame n as `ks` says it lies (default 0), 0..1 floats."""
        return mock.patch.object(openscan.Scan, "render", lambda s, n, d, *a, **k: lying(ks.get(n, 0)) / 255.0)

    def run_with_model(self, ks, undo=False):
        with self.pictures(ks), mock.patch.object(orient, "available", return_value=True), mock.patch.object(orient, "run", scorer()):
            return self.scan.turn_upright(undo)

    def rotation(self, n):
        return self.scan.settings(n)["rotation"]

    def test_frames_nobody_turned_are_put_upright_when_the_scan_opens(self):
        ks = {n: 1 for n in self.scan.density}  # every frame lies a quarter turn off
        first, other = sorted(self.scan.density)[:2]
        self.scan.put_frame_settings(other, {**self.scan.settings(other), "rotation": 180})  # turned by hand: left alone
        with self.pictures(ks), mock.patch.object(orient, "available", return_value=True), mock.patch.object(orient, "run", scorer()), \
                mock.patch.object(openscan, "AUTO_TURN", True):
            turned = self.scan.turn_new()
            self.assertIn(first, turned)
            self.assertNotIn(other, turned)
            self.assertEqual(self.rotation(other), 180)
            self.assertNotEqual(self.rotation(first), 0)
            self.assertEqual(self.scan.turned_by()[str(first)], "auto")
            self.assertEqual(self.scan.turn_new(), [])  # asked once: the record says who turned it
            self.scan.mark_turns({first: None})
            self.scan.put_settings(first, {**self.scan.settings(first), "rotation": 0})
            with mock.patch.object(openscan, "auto_turn_chosen", return_value=False):
                self.assertEqual(self.scan.turn_new(), [])  # switched off in the settings
        with self.pictures(ks), mock.patch.object(orient, "available", return_value=True), mock.patch.object(orient, "run", scorer(0.5)), \
                mock.patch.object(openscan, "AUTO_TURN", True):
            self.scan.mark_turns({first: None})
            self.scan.put_settings(first, {**self.scan.settings(first), "rotation": 0})
            self.assertEqual(self.scan.turn_new(), [])  # unsure: as it lies, and no record
            self.assertNotIn(str(first), self.scan.turned_by())

    def test_the_model_turns_the_frames_and_says_so(self):
        out = self.run_with_model({1: 1, 2: 3})
        self.assertEqual((self.rotation(1), self.rotation(2)), (90, 270))
        self.assertEqual(out["turns"][1], 90)
        self.assertEqual(out["frames"][1]["by"], "model")
        self.assertTrue(out["frames"][1]["turned"])
        self.assertGreater(out["frames"][1]["confidence"], 0.9)
        self.assertEqual(self.scan.turned_by()["1"], "auto")
        self.assertEqual(json.loads((self.folder / "turns.json").read_text())["2"], "auto")

    def test_a_frame_turned_by_hand_is_left_alone(self):
        self.scan.put_frame_settings(1, {**self.scan.settings(1), "rotation": 180})
        self.assertEqual(self.scan.turned_by(), {"1": "hand"})
        out = self.run_with_model({1: 1, 2: 1})
        self.assertEqual((self.rotation(1), self.rotation(2)), (180, 90))
        self.assertEqual(out["frames"][1], {"by": "hand", "confidence": None, "turned": False})
        self.assertEqual(self.scan.turned_by(), {"1": "hand", "2": "auto"})

    def test_a_frame_turned_by_hand_is_left_alone_after_the_cut_gave_it_another_number(self):
        self.scan.put_frame_settings(2, {**self.scan.settings(2), "rotation": 180})
        windows = [list(w) for w in self.scan.windows]
        self.scan.put_cut(windows[1:], origin=list(range(2, len(windows) + 1)))  # frame 1 is taken out: frame 2 is frame 1 now
        self.scan = self.open()
        self.assertEqual(self.rotation(1), 180)
        out = self.run_with_model({n: 1 for n in self.scan.density})
        self.assertEqual(self.rotation(1), 180)
        self.assertEqual(out["frames"][1], {"by": "hand", "confidence": None, "turned": False})

    def test_a_frame_drawn_anew_in_the_cut_is_put_upright_when_the_scan_opens(self):
        self.scan.put_frame_settings(2, {**self.scan.settings(2), "rotation": 180})  # the person turns frame 2
        windows = [list(w) for w in self.scan.windows]
        origin = list(range(1, len(windows) + 1))
        origin[1] = None  # frame 2 is taken out and drawn anew at its place: a new frame, which nobody has turned
        self.scan.put_cut(windows, origin=origin)
        self.scan = self.open()
        self.assertEqual(self.rotation(2), 0)
        with self.pictures({n: 1 for n in self.scan.density}), mock.patch.object(orient, "available", return_value=True), \
                mock.patch.object(orient, "run", scorer()), mock.patch.object(openscan, "AUTO_TURN", True):
            self.assertIn(2, self.scan.turn_new())
        self.assertEqual(self.scan.turned_by()["2"], "auto")

    def test_a_settings_request_that_keeps_the_turn_is_no_turn_by_hand(self):
        self.scan.put_frame_settings(1, {**self.scan.settings(1), "brightness": 0.1})
        self.assertEqual(self.scan.turned_by(), {})

    def test_undo_puts_the_turns_back_once(self):
        self.scan.put_frame_settings(2, {**self.scan.settings(2), "rotation": 90})
        self.run_with_model({1: 1, 2: 2})
        self.assertEqual((self.rotation(1), self.rotation(2)), (90, 90))  # frame 2 was by hand: not turned
        self.scan.put_settings(1, {**self.scan.settings(1), "rotation": 90})
        self.run_with_model({1: 2})
        self.assertEqual(self.rotation(1), 180)
        out = self.run_with_model({}, undo=True)
        self.assertEqual((out["undone"], self.rotation(1), self.rotation(2)), ([1], 90, 90))
        self.assertEqual(self.run_with_model({}, undo=True), {"undone": []})  # one undo

    def test_a_frame_turned_since_is_not_undone(self):
        self.run_with_model({1: 1})
        self.scan.put_frame_settings(1, {**self.scan.settings(1), "rotation": 270})
        self.assertEqual(self.run_with_model({}, undo=True), {"undone": []})
        self.assertEqual(self.rotation(1), 270)

    def test_without_the_model_file_the_sky_guess_is_used(self):
        with self.pictures({}), mock.patch.object(orient, "MODEL", Path(self.tmp.name) / "none.onnx"), \
                mock.patch.object(orient, "run", side_effect=AssertionError("the model was asked")):
            out = self.scan.turn_upright()
            self.assertEqual(self.scan.upright(1), 0)  # a bright band on the top is sky
        self.assertEqual(out["frames"][1]["by"], "sky")
        self.assertIsNone(out["frames"][1]["confidence"])
        self.assertEqual(out["turns"][1], 0)


if __name__ == "__main__":
    unittest.main()
