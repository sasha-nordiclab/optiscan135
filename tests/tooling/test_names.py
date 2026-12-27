"""Every `module.name` of the project's own modules is there. Some lines run only in a built application or on a scanner, so a
name that has gone to another module would be found by an owner and not by a test."""

import ast
import importlib
import sys
import unittest
from pathlib import Path

try:
    import numpy  # noqa: F401  (the modules looked into need it)
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

ROOT = Path(__file__).resolve().parents[2]
OWN = ("app", "optiscan", "tools")


def modules_of(tree, package):
    """The names in a file that stand for a module of the project: {name: module}."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = ".".join(filter(None, [*(package.split(".")[: len(package.split(".")) - node.level + 1] if node.level else []), node.module or ""]))
            for a in node.names:
                path = ROOT.joinpath(*f"{base}.{a.name}".split("."))
                if base.split(".")[0] in OWN and (path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()):
                    out[a.asname or a.name] = f"{base}.{a.name}"
    return out


class Names(unittest.TestCase):
    def test_what_is_taken_from_a_module_is_in_it(self):
        looked = 0
        for folder in ("app", "optiscan", "packaging", "tools"):
            for path in sorted((ROOT / folder).rglob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                known = modules_of(tree, ".".join(path.relative_to(ROOT).parent.parts))
                # a name bound to something else in the file (an argument, a loop) is not the module there
                bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | {a.arg for a in ast.walk(tree) if isinstance(a, ast.arg)}
                for node in ast.walk(tree):
                    if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in known.keys() - bound):
                        continue
                    if sys.platform != "win32" and known[node.value.id] == "tools.tester.windows":
                        continue
                    looked += 1
                    module = importlib.import_module(known[node.value.id])
                    with self.subTest(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}: {node.value.id}.{node.attr}"):
                        self.assertTrue(hasattr(module, node.attr), f"{module.__name__} has no {node.attr}")
        self.assertGreater(looked, 1500)  # the test still sees them


if __name__ == "__main__":
    unittest.main()
