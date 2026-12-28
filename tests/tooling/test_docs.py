"""The documents against the files: every source file is in the README of its folder, links lead somewhere, paths and
sections named in documents and comments are there."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = ("optiscan", "app", "tests", "tools", "packaging")
SOURCES = {".py", ".js", ".mjs", ".css", ".html", ".sh", ".c", ".java", ".rb"}
SECTIONS = {re.sub(r"\s+", " ", p.read_text(encoding="utf-8")) for p in (ROOT / "docs/protocol").glob("*.md")}
# Named in notes of the past, gone since (the history of git has them).
GONE = {"optiscan/replay.py", "tests/test_replay.py", "tools/dusttrain.py"}
# Of sp500-native, named in docs/sp500.md: they lie in its repository.
ELSEWHERE = {"docs/PROTOCOL.md", "docs/VMWARE_LOG_TRACE_DECODED.md"}


def files(*suffixes):
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix in suffixes and "__pycache__" not in path.parts and "licenses" not in path.parts:
                yield path


def documents():
    """The project's own documents. CHANGELOG.md is left out: it names files as they were then."""
    yield from sorted(p for p in ROOT.glob("*.md") if p.name not in ("CHANGELOG.md", "CLAUDE.md"))
    yield from sorted((ROOT / "docs").rglob("*.md"))
    yield from files(".md")
    yield from (p for p in (ROOT / "captures/README.md", ROOT / "recordings/README.md") if p.exists())


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def anchors(path: Path) -> set[str]:
    out, seen = set(), {}
    text = re.sub(r"(?ms)^```.*?^```", "", path.read_text(encoding="utf-8"))
    for heading in re.findall(r"(?m)^#{1,6} (.+)$", text):
        name = slug(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading))
        n = seen[name] = seen.get(name, -1) + 1
        out.add(f"{name}-{n}" if n else name)
    return out


class Documents(unittest.TestCase):
    def test_every_source_file_is_in_the_readme_of_its_folder(self):
        for path in files(*SOURCES):
            if path.name == "__init__.py":
                continue
            readme = next(p / "README.md" for p in path.parents if (p / "README.md").exists())
            with self.subTest(path.relative_to(ROOT).as_posix()):
                self.assertNotEqual(readme.parent, ROOT, "no README.md in its folder or above it")
                self.assertRegex(readme.read_text(encoding="utf-8"), rf"[`/\[]{re.escape(path.name)}[`\]]", f"not named in {readme.relative_to(ROOT)}")

    def test_links_lead_somewhere(self):
        for path in documents():
            text = re.sub(r"(?ms)^```.*?^```|`[^`\n]*`", "", path.read_text(encoding="utf-8"))
            for link in re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|href)="([^"]+)"', text):
                if re.match(r"[a-z]+:", link):
                    continue
                name, _, anchor = link.partition("#")
                target = (path.parent / name).resolve() if name else path
                with self.subTest(f"{path.relative_to(ROOT).as_posix()}: {link}"):
                    self.assertTrue(target.exists(), "no such file")
                    if anchor and target.suffix == ".md":
                        self.assertIn(anchor, anchors(target), "no such heading")

    def test_paths_named_are_there(self):
        name = re.compile(r"(?<![\w/.-])((?:optiscan|app|tests|tools|packaging|docs)/[\w./-]*\w\.(?:py|js|mjs|css|html|sh|md|c|java|json|rb))\b")
        for path in [*documents(), *files(*SOURCES), *sorted((ROOT / ".github").rglob("*.yml"))]:
            for named in sorted(set(name.findall(path.read_text(encoding="utf-8"))) - GONE - ELSEWHERE):
                with self.subTest(f"{path.relative_to(ROOT).as_posix()}: {named}"):
                    self.assertTrue((ROOT / named).exists(), "no such file")

    def test_sections_of_the_protocol_notes_are_there(self):
        """`docs/protocol.md, "Name"`: the name is a heading or a run-in heading of the notes, perhaps shortened."""
        for path in [*documents(), *files(*SOURCES)]:
            text = re.sub(r"\s*\n\s*(?:#|//|\*)?\s*", " ", path.read_text(encoding="utf-8"))
            for quoted in re.findall(r'protocol\.md`?,? "([^"\n]{4,120})"', text) + re.findall(r'"([^"\n]{4,120})" in `?docs/protocol\.md', text):
                with self.subTest(f"{path.relative_to(ROOT).as_posix()}: {quoted}"):
                    self.assertTrue(any(quoted in s for s in SECTIONS), "no such section in docs/protocol/")


if __name__ == "__main__":
    unittest.main()
