"""Test coverage: which lines and branches of the project's Python the tests run.

    py tests/cover.py            the unit tests
    py tests/cover.py --render   the unit tests, then the render tests in the same
                                 measurement (they run build.py and serve.py through a
                                 browser), plus site/app.js coverage from the browser

Prints a table per file, missed lines included, and writes an HTML report to
tests/coverage/index.html (not committed). This is a dev-only tool: it needs coverage.py
(`py -m pip install -r requirements-dev.txt`), which nothing else in the project uses.
Not part of tests/run.py or the hooks: it's slower, and a number isn't a pass or fail.
"""
import argparse
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "tests", "coverage")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--render", action="store_true", help="also run the render tests")
    args = ap.parse_args()
    try:
        import coverage
    except ImportError:
        sys.exit("coverage.py isn't installed: py -m pip install -r requirements-dev.txt")

    os.chdir(ROOT)
    sys.path.insert(0, ROOT)
    # Every script at the top level, run by the tests or not (a file no test imports
    # shows as 0%), and not the tests themselves.
    cov = coverage.Coverage(branch=True, source=[ROOT], omit=["tests/*", "dist/*", "data/*"],
                            data_file=os.path.join(OUT, ".coverage"))
    os.makedirs(OUT, exist_ok=True)
    cov.start()
    try:
        suite = unittest.defaultTestLoader.discover("tests", top_level_dir=ROOT)
        ok = unittest.TextTestRunner(verbosity=0).run(suite).wasSuccessful()
        if args.render:
            from tests import render
            sys.argv = ["render.py", "--coverage"]
            try:
                render.main()
            except SystemExit as e:
                ok = ok and not e.code
    finally:
        cov.stop()
        cov.save()
    print()
    total = cov.report(show_missing=True, skip_empty=True)
    cov.html_report(directory=OUT, skip_empty=True, title="Unearthed Explorer coverage")
    print(f"\n{total:.0f}% of lines and branches. HTML: {os.path.relpath(os.path.join(OUT, 'index.html'), ROOT)}"
          + ("" if ok else "\nSome tests failed: the numbers above are for a failing run."))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
