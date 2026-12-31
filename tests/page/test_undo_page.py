"""Wiring of the one-step undo (Reset frame, Reset colour, Copy to all frames) and of the question before Trim cuts again, read from the page files."""
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"


class UndoPage(unittest.TestCase):
    def test_reset_and_copy_keep_the_settings_they_replace(self):
        js = (STATIC / "edit/main.js").read_text(encoding="utf-8")
        self.assertEqual(js.count("structuredClone(state.settings)"), 2)
        for name in ("Undo reset", "Undo colour reset", "Undo copy"):
            self.assertIn(name, js)

    def test_any_change_or_another_frame_ends_the_undo(self):
        js = (STATIC / "edit/main.js").read_text(encoding="utf-8")
        self.assertIn("function changed(flush = false) {\n  if (between || !cur()) return;\n  undo = null;", js)
        self.assertIn("state.frame = n;\n  undo = null;", js)

    def test_the_buttons_keep_their_icons(self):
        js = (STATIC / "edit/main.js").read_text(encoding="utf-8")
        self.assertNotIn('$(id).textContent', js)

    def test_trim_asks_before_dropping_hand_made_frames(self):
        js = (STATIC / "cut/cut.js").read_text(encoding="utf-8")
        self.assertIn("const dropByHand = () => !(edited || cut?.custom) || confirm(", js)
        i = js.index('$("cut-trim").onchange')
        self.assertIn('if (cropped && !one() && !dropByHand()) { $("cut-trim").value = trimBefore; return; }', js[i:i + 400])
        for button in ("cut-auto", "cut-reset"):  # Auto crop and Without crop drop them as well, asked for all frames
            i = js.index(f'$("{button}").onclick')
            self.assertIn("if (!dropByHand()) return;", js[i:i + 170])


if __name__ == "__main__":
    unittest.main()
