# How changes are made

## Branches
- `main` always holds code that passed CI. Nobody commits to it directly.
- One branch per change, named by kind: `feat/plastic-panel`, `fix/layout-transform`, `docs/walkthrough`,
  `ci/mac-build`.
- Open a pull request into `main`. CI runs the tests and builds both installers for every PR, and the built files
  are attached to the CI run (Actions > the run > Artifacts) so they can be tried before merging.
- Merge with **Squash and merge**, so each PR is one commit on `main`.

## Shared modules
GM's Screen owns `pipeline_core.py`, `roundtrip.py`, `levelsync.py` and `ue_import.py`. Edit them in
`gm_screen/gmscreen/core/` (or `gmscreen/scripts/ue_import.py`), then run

    python gm_screen/tools/sync_shared.py

to copy them into the add-ons and the Unreal bridge. CI fails if any copy differs.

## Versions and releases
1. In the PR that finishes a version, bump the versions that changed: `APP_VERSION` in
   `gm_screen/gmscreen/core/constants.py`, `bl_info["version"]` + README title of an add-on, `BRIDGE_VERSION`, the
   Painter plugin version. Move the `[Unreleased]` notes in `CHANGELOG.md` under the new version.
2. After it is merged: GitHub > **Actions > Release > Run workflow** (on `main`, version empty). Or push a tag
   yourself: `git tag v1.4.2 && git push origin v1.4.2`.
3. The **Release** workflow builds the Windows installer and the Mac zip, creates the tag `vX.Y.Z` if needed, and
   publishes a GitHub Release with both attached and the CHANGELOG section as notes. It refuses a version that is
   not `APP_VERSION`.

Installers and zips are never committed (`.gitignore` blocks them).

## Commit messages
Short imperative summary line (`Fix layout sync with unit scale 0.01`), blank line, then why if it is not obvious.
