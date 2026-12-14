# How changes are made

## Branches
- `main` always holds code that passed CI. Nobody commits to it directly.
- One branch per change, named by kind: `feat/new-category`, `fix/layout-transform`, `docs/walkthrough`,
  `ci/mac-build`.
- Open a pull request into `main`. CI runs the tests and builds both installers for every PR, and the built files
  are attached to the CI run (Actions > the run > Artifacts) so they can be tried before merging.
- Merge with **Squash and merge**, so each PR is one commit on `main`.

## Shared code
`src/gms_core` is the only copy of the shared rules. GM's Screen, the Blender add-on, the Unreal bridge and the
Painter plugin get copies at build time (`tools/vendor.py`); never edit a copy. `tests/test_repo.py` fails if a
second copy is committed, and `tests/test_names.py` fails if an app uses a `gms_core` name that does not exist.

## Versions and releases
1. In the PR that finishes a version, set the same version in `APP_VERSION` (`src/gmscreen/__init__.py`), the
   add-on's `bl_info["version"]`, `BRIDGE_VERSION` and the Painter plugin's `PLUGIN_VERSION` (a test checks they
   agree), and add a `## [X.Y.Z]` section to `CHANGELOG.md`.
2. After it is merged: GitHub > **Actions > Release > Run workflow** (on `main`, version empty). Or push a tag
   yourself: `git tag v1.4.2 && git push origin v1.4.2`.
3. The **Release** workflow builds the Windows installer and the Mac zip, creates the tag `vX.Y.Z` if needed, and
   publishes a GitHub Release with both attached and the CHANGELOG section as notes. It refuses a version that is
   not `APP_VERSION`.

Installers and zips are never committed (`.gitignore` blocks them).

## Commit messages
Short imperative summary line (`Fix layout sync with unit scale 0.01`), blank line, then why if it is not obvious.

## Fast testing on Windows (no installer)
`tools\dev\dev_update.bat`: pulls the branch, builds GM's Screen from `src/` into `.dev\app`, installs the Blender
add-on, Painter plugin and Unreal bridge from it, and starts GM's Screen with its console showing errors. Needs Git
and Python 3.13 (python.org, with the `py` launcher). The first run makes `.venv`.
