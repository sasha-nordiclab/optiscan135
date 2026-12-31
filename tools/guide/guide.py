"""Writes docs/guide.md, the user guide: a quick start and the troubles, written by hand beside this file, and between
them what every control does, from the tooltips of the editor's pages and scripts.

`python3 tools/guide/guide.py` writes the guide; `--check` writes nothing and exits 1 when the stored guide is not what
it would write, or when the page has a tooltip that no chapter takes. A new part of the page is put into PARTS below, a
new script with tooltips into SCRIPTS. Needs only the standard library."""

import argparse
import re
import sys
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app/static"
GUIDE = ROOT / "docs/guide.md"
START, TROUBLE = (Path(__file__).with_name(n) for n in ("start.md", "trouble.md"))  # written by hand, taken in as they are

# The chapters in their order. A chapter named like a window button takes its first line from that button's tooltip.
CHAPTERS = ("The windows", "Scan", "Cut", "Edit", "Dust", "Export", "Settings", "Questions the program asks")
WINDOWS = {"Scan": "scan", "Cut": "cut", "Edit": "edit", "Dust": "dust", "Export": "export"}
# (chapter, page, id of a container, name of its section; None: the container's own heading). An element belongs to the
# nearest container above it, itself included.
PARTS = (
    ("The windows", "index.html", "tabs", "Top bar"),
    ("The windows", "index.html", "open-ask", None),
    ("The windows", "index.html", "no-scan", "With no scan open"),
    ("The windows", "index.html", "saved", "Under the panels"),
    ("Scan", "index.html", "side-tabs", "Left column"),
    ("Scan", "index.html", "scanner", None),
    ("Scan", "index.html", "quality", None),
    ("Scan", "index.html", "sc-frames", "Frames"),
    ("Scan", "index.html", "sc-hand", "Frame"),
    ("Scan", "index.html", "calibration", None),
    ("Scan", "index.html", "strip", "Film strip"),
    ("Scan", "index.html", "scan-view", "The pass, large"),
    ("Scan", "index.html", "sc-slot", "Status"),
    ("Cut", "index.html", "frames-cut", None),
    ("Cut", "index.html", "cut-view", "The large view"),
    ("Edit", "index.html", "frame-section", "Frame"),
    ("Edit", "index.html", "detail-section", None),
    ("Edit", "index.html", "steps-section", "Curves"),
    ("Edit", "index.html", "film-section", None),
    ("Edit", "index.html", "editor", "The picture"),
    ("Edit", "index.html", "base-note", "Note on the film base"),
    ("Dust", "dust.html", "app", None),
    ("Export", "index.html", "export-section", None),
    ("Export", "index.html", "export-view", "The frames and the preview"),
    ("Settings", "index.html", "settings", "The window"),
    ("Settings", "index.html", "set-keys", "Keys"),
    ("Settings", "index.html", "set-panels", "Panels"),
    ("Settings", "index.html", "set-general", "General"),
    ("Questions the program asks", "index.html", "ex-ask", None),
    ("Questions the program asks", "index.html", "project-ask", None),
    ("Questions the program asks", "index.html", "room-ask", None),
    ("Questions the program asks", "index.html", "report-ask", None),
    ("Questions the program asks", "index.html", "closing-ask", None),
)
# Elements with a tooltip that are no controls: id -> why.
SKIPPED = {"dust-tab": "the frame that holds the Dust window"}
# What stands under the first line of a chapter: where a thing shown in several windows is written, and what no tooltip taken here says.
POINTERS = {
    "Scan": "A scan made before is opened with Open a scan… at the top, in every window: see The windows › Open a scan.",
    "Cut": "A scan made before is opened with Open a scan… at the top, in every window: see The windows › Open a scan.",
    "Edit": "A scan made before is opened with Open a scan… at the top, in every window: see The windows › Open a scan.",
    "Export": "A DNG holds what is chosen under its format. **As scanned**: the negative as the scanner read it, with the editor's settings "
              "as notes inside. **Finished**: the picture with its colour, tone, detail and dust repair, which Lightroom shows as it is; "
              "tried on frames of another scanner only, not yet on one of an OpticFilm.",
}
# The tooltips the scripts build: (script, chapter, section, {placeholder as written: the word the guide puts there}).
# A tooltip that still has a placeholder after this is left out and counted.
SCRIPTS = (
    ("scan/scanner.js", "Scan", "Frames", {"${most()}": "the maximum", "${f.number}": "N"}),
    ("scan/scanview.js", "Scan", "The pass, large", {}),
    ("shared/viewbar.js", "Scan", "The pass, large", {
        "${what}": "pass", '${keys ? " (0 or F)" : ""}': " (0 or F)",
        "${unit}": "one line of the pass to one pixel of the screen"}),
    ("cut/cutview.js", "Cut", "The large view", {}),
    ("shared/viewbar.js", "Cut", "The large view", {
        "${what}": "frame", '${keys ? " (0 or F)" : ""}': "", "${unit}": "one pixel of the scan to one of the screen"}),
    ("edit/main.js", "Edit", "Frame", {
        "${name}er": "redder, greener or bluer", "${name}": "red, green or blue"}),  # the longer one first
    ("export/export.js", "Export", "The row of a format and of a frame", {"${name}": "N"}),
    ("shared/settings.js", "Settings", "Keys", {}),
)
KEYS = ("Every key is listed in Settings › Keys and can be changed there; [keypad.md](keypad.md) describes them.")

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
NOT_NAME = {"button", "select", "a", "label", "input", "option", "canvas", "iframe", "script", "style", "ul", "dl"}
ARROWS = "⟲⟳◀▶▸▾←→↺↻×"


class Node:
    def __init__(self, tag: str, attrs: dict, parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, attrs, parent, []

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()


class Tree(HTMLParser):
    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.root = self.here = Node("#root", {})
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs}, self.here)
        self.here.children.append(node)
        if tag not in VOID:
            self.here = node

    def handle_startendtag(self, tag, attrs):
        self.here.children.append(Node(tag, {k: v or "" for k, v in attrs}, self.here))

    def handle_endtag(self, tag):
        node = self.here
        while node.parent and node.tag != tag:
            node = node.parent
        if node.parent:
            self.here = node.parent

    def handle_data(self, data):
        self.here.children.append(data)


def squash(text: str) -> str:
    return " ".join(text.split())


def clean_name(text: str) -> str:
    """A name without decoration; empty when nothing with a letter or a digit is left."""
    text = squash(text.translate({ord(c): None for c in ARROWS})).rstrip(".: ")
    return text if any(c.isalnum() for c in text) else ""


def sentence(text: str) -> str:
    text = squash(text)
    return text if text.endswith((".", "!", "?", "…")) else text + "."


def own_text(node: Node) -> str:
    """The text of an element without that of the controls in it and of the parts that have a tooltip of their own."""
    out = []
    for child in node.children:
        if isinstance(child, str):
            out.append(child)
        elif child.tag not in NOT_NAME and not child.attrs.get("title"):
            out.append(own_text(child))
    return squash(" ".join(out))


def name_of(node: Node) -> str:
    if node.tag != "select":
        name = clean_name(own_text(node))
        if name:
            return name
    name = clean_name(node.attrs.get("aria-label", ""))
    if name or node.tag not in ("select", "input"):
        return name
    above = node.parent
    while above and above.tag != "label":
        above = above.parent
    if above:
        return clean_name(own_text(above))
    before = [c for c in node.parent.children[:node.parent.children.index(node)] if not isinstance(c, str) or c.strip()]
    if before and isinstance(before[-1], Node) and before[-1].tag == "span":
        return clean_name(own_text(before[-1]))
    return ""


def by_hand(path: Path) -> str:
    """A part written by hand, as it goes into the guide: its links to docs/ are written from tools/guide/."""
    return path.read_text(encoding="utf-8").strip().replace("](../../docs/", "](")


class Part:
    """A section of a chapter: its blocks in order, each a heading of a group or a control."""

    def __init__(self):
        self.blocks = []  # ("sub", heading, tooltip) or ("item", name, tooltip)


class Guide:
    def __init__(self):
        self.chapters = {c: {} for c in CHAPTERS}  # chapter -> section name -> Part
        self.seen = {c: set() for c in CHAPTERS}
        self.intro = {}
        self.unplaced = []  # tooltips that no chapter takes
        self.counts = dict.fromkeys(CHAPTERS, 0)
        self.script_included = self.script_skipped = 0

    def part(self, chapter: str, section: str) -> Part:
        return self.chapters[chapter].setdefault(section, Part())

    def item(self, chapter: str, section: str, name: str, tip: str) -> None:
        key = (name, sentence(tip))
        if key not in self.seen[chapter]:
            self.seen[chapter].add(key)
            self.part(chapter, section).blocks.append(("item", *key))
            self.counts[chapter] += 1

    def page(self, page: str, text: str) -> None:
        root = Tree(text).root
        table = {ident: (chapter, section) for chapter, p, ident, section in PARTS if p == page}
        found, placed = {}, set()
        for node in root.walk():
            ident = node.attrs.get("id")
            if ident in table and ident not in found:
                found[ident] = node
            if node.tag == "button" and node.attrs.get("data-tab") and node.attrs.get("title"):
                self.intro[node.attrs["data-tab"]] = sentence(node.attrs["title"])
        for chapter, p, ident, section in PARTS:
            if p == page and ident in found:
                self.container(chapter, found[ident], section, set(found) - {ident}, placed)
        for node in root.walk():
            if node.attrs.get("title") and id(node) not in placed and node.attrs.get("id") not in SKIPPED:
                self.unplaced.append(f'{page}: <{node.tag} id="{node.attrs.get("id", "")}"> {squash(node.attrs["title"])[:60]}')

    def container(self, chapter: str, top: Node, section, others: set, placed: set) -> None:
        def inside(node):  # in document order, without the containers that have a row of their own
            yield node
            for child in node.children:
                if isinstance(child, Node) and child.attrs.get("id") not in others:
                    yield from inside(child)

        nodes = list(inside(top))
        dialog = top.tag == "dialog" and top.attrs.get("id") != "settings"
        headings = [n for n in nodes if n.tag == ("h3" if dialog else "h2")]
        current = section or (clean_name(own_text(headings[0])) if headings else top.attrs.get("id", ""))
        for node in nodes:
            tip = node.attrs.get("title", "")
            if node in headings:
                if not section:
                    current = clean_name(own_text(node))
                if tip:
                    self.part(chapter, current).blocks.append(("sub", "", sentence(tip)))
            elif node.tag == "h3":
                heading = squash(own_text(node))
                if heading == current:
                    heading = ""
                self.part(chapter, current).blocks.append(("sub", heading, sentence(tip) if tip else ""))
            elif tip:
                self.item(chapter, current, name_of(node), tip)
            if tip:
                placed.add(id(node))

    def script(self, chapter: str, section: str, words: dict, text: str) -> None:
        for name, raw in template_titles(text):
            computed = "${" in name  # an element named by what the script puts in it gets no name
            for placeholder, word in words.items():
                raw = raw.replace(placeholder, word)
            if "${" in raw:
                self.script_skipped += 1
                continue
            self.script_included += 1
            self.item(chapter, section, "" if computed else clean_name(unescape(name)), unescape(raw))

    def text(self) -> str:
        out = ["# OptiScan: the guide", "",
               "Written by `tools/guide/guide.py`: do not edit this file by hand. The quick start and the troubles are",
               "`tools/guide/start.md` and `tools/guide/trouble.md`; the chapters between them, what every button, list and",
               "slider does, come from the tooltips of the page. Change those and run the script again.", "",
               by_hand(START), ""]
        for chapter in CHAPTERS:
            out += [f"## {chapter}", ""]
            if chapter in WINDOWS and WINDOWS[chapter] in self.intro:
                out += [self.intro[WINDOWS[chapter]], ""]
            if chapter in POINTERS:
                out += [POINTERS[chapter], ""]
            for section, part in self.chapters[chapter].items():
                out += [f"### {section}", ""]
                listing = False
                for kind, name, tip in part.blocks:
                    if kind == "item":
                        out.append(f"- **{name}**: {tip}" if name else f"- {tip}")
                        listing = True
                        continue
                    if listing:
                        out.append("")
                        listing = False
                    if name:
                        out += [f"#### {name}", ""]
                    if tip:
                        out += [tip, ""]
                if listing:
                    out.append("")
        out += [by_hand(TROUBLE), "", "## Keys", "", KEYS, ""]
        return "\n".join(out)


def skip_braces(text: str, at: int) -> int:
    """From the `${` at `at`, the place after its closing brace."""
    depth, at = 1, at + 2
    while at < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[at], 0)
        at += 1
    return at


def find_outside(text: str, at: int, char: str) -> int:
    """The next `char` that is not inside a `${...}`, or the end of the text."""
    while at < len(text) and text[at] != char:
        at = skip_braces(text, at) if text.startswith("${", at) else at + 1
    return at


def template_titles(text: str):
    """(visible text, tooltip) for every `title="..."` written in a script's strings. The visible text is what stands
    between the tags of the element, without tags inside it; empty for an element that has none."""
    for match in re.finditer(r'(?<![\w.-])title="', text):
        end = find_outside(text, match.end(), '"')
        tip = text[match.end():end]
        name = ""
        opening = text.rfind("<", 0, match.start())
        tag = re.match(r"<([a-z0-9]+)", text[opening:]) if opening >= 0 else None
        if tag and tag[1] not in VOID and tag[1] != "select":
            start = find_outside(text, end + 1, ">") + 1
            close = text.find(f"</{tag[1]}>", start)
            if close >= 0 and close - start < 200:
                name = squash(re.sub(r"<[^<>]*>", " ", text[start:close]))
                if "`" in name or "' +" in name:
                    name = ""
        yield name, tip


def build(pages=None, scripts=None) -> Guide:
    """The guide of the program as it is; `pages` and `scripts` ({name: text}) stand in for its files in tests."""
    guide = Guide()
    if pages is None:
        pages = {name: (STATIC / name).read_text(encoding="utf-8") for name in ("index.html", "dust.html")}
        scripts = {p.relative_to(STATIC).as_posix(): p.read_text(encoding="utf-8") for p in sorted(STATIC.rglob("*.js"))}
    for name, text in pages.items():
        guide.page(name, text)
    scripts = scripts or {}
    for name, chapter, section, words in SCRIPTS:
        if name in scripts:
            guide.script(chapter, section, words, scripts[name])
    listed = {row[0] for row in SCRIPTS}
    for name, text in scripts.items():
        if name not in listed and next(template_titles(text), None):
            guide.unplaced.append(f"{name}: tooltips in a script that SCRIPTS does not name")
    return guide


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Write docs/guide.md from the tooltips of the editor's page.")
    parser.add_argument("--check", action="store_true", help="write nothing; fail when the stored guide is out of date")
    args = parser.parse_args(argv)
    guide = build()
    if guide.unplaced:
        print("No chapter takes these (add them to PARTS or SCRIPTS):", *guide.unplaced, sep="\n  ")
        return 1
    text = guide.text()
    if args.check:
        stored = GUIDE.read_text(encoding="utf-8") if GUIDE.exists() else ""
        if stored == text:
            return 0
        old, new = stored.splitlines(), text.splitlines()
        print("docs/guide.md is out of date: run python3 tools/guide/guide.py")
        for line in [x for x in old if x not in set(new)][:5]:
            print("  -", line[:100])
        for line in [x for x in new if x not in set(old)][:5]:
            print("  +", line[:100])
        return 1
    GUIDE.write_text(text, encoding="utf-8", newline="\n")
    print(f"{GUIDE.relative_to(ROOT)}: " + ", ".join(f"{c} {n}" for c, n in guide.counts.items()))
    print(f"tooltips built by scripts: {guide.script_included} included, {guide.script_skipped} skipped (placeholders)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
