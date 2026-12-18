"""Project-level actions: setup check, settings, folder layout changes, and adopting an existing project (Set up
from a folder, Convert, Check structure). Mixed into the main window."""
import logging
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from gms_core import layout, project, relayout, ue_paths
from ..core import jobs
from .dialogs import MovesDialog
from .settings_dialog import SettingsDialog


class ProjectActions:
    # ------------------------------------------------------------------ setup check
    def setup_check(self, show=False, dialog=None, auto_open=True):
        """Check this PC's setup for the open project in the background. show=True: always open the dialog;
        otherwise it opens only when your name is not set yet, and other problems become a notice."""
        from ..core import setupcheck
        settings, project = self.settings, self.project

        def done(rows):
            if not isinstance(rows, list) or project is not self.project:
                return
            bad = setupcheck.problems(rows)
            if dialog is not None:                # an open setup check window: update it in place
                try:
                    dialog.set_rows(rows)
                except RuntimeError:              # closed meanwhile
                    pass
            elif show:
                from .setup_dialog import SetupCheckDialog
                SetupCheckDialog(self, rows).exec()
                self.setup_check(auto_open=False)
            elif bad:
                self.notices.show_notice(
                    f"Setup: {len(bad)} thing{'s' if len(bad) != 1 else ''} to fix on this PC ("
                    + ", ".join(r["title"] for r in bad[:3]) + ("…" if len(bad) > 3 else "") + ").", "warn",
                    [("Open setup check", lambda: self.setup_check(show=True), "See what's missing and fix it")],
                    key="setup")
            else:
                self.notices.remove_key("setup")
        self.jobs.run("Checking setup", lambda _l, _c: setupcheck.run(settings, project), on_done=done, quiet=True)

    def setup_fix(self, fix, parent=None):
        """Run one Fix from the setup check (parent: the setup check window, so dialogs open on top of it)."""
        par = parent or self
        if fix.startswith("settings:"):
            self.open_settings(focus=fix.split(":", 1)[1], parent=par)
        elif fix == "install":
            from .first_run import install_all
            install_all(self.settings, par)
        elif fix == "ue_setup":
            self.setup_unreal_project(par)
        if parent is None:
            self.setup_check()

    def setup_unreal_project(self, parent=None):
        """Set it up (setup check): turn on the Python plugins and remote execution in the chosen .uproject and
        write GMScreen.json, right here; any problem is shown with what to do."""
        par = parent or self
        if not self.project:
            return
        up = ue_paths.uproject_for_root(self.project.root)
        if not up or not os.path.isfile(up):
            self.open_settings(focus="uproject", parent=par)
            return
        lines = []
        try:
            changed = ue_paths.setup_ue_project(up, self.project.root, log=lines.append)
        except Exception as e:  # noqa: BLE001
            logging.getLogger("gmscreen").exception("Set up Unreal project")
            QMessageBox.warning(par, "Set up Unreal project", f"Could not set up {os.path.basename(up)}:\n\n{e}")
            return
        QMessageBox.information(
            par, "Set up Unreal project",
            f"{os.path.basename(up)} is set up.\n\n" + ("\n".join(lines) + "\n\n" if lines else "") +
            "Files written (check them in):\n" + "\n".join(changed) +
            "\n\nRestart Unreal Editor if it is open, so it loads the Python plugins.")

    def status_key(self):
        from .widgets import status_legend_html
        box = QMessageBox(self)
        box.setWindowTitle("Status key")
        box.setTextFormat(Qt.RichText)
        box.setText(status_legend_html())
        box.exec()

    # ------------------------------------------------------------------ settings / folder layout
    def open_settings(self, focus=None, parent=None):
        dlg = SettingsDialog(self.settings, self.project, parent or self, focus=focus)
        if dlg.exec():
            self.refresh()
            req = getattr(dlg, "layout_request", None)
            if req:
                self.change_layout(*req)

    def change_layout(self, old, new):
        """Settings > Folder Layout: list the moves (background), review them, then move, save and fix links."""
        p = self.project
        if not p:
            return
        root = p.root

        def review(moves):
            if not isinstance(moves, list):
                return
            changed = [f"{layout.ROLE_HELP[r].split(' (')[0]}: {old.get(r)} → {new.get(r)}"
                       for r in layout.DEFAULTS if old.get(r) != new.get(r)]
            intro = ("<b>Change the folder layout</b><br>" + "<br>".join("• " + c for c in changed) +
                     f"<br><br>{len(moves)} file(s) or folder(s) move as listed below. Links inside .blend files are "
                     "fixed by Blender in the background.<br><br><b>Before you start:</b> close Blender and "
                     "Painter; keep Unreal open (its folders move next). Afterwards, check the result in to your "
                     "version control so the team gets it.")
            if not MovesDialog(root, moves, intro, self).exec():
                return
            have_blender = bool(self.settings["blender_exe"])

            def run(log, cancelled):
                remap = (lambda job: jobs.remap_paths(job, log, cancelled)) if have_blender else None
                out = relayout.apply(root, old, new, moves, log, remap, cancelled)
                if not out["ok"]:
                    raise RuntimeError("; ".join(out["errors"][:3]))
                return out
            def after(_r):
                layout.forget_roots()
                self.refresh()
                if ue_paths.uproject_for_root(root):     # Unreal follows Explorer
                    self.check_structure("<b>The folder layout changed.</b> Fix moves the Unreal side to match.")
            self.jobs.run("Changing folder layout", run, success_text="Folder layout changed.", on_done=after)
        self.jobs.run("Listing files to move", lambda _l, _c: relayout.plan(root, old, new), on_done=review,
                      quiet=True)

    # ------------------------------------------------------------------ adopting an existing project
    def setup_from_folder(self):
        """Welcome > Set up from a folder: make a folder (e.g. a fresh version-control workspace) a GM's Screen project,
        link its Unreal project, turn on what Unreal needs, install the integrations, then open Convert."""
        from gms_core import convert
        from ..core import integrations
        from .adopt import find_uproject_choice
        d = QFileDialog.getExistingDirectory(self, "Pick the project folder (for example your workspace)")
        if not d:
            return
        root = layout.find_root(d) or d
        if not os.path.isfile(project.config_path(root)):
            name, ok = QInputDialog.getText(self, "Project name", "Name of the project (used for the Unreal folder "
                                            "/Game/<Name>):", text=os.path.basename(os.path.normpath(root)))
            if not ok or not name.strip():
                return
            project.create(root, name.strip())
        up = ue_paths.uproject_for_root(root) or find_uproject_choice(self, root)
        if not up:
            if QMessageBox.question(self, "Unreal project", "No .uproject was found in this folder.\n\nPick the "
                                    "Unreal project now? (You can also do it later in Settings > Project.)") \
                    == QMessageBox.Yes:
                up, _ = QFileDialog.getOpenFileName(self, "Unreal project", root, "Unreal project (*.uproject)")
        settings = self.settings

        def work(log, cancelled):
            done, errors = [], []

            def step(what, fn):
                """Run one step; a failure is reported and the other steps still run."""
                try:
                    fn()
                except Exception as ex:  # noqa: BLE001 - every step's error goes into the report
                    logging.getLogger("gmscreen").exception("Set up from a folder: %s", what)
                    log(f"ERROR {what}: {ex}")
                    errors.append(f"{what}: {ex}")

            if up:
                def link():
                    project.set_project_setting(root, "uproject", up)
                    changed = ue_paths.setup_ue_project(up, root, log=log)
                    done.append(f"Linked {os.path.basename(up)} and turned on Python + remote execution "
                                f"({len(changed)} file(s) changed)")
                step("Setting up the Unreal project", link)
            if integrations.bundled_addons():
                missing = [w for w, have, bundled in integrations.status() if bundled and have != bundled]
                if missing:
                    step("Installing the Blender add-on",
                         lambda: integrations.install_blender(log, settings_exe=settings["blender_exe"]))
                    step("Installing the Painter plugin", lambda: integrations.install_painter(log))
                    step("Installing the Unreal bridge", lambda: integrations.install_unreal(log))
                    if not any(e.startswith("Installing") for e in errors):
                        done.append("Installed the Blender add-on, Painter plugin and Unreal bridge")
            return {"done": done, "errors": errors}

        def finished(res):
            if not isinstance(res, dict) or "done" not in res:      # the job itself failed
                res = {"done": [], "errors": [(res or {}).get("error", "unknown error") if isinstance(res, dict)
                                              else "unknown error"]}
            self.open_project(root)
            done, errors = res["done"], res["errors"]
            text = "\n".join("• " + x for x in done)
            if errors:
                text += ("\n\n" if text else "") + "These steps failed:\n" + "\n".join("• " + x for x in errors) + \
                    "\n\nThe full error is in the log (status bar > jobs > Setting up the project)."
                QMessageBox.warning(self, "Project set up", text)
            elif done:
                QMessageBox.information(self, "Project set up", text +
                                        "\n\nIf Unreal is open, restart it so the Python plugins and the bridge "
                                        "load. Then Convert moves your existing art and Unreal content into place.")
            files = convert.unsorted_files(root)
            if files or up:
                self.convert_project()
        self.jobs.run("Setting up the project", work, on_done=finished, quiet=True)

    def auto_link_uproject(self):
        """Opening a project with no Unreal project set: link the only .uproject in the project folder."""
        from gms_core import convert
        root = self.project.root
        if ue_paths.uproject_for_root(root):
            return
        found = convert.find_uprojects(root)
        if len(found) != 1:
            return
        project.set_project_setting(root, "uproject", found[0])
        try:
            ue_paths.setup_ue_project(found[0], root, log=lambda *_: None)
        except (OSError, RuntimeError) as e:
            self.warn(f"Could not set up {os.path.basename(found[0])}: {e}")
            return
        self.notices.show_notice(f"Linked the Unreal project {os.path.basename(found[0])} (Python and remote "
                                 "execution turned on; restart Unreal if it is open).", "info")

    def convert_project(self):
        if not self.project:
            return
        from .adopt import ConvertDialog
        ConvertDialog(self).exec()

    def check_structure(self, intro=""):
        if not self.project:
            return
        from .adopt import StructureDialog
        StructureDialog(self, intro).exec()
