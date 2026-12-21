"""Run the tests that the changes since the last passing run affect.

    py tests/run.py            unit tests if any code or test changed, and render tests
                               if the site, build.py, serve.py or the render test
                               inputs changed, since the last run that passed
    py tests/run.py --all      every suite, whatever changed

It also runs ruff's lint (pyproject.toml) on the Python files when they changed, if ruff
is installed (requirements-dev.txt); without it the lint is skipped.
    py tests/run.py --hook     as above, for Claude Code's Stop hook (.claude/settings.json)
                               and the git pre-commit hook (.githooks/pre-commit)

What passed is recorded as hashes of the files each suite depends on, in
tests/.last-pass.json (not committed), so a run with nothing changed returns at once.

As a Stop hook it reads the hook's JSON on stdin. On a failure it exits 2 with the
failures on stderr, which keeps Claude working until they're fixed. If the same failure
comes back with nothing changed since (Claude couldn't fix it), it lets Claude stop and
shows the failure to the user instead of looping.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAMP = ROOT / "tests" / ".last-pass.json"

# What each suite depends on: folders (walked) and files, relative to the project.
UNIT = ["common.py", "fetch.py", "page_data.py", "history.py", "crawl.py", "build.py", "deploy.py", "serve.py",
        "report.py", "cards.py", "groups.py", "headless.py", "uncomment.py", "tools", "hosting", "site/index.html",
        "site/js", "site/style.css", "site/cards", "tests"]
RENDER = ["common.py", "build.py", "serve.py", "history.py", "fetch.py", "page_data.py", "cards.py", "groups.py",
          "headless.py", "site/index.html", "site/js", "site/style.css", "site/cards", "tests/render.py",
          "tests/fixtures.py", "tests/site_logic.py", "tests/render/baseline"]
LINT = [p for p in UNIT if not p.startswith(("hosting", "site/"))] + ["pyproject.toml"]
COMMANDS = {"unit": ["-m", "unittest", "discover", "-s", "tests", "-t", "."],
            "render": ["tests/render.py"],
            "lint": ["-m", "ruff", "check", "--output-format", "concise"]}
SKIP_DIRS = {"__pycache__", "output", "coverage"}


def files_under(full):
    """full if it's a file, else the files under it (not hidden, compiled or skipped)."""
    if full.is_file():
        return [full]
    out = []
    for d, dirs, fs in os.walk(full):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        out += [Path(d) / f for f in fs if not (f.startswith(".") or f.endswith(".pyc"))]
    return sorted(out, key=str)


def digest(paths):
    h = hashlib.sha256()
    for rel in paths:
        for f in files_under(ROOT / rel):
            h.update(f.relative_to(ROOT).as_posix().encode() + b"\0")
            h.update(f.read_bytes())
    return h.hexdigest()


def load_stamp():
    try:
        with open(STAMP, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_stamp(stamp):
    with open(STAMP, "w", encoding="utf-8") as f:
        json.dump(stamp, f, indent=1)


def run(cmd):
    r = subprocess.run([sys.executable] + cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout + r.stderr).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="run every suite whatever changed")
    ap.add_argument("--hook", action="store_true", help="run as a hook (quiet when nothing changed)")
    args = ap.parse_args()
    hook_input = {}
    if args.hook and not sys.stdin.isatty():
        try:
            hook_input = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            pass

    stamp = load_stamp()
    now = {"unit": digest(UNIT), "render": digest(RENDER)}
    if importlib.util.find_spec("ruff"):
        now["lint"] = digest(LINT)
    todo = [s for s in now if args.all or stamp.get(s) != now[s]]
    if not todo:
        if not args.hook:
            print("Nothing changed since the last passing run.")
        return 0

    failures = []
    for suite in todo:
        if stamp.get("failed", {}).get(suite) == now[suite] and hook_input.get("stop_hook_active"):
            # Same failure, nothing changed since: don't keep Claude in a loop.
            failures.append((suite, stamp.get("failedOutput", {}).get(suite, ""), True))
            continue
        print(f"Running {suite} tests...", file=sys.stderr if args.hook else sys.stdout, flush=True)
        code, out = run(COMMANDS[suite])
        if code == 0:
            stamp[suite] = now[suite]
            stamp.get("failed", {}).pop(suite, None)
        else:
            stamp.setdefault("failed", {})[suite] = now[suite]
            tail = "\n".join(out.splitlines()[-60:])
            stamp.setdefault("failedOutput", {})[suite] = tail
            failures.append((suite, tail, False))
    save_stamp(stamp)

    if not failures:
        names = ", ".join(todo[:-1]) + " and " + todo[-1] if len(todo) > 1 else todo[0]
        msg = f"Tests passed ({names})."
        print(json.dumps({"systemMessage": msg}) if args.hook else msg)
        return 0
    report = "\n\n".join(f"== {s} tests failed ==\n{out}" for s, out, _ in failures)
    hints = {"render": "\nRender diffs: tests/render/output/report.html. If a look change is intended, "
                       "check it, then run py tests/render.py --update.",
             "lint": "\nLint: py -m ruff check --fix fixes some of these; the rules are in pyproject.toml."}
    if args.hook and all(stuck for _, _, stuck in failures):
        print(json.dumps({"systemMessage": "Tests still failing after Claude's last attempt:\n" + report}))
        return 0
    print(report + "".join(hints.get(s, "") for s, _, _ in failures), file=sys.stderr)
    return 2 if args.hook else 1


if __name__ == "__main__":
    sys.exit(main())
