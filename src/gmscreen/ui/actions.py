"""Everything the pages ask the main window to do. This module: the tracker, publish, create and delete;
open_actions.py: opening tasks and levels, Previous / Next step; project_actions.py: setup check, settings, folder
layout, adopting an existing project; drive_actions.py: the Google Drive link.

MainWindow inherits Actions; the panels call these methods on the window (detail.DetailPanel(actions=window)).
Slow work runs in self.jobs (notices.JobTray): fn(log, cancelled) on a worker thread, on_done on the UI thread.
"""
import os

from PySide6.QtWidgets import QInputDialog, QMessageBox

from gms_core import concept, publish, skeletal, ue_paths
from gms_core import model as pc
from .. import APP_NAME
from ..core import jobs
from .dialogs import NewAssetDialog, NewEnvDialog
from .drive_actions import DriveActions
from .open_actions import OpenActions
from .project_actions import ProjectActions

APP_NAMES = {"blender_exe": "Blender", "painter_exe": "Substance 3D Painter",
             "designer_exe": "Substance 3D Designer", "ue_editor_exe": "Unreal Editor", "photoshop_exe": "Photoshop",
             "moko_exe": "Moko"}


class Actions(OpenActions, ProjectActions, DriveActions):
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

    # ------------------------------------------------------------------ publish
    def publish_task(self, e, task):
        """Publish button: check and export into the asset's Export folder, then import into Unreal. Concept: the
        chosen paintings' flattened images into the Ref folder."""
        if task == "CONCEPT":
            self.publish_concept(e)
            return
        if publish.needs_blender(e.dir, task):
            if not self.need_app("blender_exe"):
                return
            if not e.work_file(task):
                self.warn(f"{e.name} {e.task_label(task)} has no work file to publish yet.")
                return
            src = f"the saved {os.path.basename(e.work_file(task))}"
        elif task == "IMAGES":
            n = len(e.images())
            if not n:
                self.warn(f"{e.name} has no images yet: put them in its Images folder (Open folder on the task).")
                return
            src = f"the {n} image{'s' if n != 1 else ''} in the Images folder"
        else:                                    # no Texturing file yet: Painter's exports
            src = "your exported textures (.local/Textures)"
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

    def publish_concept(self, e):
        from .publish_dialog import ConceptPublishDialog
        if not concept.paintings(e.dir):
            self.warn(f"{e.name} has no concept paintings yet. Open the Concept task to make one.")
            return
        dlg = ConceptPublishDialog(e, self)
        if not dlg.exec():
            return
        files, comment = dlg.chosen(), dlg.comment()
        root, user = self.project.root, self.project.user_name(self.project.user_id)

        def work(log, _cancelled):
            return publish.publish_task(root, e.dir, "CONCEPT", comment=comment, user=user, log=log, files=files)

        def done(res):
            self._after_change(e.key)
            if not isinstance(res, dict):
                return
            self.notices.show_notice(f"{e.name} Concept: {res.get('message')}.", "ok" if res.get("ok") else "error",
                                     key=f"pub:{e.key}:CONCEPT")
        self.jobs.run(f"Publishing {e.name} Concept", work, on_done=done, quiet=True)

    def choose_publish(self):
        """Choose files to publish: a list of every task with saved, unpublished changes to tick, or Publish all."""
        if not self.project:
            return
        from .publish_dialog import PublishChoiceDialog
        dlg = PublishChoiceDialog(self.project, self)
        if not dlg.exec():
            return
        items = dlg.chosen()
        if items:
            self.publish_many(items, dlg.comment())

    def publish_many(self, items, comment=""):
        """Publish [(entity, task)] one after the other in one background job (exports and Unreal imports don't
        run side by side), then one notice with what worked and what didn't."""
        need_blender = any(publish.needs_blender(e.dir, k) for e, k in items)
        if need_blender and not self.need_app("blender_exe"):
            return
        root, user = self.project.root, self.project.user_name(self.project.user_id)
        todo = [(e.key, e.name, e.dir, k, e.task_label(k)) for e, k in items]

        def work(log, cancelled):
            results = []
            for i, (key, name, edir, task, tl) in enumerate(todo, 1):
                if cancelled():
                    break
                log(f"--- {i}/{len(todo)}: {name} {tl}")
                try:
                    res = publish.publish_task(root, edir, task, comment=comment, user=user, log=log)
                except Exception as ex:  # noqa: BLE001  (one failure must not stop the others)
                    res = {"ok": False, "message": str(ex)}
                results.append((key, name, task, tl, res))
            return {"results": results}

        def done(res):
            self._after_change()
            results = (res or {}).get("results") if isinstance(res, dict) else None
            if not results:
                return
            ok = [r for r in results if r[4].get("ok")]
            bad = [r for r in results if not r[4].get("ok")]
            warn = [r for r in ok if r[4].get("warnings")]
            text = f"Published {len(ok)} of {len(results)}"
            if ok:
                text += ": " + ", ".join(f"{r[1]} {r[3]}" for r in ok)
            if warn:
                text += ". With warnings: " + ", ".join(f"{r[1]} {r[3]}" for r in warn)
            if bad:
                text += ". Not published: " + "; ".join(f"{r[1]} {r[3]} ({r[4].get('message')})" for r in bad)
                text += ". Their Export folders and Unreal are unchanged"
            level = "error" if bad else ("warn" if warn else "ok")
            actions = [("Choose again", self.choose_publish, "Open Choose files to publish again")] if bad else []
            self.notices.show_notice(text + ".", level, actions, key="pub:many")
        self.jobs.run(f"Publishing {len(todo)} file{'s' if len(todo) != 1 else ''}", work, on_done=done, quiet=True)

    def update_unreal_from_publish(self, e, task):
        root = self.project.root

        def work(log, _cancelled):
            res = publish.update_unreal(root, e.dir, publish.part_of(task), log=log)
            if not res.get("ok"):
                return {"ok": False, "error": res.get("message")}
            return res
        self.jobs.run(f"Importing into Unreal: {e.name}", work, on_done=lambda _r: self._after_change(e.key),
                      success_text=f"{e.name}: imported into Unreal from its Export folder")

    # ------------------------------------------------------------------ mesh type
    def change_to_skeletal(self, e):
        """Change a static mesh asset to skeletal (Rigging and Animation added), after a confirmation that says
        what changes."""
        if not self.project:
            return False
        e = self._fresh(e)
        why = skeletal.problem(e.dir, e.data)
        if why:
            self.warn(why)
            return False
        new = skeletal.skeletal_engine_name(e.data.get("engine_name", ""), e.name)
        old = e.data.get("engine_name") or pc.engine_asset_name(e.name, "STATIC")
        files = skeletal.blender_files(e.dir)
        text = (f"Change {e.name} to a skeletal mesh?\n\n"
                f"• Its Unreal name becomes {new}, and it gets the Rigging and Animation tasks.\n"
                + (f"• {', '.join(os.path.basename(f) for f in files)}: the mesh is renamed to {new} (in "
                   "background Blender; the Texturing file keeps its materials). Save and close these files in "
                   "Blender first.\n" if files else "")
                + f"• Unreal is not changed: {old} stays, so everything that uses it keeps working. Publishing the "
                  f"Rigging file imports {new} next to it as a separate asset.")
        if QMessageBox.question(self, "Change to Skeletal Mesh", text) != QMessageBox.Yes:
            return False
        try:
            info = self.project.change_to_skeletal(e.key)
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, "Change to Skeletal Mesh", str(ex))
            return False
        self._after_change(e.key)
        note = skeletal.unreal_note(info)
        if not files:
            self.notices.show_notice(f"{e.name} is a skeletal mesh now. {note}", "ok")
            return True
        if not self.settings["blender_exe"]:
            self.notices.show_notice(
                f"{e.name} is a skeletal mesh now. Blender isn't set in Settings, so its files weren't renamed: open "
                f"{os.path.basename(files[0])} and save it, then open the Texturing file and save it. {note}", "warn")
            return True
        root, edir = self.project.root, e.dir

        def work(log, _cancelled):
            res = skeletal.update_blender_files(root, edir, log)
            return res if res.get("ok") else {"ok": False, "error": res.get("message")}
        self.jobs.run(f"Renaming {e.name}'s mesh to {new} in Blender", work,
                      on_done=lambda _r: self._after_change(e.key),
                      success_text=f"{e.name} is a skeletal mesh now. {note}")
        return True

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
