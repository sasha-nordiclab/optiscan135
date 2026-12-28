"""tools/guide/guide.py: docs/guide.md is what the page says now, no tooltip is left out, and how a control is named."""

import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("guide_tool", Path(__file__).resolve().parents[2] / "tools" / "guide" / "guide.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def named(html: str, ident: str = "x") -> str:
    root = tool.Tree(html).root
    return tool.name_of(next(n for n in root.walk() if n.attrs.get("id") == ident))


class TheStoredGuide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = tool.build()

    def test_is_what_the_generator_writes_now(self):
        self.assertEqual(tool.GUIDE.read_text(encoding="utf-8"), self.guide.text(), "run python3 tools/guide/guide.py")

    def test_every_tooltip_of_the_pages_is_in_a_chapter(self):
        self.assertEqual(self.guide.unplaced, [], "add the part of the page to PARTS or the script to SCRIPTS")

    def test_a_tooltip_outside_every_part_is_found(self):
        guide = tool.build({"index.html": '<div id="new-part"><button id="b" title="Does a thing">Thing</button></div>'})
        self.assertEqual(len(guide.unplaced), 1)
        self.assertIn('id="b"', guide.unplaced[0])


class Names(unittest.TestCase):
    def test_the_text_without_that_of_the_controls_in_it(self):
        self.assertEqual(named('<div id="x" title="t"><span>Film</span><span><button>Colour</button></span></div>'), "Film")
        self.assertEqual(named('<label id="x" title="t">Trim the edges <select><option>1 %</option></select></label>'), "Trim the edges")

    def test_a_part_with_a_tooltip_of_its_own_is_not_of_the_name(self):
        self.assertEqual(named('<div id="x" title="t"><div title="u"><span>Step</span></div></div>'), "")

    def test_arrows_go_and_the_aria_label_stands_in(self):
        self.assertEqual(named('<button id="x" title="t">⟲ Turn left</button>'), "Turn left")
        self.assertEqual(named('<button id="x" title="t" aria-label="The next piece">▶</button>'), "The next piece")

    def test_a_field_is_named_by_its_label_or_the_span_before_it(self):
        self.assertEqual(named('<label><span>Look</span><select id="x" title="t"><option>Mac</option></select></label>'), "Look")
        self.assertEqual(named('<div><span>Step</span> <input id="x" title="t"></div>'), "Step")
        self.assertEqual(named('<div><select id="x" title="t"></select></div>'), "")

    def test_a_tooltip_of_a_script(self):
        text = '`<button title="Show frame ${f.number}, ${a ? "x" : ""}">${f.number}</button>` + \'<b title="Plain">Loupe</b>\''
        self.assertEqual(list(tool.template_titles(text)), [("${f.number}", 'Show frame ${f.number}, ${a ? "x" : ""}'), ("Loupe", "Plain")])


if __name__ == "__main__":
    unittest.main()
