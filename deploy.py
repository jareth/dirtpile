"""Publish the Topsoil site: assemble dist/ from site/ and the latest build, then upload
it to the host over SSH.

    py deploy.py                       assemble dist/ and say what would be uploaded
    py deploy.py --upload              assemble dist/ and upload it
    py deploy.py --upload --host user@example.com --dir public_html/site

The host and folder can also come from TOPSOIL_SSH and TOPSOIL_DIR. Uploading uses the
ssh and scp that come with Windows (or any OpenSSH), with your SSH key: no password is
stored or asked for here (ssh itself asks if it needs one).

What dist/ holds:
  index.html           site/index.html, pointing at the hashed files below
  app.<hash>.js        site/app.js        } named by a hash of their contents, so
  style.<hash>.css     site/style.css     } browsers can cache them for a year
  fonts/               site/fonts/: each .woff2 named by a hash of its contents too
                       (style.css's /fonts/ URLs rewritten to match), licences as they are
  .htaccess, robots.txt  from hosting/
  data/build/home.json and data/build/<version>/   the latest build (py build.py)

Upload order, so a visitor never sees a half-published site: the new data folder
(uploaded under a temporary name, then renamed), the hashed files, home.json, then
index.html. Afterwards the host keeps the newest two data folders (as build.py does
locally) and drops hashed files (fonts included) more than a week old.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(ROOT, "site")
BUILD = os.path.join(ROOT, "data", "build")
HOSTING = os.path.join(ROOT, "hosting")
DIST = os.path.join(ROOT, "dist")
DEFAULT_DIR = "public_html/site"  # the subdomain's folder on shared hosting
KEEP_VERSIONS = 2

# What the published data may contain (build.py, write_site). Anything else stops the
# deploy: reviewers' names and review text must never reach the public site.
CORE_FIELDS = {"slug", "name", "region", "state", "genres", "tags", "inferred", "latestUpload",
               "lastReviewed", "reviews", "reviews30", "reviewBuzz", "plays", "plays90", "lastPlayed"}
DETAIL_FIELDS = {"summary", "soundsLike", "links", "related"}
HOME_FIELDS = {"version", "builtAt", "counts", "airplayFrom", "regions", "stubs", "styles", "names",
               "fresh", "states"}


def hashed(name, data):
    stem, ext = os.path.splitext(name)
    return f"{stem}.{hashlib.sha256(data).hexdigest()[:10]}{ext}"


def hash_font_urls(css, names):
    """Point style.css's /fonts/<name>.woff2 URLs at the hashed copies."""
    def swap(m):
        key = f"fonts/{m.group(1)}"
        if key not in names:
            sys.exit(f"site/style.css refers to /{key}, which site/fonts/ doesn't have")
        return f"/fonts/{names[key]}"
    return re.sub(r"/fonts/([\w.-]+\.woff2)", swap, css)


def check_data(version):
    """Stop if the build holds fields the site isn't meant to publish."""
    with open(os.path.join(BUILD, "home.json"), encoding="utf-8") as f:
        home = json.load(f)
    problems = []
    if set(home) - HOME_FIELDS:
        problems.append(f"home.json: {sorted(set(home) - HOME_FIELDS)}")
    if set(home["fresh"]["fields"]) - CORE_FIELDS:
        problems.append(f"home.json fresh: {sorted(set(home['fresh']['fields']) - CORE_FIELDS)}")
    with open(os.path.join(BUILD, version, "core.json"), encoding="utf-8") as f:
        core = json.load(f)
    if set(core["fields"]) - CORE_FIELDS:
        problems.append(f"core.json: {sorted(set(core['fields']) - CORE_FIELDS)}")
    details = os.path.join(BUILD, version, "details")
    extra = set()
    for name in os.listdir(details):
        with open(os.path.join(details, name), encoding="utf-8") as f:
            for d in json.load(f).values():
                extra |= set(d) - DETAIL_FIELDS
    if extra:
        problems.append(f"details: {sorted(extra)}")
    if problems:
        sys.exit("Not deploying: the build has fields the site doesn't publish (update the lists "
                 "in deploy.py only if they are safe to make public):\n  " + "\n  ".join(problems))


def assemble():
    """Build dist/ and return (version, hashed file names)."""
    with open(os.path.join(BUILD, "home.json"), encoding="utf-8") as f:
        version = json.load(f)["version"]
    if not os.path.isdir(os.path.join(BUILD, version)):
        sys.exit(f"data/build/{version} is missing: run py build.py")
    check_data(version)

    if os.path.isdir(DIST):
        shutil.rmtree(DIST)
    os.makedirs(os.path.join(DIST, "data", "build"))
    with open(os.path.join(SITE, "index.html"), encoding="utf-8") as f:
        page = f.read()
    names = {}
    # Fonts first: style.css refers to them, so its hash covers theirs.
    fonts = os.path.join(SITE, "fonts")
    if os.path.isdir(fonts):
        os.makedirs(os.path.join(DIST, "fonts"))
        for name in sorted(os.listdir(fonts)):
            with open(os.path.join(fonts, name), "rb") as f:
                data = f.read()
            out = name
            if name.endswith(".woff2"):
                out = names[f"fonts/{name}"] = hashed(name, data)
            with open(os.path.join(DIST, "fonts", out), "wb") as f:
                f.write(data)
    for name in ("app.js", "style.css"):
        with open(os.path.join(SITE, name), "rb") as f:
            data = f.read()
        if name == "style.css":
            data = hash_font_urls(data.decode("utf-8"), names).encode("utf-8")
        names[name] = hashed(name, data)
        with open(os.path.join(DIST, names[name]), "wb") as f:
            f.write(data)
        ref = f'"/{name}"'
        if page.count(ref) != 1:
            sys.exit(f"site/index.html should refer to {ref} exactly once")
        page = page.replace(ref, f'"/{names[name]}"')
    with open(os.path.join(DIST, "index.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    for name in os.listdir(HOSTING):
        shutil.copy2(os.path.join(HOSTING, name), DIST)
    shutil.copy2(os.path.join(BUILD, "home.json"), os.path.join(DIST, "data", "build"))
    shutil.copytree(os.path.join(BUILD, version), os.path.join(DIST, "data", "build", version))

    files = sum(len(fs) for _, _, fs in os.walk(DIST))
    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(DIST) for f in fs)
    print(f"dist/: {files} files, {size / 1024 / 1024:.1f} MB (data version {version}; "
          f"{names['app.js']}, {names['style.css']})")
    return version, names


# What upload() puts into ssh arguments and remote shell commands (review S4). The
# remote shell sees these unquoted, so only plain names get through.
VERSION_RE = re.compile(r"\d{8}T\d{6}")  # a build folder, as build.py names them
# A folder under the home folder: plain segments, no ".", "..", "~" or leading "/" or "-".
REMOTE_SEGMENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
# [user@]host or an ssh config alias; never starts with "-", which ssh would read as an option.
HOST_RE = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9._-]*@)?[A-Za-z0-9_][A-Za-z0-9.-]*")


def check_upload_inputs(host, remote, version):
    """Stop before any ssh or scp call if an input could change what the remote
    commands do (they include rm -rf and find -delete)."""
    problems = []
    if not (isinstance(host, str) and HOST_RE.fullmatch(host)):
        problems.append(f"SSH destination {host!r}: expected user@host or an ssh alias")
    segments = remote.split("/") if isinstance(remote, str) else [""]
    if not all(REMOTE_SEGMENT_RE.fullmatch(seg) and seg not in (".", "..") for seg in segments):
        problems.append(f"remote folder {remote!r}: expected a folder under your home folder, "
                        f"like {DEFAULT_DIR} (no '..', '~', spaces or a leading '/')")
    if not (isinstance(version, str) and VERSION_RE.fullmatch(version)):
        problems.append(f"data version {version!r}: expected a build folder name like 20261220T101500")
    if problems:
        sys.exit("Not uploading:\n  " + "\n  ".join(problems))


def run(cmd, capture=False):
    print("  $ " + " ".join(cmd))
    r = subprocess.run(cmd, capture_output=capture, text=True)
    if r.returncode:
        sys.exit(f"failed ({r.returncode}){': ' + r.stderr.strip() if capture and r.stderr else ''}")
    return r.stdout if capture else ""


def upload(host, remote, version, names):
    ssh, scp = shutil.which("ssh"), shutil.which("scp")
    if not (ssh and scp):
        sys.exit("ssh and scp are needed (Windows: Settings > Optional features > OpenSSH Client)")
    check_upload_inputs(host, remote, version)
    data = f"{remote}/data/build"
    have = run([ssh, host, f"mkdir -p {data} && test -d {data}/{version} && echo have || echo need"],
               capture=True).strip()
    if have == "need":
        print(f"uploading data/build/{version} (about 260 files)")
        run([ssh, host, f"rm -rf {data}/{version}.part"])
        run([scp, "-r", "-q", os.path.join(DIST, "data", "build", version), f"{host}:{data}/{version}.part"])
        run([ssh, host, f"mv {data}/{version}.part {data}/{version}"])
    else:
        print(f"data/build/{version} is already on the host")
    top = [os.path.join(DIST, n) for n in (names["app.js"], names["style.css"], ".htaccess", "robots.txt")]
    run([scp, "-q"] + top + [f"{host}:{remote}/"])
    if os.path.isdir(os.path.join(DIST, "fonts")):
        run([scp, "-r", "-q", os.path.join(DIST, "fonts"), f"{host}:{remote}/"])
    # home.json, then index.html: each copied beside the old one, then swapped in.
    run([scp, "-q", os.path.join(DIST, "data", "build", "home.json"), f"{host}:{data}/home.json.part"])
    run([scp, "-q", os.path.join(DIST, "index.html"), f"{host}:{remote}/index.html.part"])
    run([ssh, host, " && ".join([
        f"mv {data}/home.json.part {data}/home.json",
        f"mv {remote}/index.html.part {remote}/index.html",
        # Newest two data folders stay (a page open during a deploy keeps working).
        f"cd {data} && (ls -d [0-9]*T[0-9]* 2>/dev/null | sort | head -n -{KEEP_VERSIONS} | xargs -r rm -rf)",
        f"cd ~ && find {remote} -maxdepth 2 -type f \\( -name 'app.*.js' -o -name 'style.*.css' "
        f"-o -path '{remote}/fonts/*.woff2' \\) -mtime +7 -delete",
    ])])
    print(f"published data version {version}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upload", action="store_true", help="upload dist/ to the host")
    ap.add_argument("--host", default=os.environ.get("TOPSOIL_SSH"), help="SSH destination, user@host")
    ap.add_argument("--dir", default=os.environ.get("TOPSOIL_DIR", DEFAULT_DIR),
                    help=f"site folder on the host, from your home folder (default {DEFAULT_DIR})")
    args = ap.parse_args()
    version, names = assemble()
    if not args.upload:
        print("Not uploaded. To publish: py deploy.py --upload --host user@host")
        return
    if not args.host:
        sys.exit("Give the SSH destination: --host user@host (or set TOPSOIL_SSH)")
    upload(args.host, args.dir.rstrip("/"), version, names)


if __name__ == "__main__":
    main()
