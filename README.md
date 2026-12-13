# kicad-plugins

One KiCad Plugin and Content Manager (PCM) repository for several plugins. This repository only builds the index:
every plugin keeps its own repository and releases.

## For users

Add this URL to KiCad once:

    https://afkiwers.github.io/kicad-plugins/repository.json

1. KiCad: **Plugin and Content Manager > Manage... > +**
2. Paste the URL, **Save**.
3. Choose the repository in the list, select a plugin, **Install**, then **Apply Pending Changes**.

New releases show up as updates. Opening https://afkiwers.github.io/kicad-plugins/ in a browser lists the plugins.

Plugins in it (see [sources.txt](sources.txt)): GroundTruth (return-path / EMI analysis) and the InvenTree BOM uploader.

## For maintainers

The workflow `.github/workflows/publish.yml` reads [sources.txt](sources.txt), downloads each repository's release
entries (`*.pcm.json`) and its newest package zip (for the icon), runs `tools/build_site.py` and deploys the result to
GitHub Pages. It runs on demand, daily, and when a plugin repository sends the `plugin-released` event.

### Add a plugin

1. In the plugin repository, its release workflow attaches the package `<name>-pcm.zip` and an entry file
   `<name>-pcm.zip.pcm.json` (`tools/make_pcm_repository.py entry ZIP URL OUT.json` in GroundTruth) to every release.
   The entry is `{"package": {...metadata without versions}, "version": {...with download_url, download_sha256,
   download_size, install_size}}`; the zip holds `metadata.json` and `resources/icon.png`.
2. Add one line `owner/repo` to `sources.txt`, optionally followed, in either order, by a package identifier (only
   releases with that identifier are used) and `keep=N` (N >= 1: KiCad lists only the N newest versions; the GitHub
   releases are not touched; without it all versions are listed). Example:
   `owner/repo io.example.plugin keep=1`. Package identifiers must be unique across the repositories; a duplicate fails the build.
3. Optional, for an immediate rebuild after a release: in the plugin repository add the secret
   `PLUGINS_DISPATCH_TOKEN`, a fine-grained personal access token with repository access to
   `afkiwers/kicad-plugins` only and the permission **Contents: Read and write** (GitHub lists
   `POST /repos/{owner}/{repo}/dispatches` under "Contents", write). In its release workflow, the secret goes through
   the job-level `env` (a step's own `env` is not reliably visible in its own `if`), and the last step is:

   ```yaml
   jobs:
     release:
       env:
         PLUGINS_DISPATCH_TOKEN: ${{ secrets.PLUGINS_DISPATCH_TOKEN }}
       steps:
         # ... build and upload the release ...
         - name: Tell the KiCad repository
           if: env.PLUGINS_DISPATCH_TOKEN != ''
           continue-on-error: true
           env:
             GH_TOKEN: ${{ secrets.PLUGINS_DISPATCH_TOKEN }}
           run: gh api repos/afkiwers/kicad-plugins/dispatches -f event_type=plugin-released
   ```

   Without it the daily run picks the release up.

### One-time setup

1. Create the repository `afkiwers/kicad-plugins` on GitHub (public) and push this one.
2. **Settings > Pages > Source: GitHub Actions**.
3. **Actions > Publish the KiCad repository > Run workflow** once.

### Local build and tests

    py -3.13 -m venv .venv
    .venv\Scripts\python -m pip install pytest
    .venv\Scripts\python -m pytest -q
    python tools/build_site.py site SOURCES_DIR https://afkiwers.github.io/kicad-plugins OUT_DIR
    python tools/build_site.py check-no-key OUT_DIR

`SOURCES_DIR` has one folder per plugin repository with its `*.pcm.json` entries and optionally its newest
`*-pcm.zip`. Python 3.11, standard library only.

## Licence

MIT, see [LICENSE](LICENSE).
