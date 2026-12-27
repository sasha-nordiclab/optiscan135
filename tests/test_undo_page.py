"""Wiring of the one-step undo (Reset frame, Copy to all frames) and of the question before Trim cuts again, read from the page files."""
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


class UndoPage(unittest.TestCase):
    def test_reset_and_copy_keep_the_settings_they_replace(self):
        js = (STATIC / "main.js").read_text(encoding="utf-8")
        self.assertEqual(js.count("structuredClone(state.settings)"), 2)
        for name in ("Undo reset", "Undo copy"):
            self.assertIn(name, js)

    def test_any_change_or_another_frame_ends_the_undo(self):
        js = (STATIC / "main.js").read_text(encoding="utf-8")
        self.assertIn("function changed(flush = false) {\n  if (between) return;\n  undo = null;", js)
        self.assertIn("state.frame = n;\n  undo = null;", js)

    def test_the_buttons_keep_their_icons(self):
        js = (STATIC / "main.js").read_text(encoding="utf-8")
        self.assertNotIn('$(id).textContent', js)

    def test_trim_asks_before_dropping_hand_made_frames(self):
        js = (STATIC / "cut.js").read_text(encoding="utf-8")
        self.assertIn("const dropByHand = () => !(edited || cut?.custom) || confirm(", js)
        i = js.index('$("cut-trim").onchange')
        self.assertIn('if (!dropByHand()) { $("cut-trim").value = trimBefore; return; }', js[i:i + 400])
        for button in ("cut-auto", "cut-reset"):  # Auto crop and Find again drop them as well
            i = js.index(f'$("{button}").onclick')
            self.assertIn("if (!dropByHand()) return;", js[i:i + 100])

    def test_a_save_that_failed_is_shown_and_tried_again(self):
        js = (STATIC / "main.js").read_text()
        i = js.index('$("saved").textContent = "Not saved";')
        self.assertIn("setTimeout(() => { if (dirty.size) save(); }, 2000);", js[i:i + 250])
        self.assertIn('$("saved").classList.remove("failed");', js[i:i + 400])

    def test_the_dust_page_follows_a_repair_past_a_request_that_failed(self):
        html = (STATIC / "dust.html").read_text()
        self.assertEqual(html.count("job = await get('repair');"), 1)  # only the guarded one: the others keep the job they had
        self.assertIn("try { job = await get('repair'); } catch { continue; }", html)

    def test_copy_asks_before_it_writes_over_corrections_of_other_frames(self):
        js = (STATIC / "main.js").read_text()
        i = js.index('$("copy").onclick')
        part = js[i:i + 1400]
        self.assertLess(part.index("undoLast()"), part.index("confirm("))  # the step back does not ask
        self.assertLess(part.index("if (own && !confirm("), part.index("dirty.add(n)"))

    def test_the_stop_of_a_scan_of_frames_asks_first(self):
        js = (STATIC / "scanner.js").read_text()
        self.assertIn('if (stopper() !== "sc-frames-go") scanFrames(); else if (confirm(STOP_ASK)) stopNow();', js)
        self.assertIn('if (stopper() === "sc-preview") { stopNow(); return; }', js)  # a preview takes a minute: no question

    def test_a_removed_frame_can_be_put_back_until_the_next_change(self):
        js = (STATIC / "cut.js").read_text()
        self.assertIn("function commit() { removed = null;", js)  # any change of the boxes ends it
        i = js.index("function remove(i)")
        self.assertIn("commit();\n  removed = { ...gone, from: null };", js[i:i + 200])  # kept after the commit that would end it
        self.assertIn('$("cut-remove").onclick = () => { if (selected >= 0) remove(selected); else putBack(); };', js)
        self.assertIn('e.key.toLowerCase() === "z" && removed', js)


if __name__ == "__main__":
    unittest.main()
