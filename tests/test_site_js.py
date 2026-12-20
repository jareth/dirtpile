"""Static checks on the site's modules (site/js/), which the render tests run in a
browser: what loads them, what they import, and where they write HTML."""
import re
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
MODULES = sorted(p.name for p in (SITE / "js").glob("*.js"))
IMPORT_RE = re.compile(r'^import [^;]*? from "([^"]+)";$', re.M)


def source(name):
    return (SITE / "js" / name).read_text(encoding="utf-8")


class ModulesTest(unittest.TestCase):
    def test_every_module_is_preloaded(self):
        """index.html preloads every module, so they load at once rather than one level of
        imports at a time; deploy.py refuses a preload of a module that isn't there."""
        page = (SITE / "index.html").read_text(encoding="utf-8")
        preloaded = re.findall(r'<link rel="modulepreload" href="/js/([^"]+)">', page)
        self.assertEqual(sorted(preloaded), MODULES)
        self.assertEqual(page.count('<script type="module" src="/js/main.js">'), 1)

    def test_imports_are_relative_and_exist(self):
        """Relative imports keep working in deploy's hashed folder (js/<hash>/)."""
        for name in MODULES:
            for spec in IMPORT_RE.findall(source(name)):
                self.assertRegex(spec, r"^\./[a-z]+\.js$", f"{name} imports {spec}")
                self.assertIn(spec[2:], MODULES, f"{name} imports {spec}")

    def test_html_reaches_the_page_only_through_html_js(self):
        """setHTML and addHTML take only html`...` (escaped) values (review K2, S1)."""
        sinks = re.compile(r"\.innerHTML\b|\.outerHTML\b|insertAdjacentHTML|document\.write|createContextualFragment")
        for name in MODULES:
            if name != "html.js":
                self.assertIsNone(sinks.search(source(name)), f"{name} writes HTML without html.js")

    def test_no_module_is_unused(self):
        imported = {spec[2:] for name in MODULES for spec in IMPORT_RE.findall(source(name))}
        self.assertEqual(set(MODULES) - imported, {"main.js"})


if __name__ == "__main__":
    unittest.main()
