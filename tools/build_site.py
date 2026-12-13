"""Builds one KiCad Plugin and Content Manager (PCM) repository for several plugins, from their GitHub releases.

    python tools/build_site.py site SOURCES_DIR BASE_URL OUT_DIR [--name NAME] [--keep N]
        # A source folder's keep.txt (N) or else --keep N lists only the N newest versions of each package.
        # SOURCES_DIR has one subfolder per plugin repository, holding that repository's release entries
        # (*.pcm.json, one per release, written by the plugin's release workflow) and optionally its newest package
        # zip (*.zip, only for resources/icon.png). OUT_DIR gets repository.json, packages.json, resources.zip,
        # index.html and .nojekyll.
    python tools/build_site.py check-no-key FILE_OR_DIR ...
        # fails when a PEM private key is inside (a file, a folder, or a zip in it)

In KiCad: Plugin and Content Manager > Manage... > + , paste BASE_URL/repository.json.

An entry file is {"package": metadata without versions, "version": one version with download_url, download_sha256,
download_size and install_size}, as GroundTruth's tools/make_pcm_repository.py `entry` writes it.

The files follow KiCad's PCM schema (go.kicad.org/pcm/schemas/v1 and v2, which differ only in the optional
`schema_version` and stricter license / type checks; none is set here, so one set of files serves KiCad clients of
either kind: GitHub Pages can't pick a file by the client's Accept header). The archive's own metadata.json has no
download_* fields (KiCad's rule); they are only in packages.json.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

PEM = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")
DEFAULT_NAME = "afkiwers KiCad plugins"
DEFAULT_MAINTAINER = {"name": "Andre Iwers", "contact": {"web": "https://github.com/afkiwers"}}
VERSION_FIELDS = ("version", "download_url", "download_sha256", "download_size", "install_size")


class SiteError(Exception):
    """A problem in the input that must stop the build (malformed entry, duplicate identifier, no package at all)."""


def version_key(text: str) -> tuple:
    """A version "major.minor.patch" as a tuple of ints, for sorting."""
    try:
        return tuple(int(p) for p in text.split("."))
    except (ValueError, AttributeError) as exc:
        raise SiteError(f"bad version number {text!r}") from exc


def load_entry(path: Path) -> dict:
    """One release entry file, checked: it must hold a package with an identifier and a version with the
    download fields. Raises SiteError naming the file otherwise."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SiteError(f"{path}: not readable JSON ({exc})") from exc
    package = data.get("package") if isinstance(data, dict) else None
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(package, dict) or not isinstance(version, dict):
        raise SiteError(f"{path}: needs a 'package' and a 'version' object")
    if not package.get("identifier"):
        raise SiteError(f"{path}: package has no identifier")
    missing = [k for k in VERSION_FIELDS if k not in version]
    if missing:
        raise SiteError(f"{path}: version lacks {', '.join(missing)}")
    version_key(str(version["version"]))
    return data


def group_packages(entries: list[dict]) -> dict:
    """The package object for these entries (all of one identifier): the newest entry's metadata with every
    entry's version, newest first, one per version number."""
    entries = sorted(entries, key=lambda e: version_key(str(e["version"]["version"])), reverse=True)
    package = dict(entries[0]["package"])
    seen, versions = set(), []
    for e in entries:
        v = e["version"]
        if v["version"] not in seen:
            seen.add(v["version"])
            versions.append(v)
    package["versions"] = versions
    return package


def parse_keep(value, where: str = "keep") -> int:
    """The number of newest versions to keep, from an int or text such as "2": a whole number >= 1.
    Raises SiteError naming `where` otherwise."""
    try:
        n = int(str(value).strip())
    except ValueError:
        raise SiteError(f"{where}: {str(value).strip()!r} is not a whole number (keep=N needs N >= 1)") from None
    if n < 1:
        raise SiteError(f"{where}: keep must be at least 1, not {n}")
    return n


def _keep_arg(text: str) -> int:
    """argparse type for --keep: parse_keep, with a SiteError turned into an argparse error message."""
    try:
        return parse_keep(text, "--keep")
    except SiteError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def collect(sources_dir: Path, warn=print, keep: int | None = None) -> list[tuple[dict, Path | None]]:
    """[(package object, newest package zip or None)] for every source folder with entries, sorted by identifier.
    A folder's identifier.txt (optional) limits it to that package identifier. A folder's keep.txt (optional, one
    whole number >= 1) limits each package to that many newest versions; `keep` is the default for folders without
    one (None: all versions).
    A folder without entries is skipped with a warning; one identifier in two folders is an error."""
    result, owner = [], {}
    for folder in sorted(p for p in sources_dir.iterdir() if p.is_dir()):
        files = sorted(folder.glob("*.pcm.json"))
        if not files:
            warn(f"warning: {folder.name}: no release entries, skipped")
            continue
        only = folder / "identifier.txt"        # optional: keep one identifier (a repo's older releases used an older identifier)
        wanted = only.read_text(encoding="utf-8").strip() if only.is_file() else None
        by_id: dict[str, list[dict]] = {}
        for f in files:
            e = load_entry(f)
            if wanted and e["package"]["identifier"] != wanted:
                warn(f"warning: {f.name}: identifier {e['package']['identifier']!r} is not {wanted!r}, skipped")
                continue
            by_id.setdefault(e["package"]["identifier"], []).append(e)
        keep_file = folder / "keep.txt"
        n_keep = (parse_keep(keep_file.read_text(encoding="utf-8"), f"{folder.name}/keep.txt")
                  if keep_file.is_file() else keep)
        zips = sorted(folder.glob("*.zip"))
        for ident, entries in by_id.items():
            if ident in owner:
                raise SiteError(f"duplicate package identifier {ident!r} in {owner[ident]} and {folder.name}")
            owner[ident] = folder.name
            package = group_packages(entries)
            if n_keep is not None:      # versions are newest first: keep the first n_keep
                package["versions"] = package["versions"][:n_keep]
            result.append((package, zips[-1] if zips else None))
    return sorted(result, key=lambda r: r[0]["identifier"])


def _resource(url: str, data: bytes, now: datetime) -> dict:
    """A repository.json reference to one published file: its URL, SHA-256 and update time."""
    return {"url": url, "sha256": hashlib.sha256(data).hexdigest(), "update_timestamp": int(now.timestamp()),
            "update_time_utc": now.strftime("%Y-%m-%d %H:%M:%S")}


def _dump(obj: dict) -> bytes:
    """JSON text of obj as UTF-8 bytes."""
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def index_html(name: str, repo_url: str, packages: list[dict]) -> bytes:
    """A small page listing the plugins with their newest versions and how to add the repository in KiCad."""
    e = html.escape
    rows = "\n".join(
        f"<li><strong>{e(p['name'])}</strong> {e(p['versions'][0]['version'])}"
        f" &ndash; {e(p.get('description', ''))}"
        + (f" (<a href=\"{e(p['resources']['homepage'])}\">homepage</a>)"
           if isinstance(p.get("resources"), dict) and str(p["resources"].get("homepage", "")).startswith("https://")
           else "")
        + "</li>"
        for p in packages)
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{e(name)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:46em;margin:2em auto;padding:0 1em}}
code{{background:#eee;padding:.1em .4em;border-radius:3px}}</style></head>
<body><h1>{e(name)}</h1>
<p>A KiCad Plugin and Content Manager repository. Repository URL:</p>
<p><code>{e(repo_url)}</code></p>
<ol><li>In KiCad open <em>Plugin and Content Manager</em> &gt; <em>Manage...</em></li>
<li>Click <em>+</em> and paste the URL above, then <em>Save</em></li>
<li>Pick the repository in the list, select a plugin, <em>Install</em>, then <em>Apply Pending Changes</em></li></ol>
<h2>Plugins</h2>
<ul>
{rows}
</ul></body></html>
"""
    return page.encode("utf-8")


def site(sources: list[tuple[dict, Path | None]], base_url: str, now: datetime, name: str = DEFAULT_NAME,
         warn=print) -> dict[str, bytes]:
    """The repository's files {name: bytes}: packages.json, resources.zip (<identifier>/icon.png per package, the
    icon KiCad lists), repository.json pointing at both, index.html and .nojekyll."""
    if not sources:
        raise SiteError("no package found in any source")
    packages = [p for p, _ in sources]
    base = base_url.rstrip("/")
    res = io.BytesIO()
    with zipfile.ZipFile(res, "w", zipfile.ZIP_DEFLATED) as out:
        for package, zip_path in sources:
            icon = None
            if zip_path is not None:
                with zipfile.ZipFile(zip_path) as src:
                    if "resources/icon.png" in src.namelist():
                        icon = src.read("resources/icon.png")
            if icon is None:
                warn(f"warning: {package['identifier']}: no resources/icon.png, no icon")
            else:
                out.writestr(f"{package['identifier']}/icon.png", icon)
    resources = res.getvalue()
    packages_json = _dump({"packages": packages})
    repository = {
        "$schema": "https://go.kicad.org/pcm/schemas/v1#/definitions/Repository",
        "name": name,
        "maintainer": DEFAULT_MAINTAINER,
        "packages": _resource(f"{base}/packages.json", packages_json, now),
        "resources": _resource(f"{base}/resources.zip", resources, now),
    }
    return {"repository.json": _dump(repository), "packages.json": packages_json, "resources.zip": resources,
            "index.html": index_html(name, f"{base}/repository.json", packages), ".nojekyll": b""}


def key_inside(path: Path) -> list[str]:
    """The files under `path` (a file, a folder, or the files inside a zip) that hold a PEM private key."""
    found = []
    files = [p for p in path.rglob("*") if p.is_file() and ".git" not in p.parts] if path.is_dir() else [path]
    for p in files:
        data = p.read_bytes()
        if PEM.search(data):
            found.append(str(p))
        if p.suffix == ".zip":
            with zipfile.ZipFile(p) as z:
                found += [f"{p}!{n}" for n in z.namelist() if PEM.search(z.read(n))]
    return found


def main(argv: list[str] | None = None) -> int:
    """The two commands (see the module's docstring)."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("site")
    s.add_argument("sources", type=Path)
    s.add_argument("base_url")
    s.add_argument("out", type=Path)
    s.add_argument("--name", default=DEFAULT_NAME)
    s.add_argument("--keep", type=_keep_arg, default=None, metavar="N",
                   help="list only the N newest versions of a package (default: all); a source's keep.txt wins")
    c = sub.add_parser("check-no-key")
    c.add_argument("paths", type=Path, nargs="+")
    args = ap.parse_args(argv)
    if args.cmd == "site":
        try:
            files = site(collect(args.sources, keep=args.keep), args.base_url, datetime.now(UTC), args.name)
        except SiteError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        args.out.mkdir(parents=True, exist_ok=True)
        for fname, data in files.items():
            (args.out / fname).write_bytes(data)
        for p in json.loads(files["packages.json"])["packages"]:
            print(f"{p['identifier']}: {len(p['versions'])} version(s), newest {p['versions'][0]['version']}")
        print(f"written to {args.out}")
        return 0
    found = [f for p in args.paths for f in key_inside(p)]
    if found:
        print("a private key is in: " + ", ".join(found), file=sys.stderr)
        return 1
    print("no private key found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
