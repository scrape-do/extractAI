"""The package holds every module that reading a page can import, and none of the training tools next to them."""
import ast
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FOLDERS = {"fields": ["ai"], "reviews": ["ai", "listing"], "list": ["minimal/listing", "minimal/engine"]}   # serve.py, setup_model


def packed():
    """The files and folders pyproject.toml puts into the package."""
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8").split("wheel.force-include]")[1].split("\n[")[0]
    out = set()
    for source in re.findall(r'^"([^"]+)" = "', text, re.M):
        path = REPO / source
        out |= {path} if path.is_file() else set(path.rglob("*"))
    return out


def modules(path):
    """Every module name a file imports, also inside functions and through importlib."""
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r"fix_[a-z]+", node.value):
            names.add(node.value)                                     # engine.late_fixes imports these by name
    return names


def reachable(folders):
    todo, seen = [REPO / "scripts" / "serve.py", *(REPO / "extractai").glob("*.py")], set()
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        seen.add(path)
        for name in modules(path):
            todo += [f for f in (REPO / folder / (name + ".py") for folder in folders) if f.is_file()][:1]
    return {p for p in seen if p.parent.name != "extractai"}


class Package(unittest.TestCase):
    def test_nothing_is_missing(self):
        have = packed()
        for kind, folders in FOLDERS.items():
            missing = sorted(str(p.relative_to(REPO)) for p in reachable(folders) - have)
            self.assertEqual(missing, [], "add these to pyproject.toml, or reading a page fails when it is installed (%s)" % kind)

    def test_no_training_tools(self):
        extra = [p.name for p in packed() if p.suffix == ".md" or re.match(r"(factory|train_|eval\d|gold_|make_)", p.name)]
        self.assertEqual(extra, [])


if __name__ == "__main__":
    unittest.main()
