"""Everything the pages ask the main window to do: change the tracker, open a task in its app, publish, create,
delete, Unreal levels, setup check, settings and folder layout changes.

MainWindow inherits Actions; the panels call these methods on the window (detail.DetailPanel(actions=window)).
Slow work runs in self.jobs (notices.JobTray): fn(log, cancelled) on a worker thread, on_done on the UI thread.
"""
import logging
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from gms_core import apps, layout, project, publish, relayout, ue_paths, unreal
from gms_core import model as pc
from gms_core.util import open_path
from .. import APP_NAME
from ..core import jobs
from .dialogs import MovesDialog, NewAssetDialog, NewEnvDialog
from .settings_dialog import SettingsDialog

APP_NAMES = {"blender_exe": "Blender", "painter_exe": "Substance 3D Painter",
             "designer_exe": "Substance 3D Designer", "ue_editor_exe": "Unreal Editor"}


class Actions:
    # ------------------------------------------------------------------ helpers
    def need_app(self, key):
        """True if the application path is set; else a notice with a button to the right Settings field."""
        if self.settings[key]:
            return True
        what = APP_NAMES.get(key, key)
        self.notices.show_notice(f"GM's Screen doesn't know where {what} is installed yet.", "warn",
                                 [("Set it in Settings", lambda: self.open_settings(focus=key),
                                   f"Settings > Applications > {what}")], key="need_" + key)
        return False

    def need_uproject(self):
        """The project's .uproject, or "" after a notice that says where to set it."""
        up = ue_paths.uproject_for_root(self.project.root) if self.project else ""
        if up:
            return up
        self.notices.show_notice("This project isn't linked to an Unreal project (.uproject) yet.", "warn",
                                 [("Link it in Settings", lambda: self.open_settings(focus="uproject"),
                                   "Settings > Project > UE project")], key="need_uproject")
        return ""

    def warn(self, text):
        self.notices.show_notice(text, "error")

    def _write_error(self, ex):
        QMessageBox.warning(self, APP_NAME, f"Could not write: {ex}\n(Read-only or offline drive? Check the folder "
                            "and try again.)")

    def _after_change(self, entity_key=None):
        """After a write: show it now (the store updated itself in memory), then read the files again in the
        background (a job may have added work files)."""
        self._apply_ui()
        if self.project:
            self.scanner.scan(self.project)
        if entity_key:
            for b in (self.assets, self.envs):
                b.select_key(entity_key)

    def refresh(self):
        """Read the project again (in the background)."""
        if self.project:
            self.statusBar().showMessage("Reading project…")
            self.scanner.scan(self.project)

    def _fresh(self, e):
        return (self.project.entity(e.key) if self.project else None) or e

    # ------------------------------------------------------------------ tracker
    def set_status(self, ents, task, status):
        try:
            for e in ents:
                for t in ([task] if task else [k for k, _t in e.tasks()]):
                    if e.task(t) is not None:
                        self.project.set_task_status(e.key, t, status)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(ents[0].key if len(ents) == 1 else None)

    def set_assignee(self, ents, task, uid):
        try:
            for e in ents:
                for t in ([task] if task else [k for k, _t in e.tasks()]):
                    self.project.set_task_assignee(e.key, t, uid)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(ents[0].key if len(ents) == 1 else None)

    def set_fields(self, e, **fields):
        try:
            self.project.set_fields(e.key, **fields)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(e.key)

    def _started(self, e, task, what):
        """After something was opened for a task: activity, and Not Started / Ready -> In Progress."""
        if not e:
            return
        self.project.log("open", e.key, task=task or "", text=os.path.basename(what))
        if task and self.settings["auto_wip_on_open"]:
            t = e.task(task) or {}
            if t.get("status", "not_started") in ("not_started", "ready"):
                self.project.set_task_status(e.key, task, "wip")
        self._after_change(e.key)

    # ------------------------------------------------------------------ opening
    def open_requested(self, what):
        """Double-click in a browser: the first unfinished task. ("folder", e) from the context menu."""
        if isinstance(what, tuple):
            open_path(what[1].dir)
            return
        e = what
        first = next((k for k, t in e.tasks() if t.get("status") not in ("approved", "omitted")), None) \
            or (e.tasks()[0][0] if e.tasks() else None)
        if first:
            self.open_task(e, first)
        else:
            open_path(e.dir)

    def open_blend(self, path, e=None, task=None):
        """A .blend goes to the Blender that is already running (it asks to save the open file first); a new
        Blender starts only when none is running."""
        if not self.need_app("blender_exe"):
            return False
        try:
            how = apps.blender_do({"op": "open_file", "path": path}, path)
        except RuntimeError as ex:
            self.warn(f"Could not open {os.path.basename(path)}: {ex}")
            return False
        self.statusBar().showMessage(f"{os.path.basename(path)}: " + (
            "opened in your running Blender" if how == "sent to Blender" else "starting Blender…"), 8000)
        self._started(e, task, path)
        return True

    def open_task(self, e, task, app=None):
        """Open a task's work file in its app. A missing file is made first (after asking)."""
        if e.type == "environment":
            if e.task_app(task) == "unreal":
                self.open_env_level(e, task)
            else:
                self._open_env_blend(e, task)
            return
        if task == "TEX":
            self._open_tex(e, app)
            return
        f = e.work_file(task)
        if f:
            self.open_blend(f, e, task)
            return
        if not self.need_app("blender_exe"):
            return
        out = pc.work_file(e.dir, task)
        if task == "MDL":
            if QMessageBox.question(self, "No Blender file yet",
                                    f"Create {os.path.basename(out)} (Blockout, High, Low and Collision collections, "
                                    "the Unreal exporter, a scale reference and your reference images) and open it "
                                    "in Blender?") == QMessageBox.Yes:
                self.build_scene(e)
            return
        if task == "RIG":
            src = e.work_file("MDL")
            if not src:
                self.warn(f"{e.name} has no Blender file yet. Create {os.path.basename(pc.asset_file(e.dir))} first: "
                          "the rig file starts from its Low mesh.")
                return
            ask = (f"Create {os.path.basename(out)} with a copy of the Low mesh from {os.path.basename(src)} (the "
                   "model file stays rig-free), and open it in Blender?")
        else:
            src = e.work_file("RIG")
            if not src:
                self.warn(f"{e.name} has no rig yet. Create {os.path.basename(pc.rig_file(e.dir))} first (Rigging): "
                          "the animation file links the rig from it.")
                return
            ask = f"Create {os.path.basename(out)} with the rig linked from {os.path.basename(src)}, and open it in Blender?"
        if QMessageBox.question(self, f"No {e.task_label(task)} file yet", ask) != QMessageBox.Yes:
            return
        try:
            how = apps.blender_do({"op": "open_asset", "root": self.project.root, "asset_dir": e.dir, "task": task,
                                   "create": True}, src)
        except RuntimeError as ex:
            self.warn(f"Could not create the {e.task_label(task)} file: {ex}")
            return
        self.statusBar().showMessage(f"{os.path.basename(out)}: " + (
            "being made in your running Blender" if how == "sent to Blender" else "starting Blender…"), 8000)
        self._started(e, task, out)

    def _open_tex(self, e, app):
        if app == "designer" or (app is None and e.category == "Material"):
            if not self.need_app("designer_exe"):
                return
            sbs = e.designer_graph()
            try:
                apps.designer_open(sbs or "")
            except RuntimeError as ex:
                self.warn(str(ex))
                return
            self._started(e, "TEX", sbs or "Designer")
            return
        if not self.need_app("painter_exe"):
            return
        spp = pc.painter_project(e.dir)
        if os.path.isfile(spp):
            try:
                apps.painter_run_job(apps.write_painter_job(self.project.root, e.dir, "open"))
            except (OSError, RuntimeError) as ex:
                self.warn(f"Could not open Painter: {ex}")
                return
            self._started(e, "TEX", spp)
            return
        mdl = e.work_file("MDL")
        if not (e.has_model() and mdl):
            try:
                apps.launch_painter()
            except RuntimeError as ex:
                self.warn(str(ex))
                return
            self._started(e, "TEX", "Painter")
            return
        if not self.need_app("blender_exe"):
            return
        if QMessageBox.question(
                self, "No Painter project yet",
                f"{e.name} has no Painter project yet.\n\nGM's Screen exports the low and high meshes from "
                f"{os.path.basename(mdl)}, makes {os.path.basename(spp)}, bakes it and opens it in Painter. This "
                "runs in the background and takes a minute or two.\n\nGo ahead?") != QMessageBox.Yes:
            return
        root = self.project.root

        def work(log, cancelled):
            res, tail = apps.run_blender_job({"op": "send_to_painter", "root": root, "asset_dir": e.dir}, mdl,
                                             log=log, cancelled=cancelled)
            if not res or not res.get("ok"):
                return {"ok": False, "error": (res or {}).get("error") or "\n".join(tail[-5:]) or "no answer"}
            return res

        def done(res):
            if isinstance(res, dict) and res.get("ok"):
                self._started(self._fresh(e), "TEX", spp)
        self.jobs.run(f"Preparing {e.name} for Painter (export + bake)", work, on_done=done,
                      success_text=f"{e.name}: Painter is opening with the new project")

    def _open_env_blend(self, e, task):
        f = e.work_file(task)
        if f:
            self.open_blend(f, e, task)
            return
        if not self.need_app("blender_exe"):
            return
        out = pc.env_file(e.dir)
        if QMessageBox.question(self, "No Blender file yet",
                                f"Create {os.path.basename(out)} (Blockout and Layout both happen in it) and open "
                                "it in Blender?") == QMessageBox.Yes:
            self.build_scene(e, task)

    def build_scene(self, e, task=None, approx_height=1.0, open_after=True):
        """First Blender file in background Blender (<Asset>.blend or <Env>.blend), then open it."""
        if not self.need_app("blender_exe"):
            return
        if e.type == "environment":
            task = task or "BLOCKOUT"
            out = pc.env_file(e.dir)

            def work(log, cancelled):
                return jobs.build_env_scene(e.dir, log, cancelled)
        else:
            task = "MDL"
            out = pc.asset_file(e.dir)

            def work(log, cancelled):
                return jobs.build_asset_scene(e.dir, approx_height, log, cancelled)

        def done(res):
            self._after_change(e.key)
            if open_after and isinstance(res, dict) and res.get("ok") and os.path.isfile(out):
                self.open_blend(out, self._fresh(e), task)
        self.jobs.run(f"Creating {os.path.basename(out)}", work, on_done=done,
                      success_text=f"{os.path.basename(out)} created" + ("; opening it in Blender" if open_after else ""))

    # ------------------------------------------------------------------ Unreal levels
    def open_env_level(self, e, task=None, template=None, allow_second=False):
        """The environment's level in Unreal: in the editor that has the project open, else a new editor. A level
        that does not exist yet is made first from a template the user picks."""
        if not self.need_app("ue_editor_exe") or not self.need_uproject():
            return
        up = ue_paths.uproject_for_root(self.project.root)
        level = ue_paths.env_level(self.project.root, e.dir)
        if template is None and not unreal.level_exists(up, level):
            labels = [f"{t[1]}: {t[4]}" for t in unreal.LEVEL_TEMPLATES]
            pick, ok = QInputDialog.getItem(self, "New level", f"{level} does not exist yet.\n\n"
                                            "Create it from Unreal's level template:", labels, 0, False)
            if not ok:
                return
            template = unreal.LEVEL_TEMPLATES[labels.index(pick)][0]
        root = self.project.root

        def work(log, cancelled):
            return unreal.open_level(root, e.dir, template, log, cancelled, allow_second=allow_second)

        def done(res):
            if not isinstance(res, dict):
                return
            if res.get("running") and not allow_second:
                if QMessageBox.question(self, "Unreal Editor is open", res.get("error", "") +
                                        "\n\nStart another Unreal Editor anyway?") == QMessageBox.Yes:
                    self.open_env_level(e, task, template, allow_second=True)
                return
            if not res.get("ok"):
                self.warn(f"Could not open {e.name} in Unreal: {res.get('error', 'no answer')}")
                return
            lvl = res.get("level", "")
            self._started(self._fresh(e), task, f"Unreal: {lvl}" + (" (created)" if res.get("created") else ""))
        self.jobs.run(f"Opening {e.name} in Unreal", work, on_done=done, quiet=True)

    def choose_env_level(self, e):
        """Make an existing level this environment's level: Unreal moves it into the environment's folder (actors
        and references kept)."""
        if not self.need_uproject():
            return
        root = self.project.root
        up = ue_paths.uproject_for_root(root)
        content = os.path.join(os.path.dirname(up), "Content")
        path, _ = QFileDialog.getOpenFileName(self, f"Level for {e.name}", content, "Unreal level (*.umap)")
        if not path:
            return
        level = ue_paths.level_from_file(up, path)
        if not level:
            QMessageBox.warning(self, "Unreal", "Pick a level inside the project's Content folder.")
            return
        want = ue_paths.env_level(root, e.dir)
        if level == want:
            return
        if QMessageBox.question(self, "Use this level", f"Move {level}\nto {want}?\n\nUnreal moves it (everything "
                                "that uses it keeps working) and cleans up the redirector. Unreal must be open.") \
                != QMessageBox.Yes:
            return
        payload = {"moves": [[level, want.rsplit("/", 1)[0], want.rsplit("/", 1)[1]]]}

        def work(log, cancelled):
            return unreal.bridge_call("content_move", payload, root, wait=3.0, log=log, unattended=False)

        def done(res):
            if isinstance(res, dict) and res.get("ok") and not res.get("errors"):
                self.notices.show_notice(f"{e.name} now uses {want}", "info")
            elif isinstance(res, dict):
                self.warn("Could not move the level: " + "; ".join(res.get("errors") or [res.get("error", "")]))
        self.jobs.run(f"Moving {level} in Unreal", work, on_done=done)

    def open_ue(self):
        if not self.project or not self.need_app("ue_editor_exe"):
            return
        up = self.need_uproject()
        if up:
            try:
                unreal.launch_editor(up)
            except (OSError, RuntimeError) as ex:
                self.warn(str(ex))

    # ------------------------------------------------------------------ publish
    def publish_task(self, e, task):
        """Publish button: check and export into the asset's Export folder, then import into Unreal."""
        if task != "TEX" and not self.need_app("blender_exe"):
            return
        if task != "TEX" and not e.work_file(task):
            self.warn(f"{e.name} {e.task_label(task)} has no work file to publish yet.")
            return
        src = "your exported textures (.local/Textures)" if task == "TEX" else \
            f"the saved {os.path.basename(e.work_file(task))}"
        comment, ok = QInputDialog.getText(
            self, f"Publish {e.name} {e.task_label(task)}",
            f"Publishes {src}: it is checked, exported into the asset's Export folder and imported into your "
            "Unreal. Check the Export folder in to share it.\nSave your file first: unsaved changes are not "
            "included.\n\nWhat changed? (optional, shown in Activity)")
        if not ok:
            return
        root, user = self.project.root, self.project.user_name(self.project.user_id)

        def work(log, _cancelled):
            return publish.publish_task(root, e.dir, task, comment=comment.strip(), user=user, log=log)

        def done(res):
            self._after_change(e.key)
            if not isinstance(res, dict):
                return
            if res.get("ok"):
                text = f"{e.name} {e.task_label(task)}: {res.get('message')}."
                if res.get("unreal"):
                    text += " " + res["unreal"]
                self.notices.show_notice(text, "warn" if res.get("warnings") else "ok", key=f"pub:{e.key}:{task}")
            else:
                self.notices.show_notice(
                    f"{e.name} {e.task_label(task)} was not published: {res.get('message')}. The Export folder "
                    "and Unreal are unchanged.", "error",
                    [("Try again", lambda: self.publish_task(self._fresh(e), task), "Publish again after fixing it")],
                    key=f"pub:{e.key}:{task}")
        self.jobs.run(f"Publishing {e.name} {e.task_label(task)}", work, on_done=done, quiet=True)

    def update_unreal_from_publish(self, e, task):
        root = self.project.root

        def work(log, _cancelled):
            res = publish.update_unreal(root, e.dir, publish.part_of(task), log=log)
            if not res.get("ok"):
                return {"ok": False, "error": res.get("message")}
            return res
        self.jobs.run(f"Importing into Unreal: {e.name}", work, on_done=lambda _r: self._after_change(e.key),
                      success_text=f"{e.name}: imported into Unreal from its Export folder")

    # ------------------------------------------------------------------ create / delete
    def new_asset(self, env=""):
        if not self.project:
            return
        cur = self.envs.current() if self._page_key() == "envs" else None
        dlg = NewAssetDialog(self.project, self, env or (cur.name if cur else ""))
        if not dlg.exec():
            return
        v = dlg.values()
        p = self.project
        try:
            e = p.create_asset(v["name"], v["cat"], v["mesh_type"], v["env"], v["tex_size"], v["description"],
                               assignee=p.user_id if v["assign_me"] else "")
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, "New Asset", str(ex))
            return
        self._after_change(e.key)
        self.goto_entity(e.key)
        build = v["build"] and self.need_app("blender_exe")
        if v["refs"]:
            def work(log, cancelled):
                n = jobs.copy_refs(v["refs"], pc.ref_dir(e.dir), log, cancelled)
                return {"ok": True, "refs": n}
            self.jobs.run(f"Copying references for {e.name}", work, quiet=build,
                          on_done=lambda _r: build and self.build_scene(self._fresh(e), approx_height=v["height"]))
        elif build:
            self.build_scene(e, approx_height=v["height"])

    def new_env(self):
        if not self.project:
            return
        dlg = NewEnvDialog(self.project, self)
        if not dlg.exec():
            return
        v = dlg.values()
        p = self.project
        try:
            e = p.create_env(v["name"], v["description"], assignee=p.user_id if v["assign_me"] else "")
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, "New Environment", str(ex))
            return
        self._after_change(e.key)
        self.goto_entity(e.key)
        if v["build"]:
            self.build_scene(e, "BLOCKOUT")

    def delete_entities(self, ents):
        ents = [e for e in ents if e.type in ("asset", "environment")]
        if not ents or not self.project:
            return
        names = "\n".join(f"  • {e.name} ({e.key})" for e in ents[:12]) + ("\n  …" if len(ents) > 12 else "")
        lines = [f"Delete {'these' if len(ents) > 1 else 'this'} from the project?\n\n{names}\n",
                 "• The folder moves to .local/Deleted in the project folder. Nothing is erased: move it back to "
                 "restore it.",
                 "• Remove it in your version control too, so the team stops getting it."]
        if any(e.type == "environment" for e in ents):
            lines.append("• An environment's own assets (its Assets folder) go with it.")
        lines.append("• Layouts that link it show it as missing in Blender. In Unreal its assets stay: delete them "
                     "there if no level uses them.")
        box = QMessageBox(QMessageBox.Warning, "Delete from project", "\n".join(lines), QMessageBox.Cancel, self)
        go = box.addButton(f"Delete {len(ents)}" if len(ents) > 1 else "Delete", QMessageBox.DestructiveRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        store, keys = self.project, [e.key for e in ents]
        for d in (self.asset_detail, self.env_detail):
            if d.entity is not None and d.entity.key in keys:
                d.show_entity(store, None)
        self.jobs.run(f"Deleting {len(keys)} item{'s' if len(keys) != 1 else ''}",
                      lambda log, _c: store.delete_entities(keys, log),
                      success_text="Deleted (moved to .local/Deleted).", on_done=lambda _r: self.refresh())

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
            need_name = any(r["id"] == "name" and not r["ok"] for r in rows)
            unattended = os.environ.get("GMS_SELFTEST") or os.environ.get("GMS_NO_SETUP_CHECK")
            if dialog is not None:                # an open setup check window: update it in place
                try:
                    dialog.set_rows(rows)
                except RuntimeError:              # closed meanwhile
                    pass
            elif show or (need_name and not unattended and auto_open):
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
        p = self.project
        par = parent or self
        if fix == "name" and p:
            u = p.users.get(p.user_id) or {}
            name, ok = QInputDialog.getText(
                par, "Your name", "Your name as the team should see it (on statuses, notes, assignments):",
                text=u.get("name", ""))
            if ok and name.strip():
                u["name"] = name.strip()
                u["name_confirmed"] = True
                u["initials"] = "".join(x[0] for x in name.split()[:2]).upper() or u.get("initials", "")
                p.save_users()
                self.refresh()
        elif fix.startswith("settings:"):
            self.open_settings(focus=fix.split(":", 1)[1], parent=par)
        elif fix == "install":
            from .first_run import install_all
            install_all(self.settings, par)
        elif fix == "ue_setup":
            self.open_settings(focus="uproject", parent=par)
        if parent is None:
            self.setup_check()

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
