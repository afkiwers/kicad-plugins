"""Tests of tools/build_site.py on synthetic release entries."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_site as bs

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
URL = "https://example.github.io/kicad-plugins"
ICON = b"\x89PNG\r\n\x1a\nfake-icon"


def make_entry(ident: str, version: str, name: str = "Plugin") -> dict:
    """A release entry in the format of the plugins' release workflows."""
    return {
        "package": {"name": name, "description": f"{name} description", "identifier": ident, "type": "plugin",
                    "author": {"name": "A. Engineer"}, "license": "MIT", "resources": {"homepage": "https://example.org"}},
        "version": {"version": version, "status": "stable", "kicad_version": "10.0",
                    "download_url": f"https://example.org/{ident}-{version}.zip", "download_sha256": "ab" * 32,
                    "download_size": 100, "install_size": 300},
    }


def write_source(root: Path, folder: str, entries: list[dict], icon: bool = True) -> None:
    """A source folder with entry files and (optionally) a package zip holding an icon."""
    d = root / folder
    d.mkdir(parents=True)
    for e in entries:
        (d / f"{e['package']['identifier']}-{e['version']['version']}-pcm.zip.pcm.json").write_text(json.dumps(e))
    if icon:
        with zipfile.ZipFile(d / "pkg-pcm.zip", "w") as z:
            z.writestr("resources/icon.png", ICON + folder.encode())
            z.writestr("metadata.json", "{}")


@pytest.fixture
def sources(tmp_path):
    """Two packages with several versions each."""
    root = tmp_path / "sources"
    write_source(root, "a__one", [make_entry("io.example.one", v, "One") for v in ("1.2.0", "1.10.0", "1.9.3")])
    write_source(root, "b__two", [make_entry("io.example.two", v, "Two") for v in ("0.1.0", "0.2.0")])
    return root


def test_site_structure_and_hashes(sources):
    """repository.json, packages.json and resources.zip agree; versions are sorted newest first."""
    files = bs.site(bs.collect(sources), URL + "/", NOW)
    assert set(files) == {"repository.json", "packages.json", "resources.zip", "index.html", ".nojekyll"}
    repo = json.loads(files["repository.json"])
    assert repo["name"] == bs.DEFAULT_NAME
    assert repo["maintainer"]["name"] == "Andre Iwers"
    for key, fname in (("packages", "packages.json"), ("resources", "resources.zip")):
        assert repo[key]["url"] == f"{URL}/{fname}"
        assert repo[key]["sha256"] == hashlib.sha256(files[fname]).hexdigest()
        assert repo[key]["update_timestamp"] == int(NOW.timestamp())
    pk = json.loads(files["packages.json"])["packages"]
    assert [p["identifier"] for p in pk] == ["io.example.one", "io.example.two"]
    assert [v["version"] for v in pk[0]["versions"]] == ["1.10.0", "1.9.3", "1.2.0"]
    assert [v["version"] for v in pk[1]["versions"]] == ["0.2.0", "0.1.0"]
    assert all("versions" not in v for p in pk for v in p["versions"])
    with zipfile.ZipFile(io.BytesIO(files["resources.zip"])) as z:
        assert sorted(z.namelist()) == ["io.example.one/icon.png", "io.example.two/icon.png"]
        assert z.read("io.example.one/icon.png") == ICON + b"a__one"
    page = files["index.html"].decode()
    assert "repository.json" in page and "One" in page and "1.10.0" in page


def test_duplicate_identifier_fails(tmp_path):
    """One identifier in two source repositories is an error."""
    write_source(tmp_path, "a", [make_entry("io.example.x", "1.0.0")])
    write_source(tmp_path, "b", [make_entry("io.example.x", "2.0.0")])
    with pytest.raises(bs.SiteError, match="duplicate package identifier"):
        bs.collect(tmp_path)


def test_empty_source_is_skipped_with_warning(sources):
    """A source folder without entries gives a warning and the others are still built."""
    (sources / "c__empty").mkdir()
    warnings = []
    found = bs.collect(sources, warn=warnings.append)
    assert len(found) == 2
    assert any("c__empty" in w for w in warnings)


def test_identifier_file_filters_old_identifiers(tmp_path):
    """identifier.txt in a source folder drops entries of another identifier (a repo's older releases)."""
    write_source(tmp_path, "a", [make_entry("io.example.new", "2.0.0"), make_entry("io.example.old", "1.0.0")])
    (tmp_path / "a" / "identifier.txt").write_text("io.example.new\n")
    found = bs.collect(tmp_path, warn=lambda m: None)
    assert [p["identifier"] for p, _ in found] == ["io.example.new"]


def test_nothing_at_all_fails(tmp_path):
    """No package in any source is an error, not an empty repository."""
    (tmp_path / "x").mkdir()
    with pytest.raises(bs.SiteError):
        bs.site(bs.collect(tmp_path, warn=lambda m: None), URL, NOW)


@pytest.mark.parametrize("text", ["not json", "[]", '{"package": {"identifier": "i"}}',
                                  '{"package": {}, "version": {}}',
                                  '{"package": {"identifier": "i"}, "version": {"version": "1.0.0"}}'])
def test_malformed_entry_fails(tmp_path, text):
    """Unreadable or incomplete entries stop the build."""
    d = tmp_path / "bad"
    d.mkdir()
    (d / "x.pcm.json").write_text(text)
    with pytest.raises(bs.SiteError):
        bs.collect(tmp_path)


def test_bad_version_number_fails(tmp_path):
    """A version that is not dotted integers stops the build."""
    write_source(tmp_path, "a", [make_entry("io.example.x", "1.x")])
    with pytest.raises(bs.SiteError, match="version"):
        bs.collect(tmp_path)


def test_missing_icon_warns(tmp_path):
    """A source without a package zip builds, with a warning and no icon."""
    write_source(tmp_path, "a", [make_entry("io.example.x", "1.0.0")], icon=False)
    warnings = []
    files = bs.site(bs.collect(tmp_path), URL, NOW, warn=warnings.append)
    assert any("icon" in w for w in warnings)
    with zipfile.ZipFile(io.BytesIO(files["resources.zip"])) as z:
        assert z.namelist() == []


def test_cli_site_and_check_no_key(sources, tmp_path):
    """The command line writes the site and the key check passes on it, then fails on a planted key."""
    out = tmp_path / "site"
    assert bs.main(["site", str(sources), URL, str(out)]) == 0
    assert (out / "repository.json").is_file()
    assert bs.main(["check-no-key", str(out), str(sources)]) == 0
    (out / "oops.txt").write_bytes(b"-----BEGIN RSA PRIVATE KEY-----\nabc")
    assert bs.main(["check-no-key", str(out)]) == 1


def test_check_no_key_looks_inside_zips(tmp_path):
    """A key inside a zip is found."""
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("k.pem", "-----BEGIN PRIVATE KEY-----\nxx")
    assert f"{z}!k.pem" in bs.key_inside(z)


GT_SCRIPT = Path.home() / "OneDrive/Documents/github/GroundTruth/tools/make_pcm_repository.py"


def test_entry_in_groundtruth_format_is_accepted(tmp_path):
    """An entry written by GroundTruth's own `entry` command (when that script is on this machine), or else a
    fixture in its exact format, builds into the site."""
    meta = {"$schema": "https://go.kicad.org/pcm/schemas/v1", "name": "GT", "description": "d",
            "identifier": "io.example.gt", "type": "plugin", "author": {"name": "A. Engineer"}, "license": "MIT",
            "resources": {}, "versions": [{"version": "3.4.5", "status": "stable", "kicad_version": "10.0"}]}
    zip_path = tmp_path / "gt-pcm.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("metadata.json", json.dumps(meta))
        z.writestr("resources/icon.png", ICON)
    if GT_SCRIPT.is_file():
        spec = importlib.util.spec_from_file_location("gt_repo", GT_SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        entry = mod.entry(zip_path, "https://example.org/gt-pcm.zip")
    else:
        pkg = {k: v for k, v in meta.items() if k not in ("versions", "$schema")}
        ver = dict(meta["versions"][0], download_url="https://example.org/gt-pcm.zip", download_sha256="cd" * 32,
                   download_size=1, install_size=2)
        entry = {"package": pkg, "version": ver}
    src = tmp_path / "src" / "gt"
    src.mkdir(parents=True)
    (src / "gt-pcm.zip.pcm.json").write_text(json.dumps(entry))
    (src / "gt-pcm.zip").write_bytes(zip_path.read_bytes())
    files = bs.site(bs.collect(tmp_path / "src"), URL, NOW)
    pk = json.loads(files["packages.json"])["packages"][0]
    assert pk["identifier"] == "io.example.gt" and pk["versions"][0]["version"] == "3.4.5"
    assert pk["versions"][0]["download_url"] == "https://example.org/gt-pcm.zip"
