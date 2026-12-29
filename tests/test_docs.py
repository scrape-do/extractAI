"""The documents must not point at files, headings or commands that do not exist."""
import re
import unittest
from fnmatch import fnmatch
from pathlib import Path

from extractai import cli, config
from extractai.page_types import NAMES

ROOT = Path(__file__).resolve().parent.parent
FOR_PEOPLE = [ROOT / "README.md", ROOT / "SETUP.md", *sorted((ROOT / "docs").glob("*.md")), *sorted((ROOT / "docs" / "recipes").glob("*.md"))]
ALL = [*FOR_PEOPLE, ROOT / "AGENTS.md", *sorted((ROOT / "docs" / "dev").rglob("*.md")), *sorted((ROOT / "docs" / "guides").glob("*.md")),
       ROOT / "skills" / "extractai" / "SKILL.md"]


def anchors(path):
    """The heading links GitHub makes."""
    text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.S)
    out = set()
    for heading in re.findall(r"^#+ (.+?)\s*$", text, re.M):
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).replace("`", "").replace("*", "").lower()
        out.add(re.sub(r"[^\w\- ]", "", plain).replace(" ", "-"))
    return out


class Docs(unittest.TestCase):
    def test_links_lead_somewhere(self):
        for doc in ALL:
            text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.S)
            links = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|srcset|href)="([^"]+)"', text)
            for link in links:
                if re.match(r"[a-z]+:", link):
                    continue
                path, _, anchor = link.partition("#")
                target = (doc.parent / path).resolve() if path else doc
                with self.subTest(doc=doc.name, link=link):
                    self.assertTrue(target.exists(), "%s links to %s" % (doc.relative_to(ROOT), link))
                    if anchor and target.suffix == ".md":
                        self.assertIn(anchor, anchors(target), "%s: no heading #%s" % (doc.relative_to(ROOT), anchor))

    def test_every_command_and_option_exists(self):
        ap = cli._parser()
        commands = next(a for a in ap._actions if a.dest == "command").choices
        for doc in [*FOR_PEOPLE, ROOT / "skills" / "extractai" / "SKILL.md"]:
            for line in re.findall(r"extractai ((?:%s)\b[^\n`|)]*)" % "|".join(commands), doc.read_text(encoding="utf-8")):
                name, rest = re.match(r"([a-z]+)(.*)", line).groups()
                known = {o for a in commands[name]._actions for o in a.option_strings}
                for option in re.findall(r"(?<!\S)--[a-z-]+", rest.split("#")[0]):
                    with self.subTest(doc=doc.name, line=line):
                        self.assertIn(option, known)

    def test_every_setting_exists(self):
        known = set(config.ENV.values()) | {"EXTRACTAI_HOME", "EXTRACTAI_MODELS", "EXTRACTAI_TYPES", "EXTRACTAI_API_KEY", "EXTRACTAI_URL"}
        for doc in FOR_PEOPLE:
            self.assertLessEqual(set(re.findall(r"EXTRACTAI_[A-Z_]+", doc.read_text(encoding="utf-8"))), known, doc.name)

    def test_every_error_of_the_service_is_described(self):
        text = (ROOT / "docs" / "http-api.md").read_text(encoding="utf-8")
        for name in ("fetch", "pool", "reader", "service"):
            code = (ROOT / "extractai" / (name + ".py")).read_text(encoding="utf-8")
            for error in set(re.findall(r'(?:ReadError|FetchError|_fail)\((?:\w[\w.]*, )?"(\w+)"', code)) - {"bad_token"}:     # only `extractai token`
                with self.subTest(error):
                    self.assertIn("`%s`" % error, text)

    def test_every_page_type_is_described(self):
        text = (ROOT / "docs" / "page-types.md").read_text(encoding="utf-8")
        for name in NAMES:
            self.assertGreaterEqual(text.count("| `%s` |" % name), 2, name)          # its fields, and how often it is right


class Package(unittest.TestCase):
    def test_docker_gets_every_file_the_package_is_built_from(self):
        """.dockerignore is a list of what the image may see. A file missing there breaks only the Docker build."""
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        sources = re.findall(r'^readme = "([^"]+)"', text, re.M) + re.search(r"^license-files = \[(.*)\]", text, re.M)[1].replace('"', "").split(", ")
        sources += re.findall(r'^"([^"]+)" = "', text.split("force-include]")[1], re.M) + ["extractai", "pyproject.toml"]
        allowed = [ln[1:].rstrip("/") for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if ln.startswith("!")]
        for source in sources:
            with self.subTest(source=source):
                self.assertTrue((ROOT / source).exists())
                self.assertTrue(any(fnmatch(source, a) or source.startswith(a + "/") for a in allowed), "not in .dockerignore: " + source)
