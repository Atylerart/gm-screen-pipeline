"""Opening work: a task in its app (Blender, Painter / Designer, Unreal, the Ref folder), Previous / Next step,
first Blender files, and an environment's level with its step sublevels in Unreal. Mixed into the main window."""
import os

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from gms_core import apps, concept, ue_paths, unreal
from gms_core import model as pc
from gms_core.util import cache_dir, open_path, read_json, write_json
from ..core import jobs

THUMBS_TRIED = "task_thumbs_tried_2.json"   # files a background picture was tried for (per PC): not tried again
# (_2: pictures made before blank ones were caught are checked once more)


class OpenActions:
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

    def _which_blender(self, name):
        """Asked when a Blender is already running: "this", "new" or None (cancel)."""
        box = QMessageBox(self)
        box.setWindowTitle("Blender is already open")
        box.setText(f"Open {name} in the Blender that is already open, or in a new Blender?")
        box.setInformativeText("The open Blender asks to save its current file first.")
        this = box.addButton("This Blender", QMessageBox.AcceptRole)
        new = box.addButton("New Blender", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(this)
        box.exec()
        return {id(this): "this", id(new): "new"}.get(id(box.clickedButton()))

    @staticmethod
    def _blender_how(how):
        return {"sent to Blender": "opened in your running Blender",
                "starting a new Blender": "starting a new Blender…"}.get(how, "starting Blender…")

    def open_blend(self, path, e=None, task=None):
        """A .blend opens in Blender. When one is already running, asks whether to open it there (it asks to save
        its open file first) or in a new Blender."""
        if not self.need_app("blender_exe"):
            return False
        try:
            how = apps.blender_do({"op": "open_file", "path": path}, path,
                                  choose=lambda: self._which_blender(os.path.basename(path)))
        except RuntimeError as ex:
            self.warn(f"Could not open {os.path.basename(path)}: {ex}")
            return False
        if how == "cancelled":
            return False
        self.statusBar().showMessage(f"{os.path.basename(path)}: " + self._blender_how(how), 8000)
        self._started(e, task, path)
        return True

    def open_task(self, e, task, app=None):
        """Open a task in its app: a Blender file (made first, after asking, when missing), Painter / Designer,
        Unreal (Implementation; an environment step's sublevel with app="unreal"), or Concept: a painting in
        Photoshop / Moko, the <Name>_Concept.blend in Blender, or the Ref folder (app="folder"); app None opens it
        in the user's own Concept app (Settings > Applications > Concept opens in)."""
        kind = e.task_app(task)
        if task == "CONCEPT":
            app = app or apps.concept_app(self.settings.data)
            if app in apps.PAINT_APPS:
                self.open_painting(e, app)
                return
            kind = "files" if app == "folder" else "blender"
        if app == "unreal" and e.type == "environment" and task in pc.ENV_TASK_IDS:
            self.open_env_level(e, task)
            return
        if task == "TEX" and app in ("painter", "designer"):
            self._open_tex(e, app)
            return
        if kind == "files":
            d = pc.ref_dir(e.dir)
            os.makedirs(d, exist_ok=True)
            open_path(d)
            self._started(e, task, d)
            return
        if kind == "unreal":
            self.open_in_unreal(e, task)
            return
        f = e.work_file(task)
        if f:
            self.open_blend(f, e, task)
            return
        if not self.need_app("blender_exe"):
            return
        out = pc.work_file(e.dir, task)
        if task == "CONCEPT":
            ask = (f"Create {os.path.basename(out)} and open it in Blender?\n\nIt is a 3D base to paint your concept "
                   "art over (with your reference images). It is never published; your finished images go in the "
                   "Ref folder.")
        if task == "MDL":
            if QMessageBox.question(self, "No Blender file yet",
                                    f"Create {os.path.basename(out)} (Blockout, High, Low and Collision collections, "
                                    "the Unreal exporter, a scale reference and your reference images) and open it "
                                    "in Blender?") == QMessageBox.Yes:
                self.build_scene(e)
            return
        src = ""
        if task == "CONCEPT":
            pass
        elif task == "RIG":
            src = e.work_file("MDL")
            if not src:
                self.warn(f"{e.name} has no Blender file yet. Create {os.path.basename(pc.asset_file(e.dir))} first: "
                          "the rig file starts from its Low mesh.")
                return
            ask = (f"Create {os.path.basename(out)} with a copy of the Low mesh from {os.path.basename(src)} (the "
                   "model file stays rig-free), and open it in Blender?")
        elif task == "ANIM":
            src = e.work_file("RIG")
            if not src:
                self.warn(f"{e.name} has no rig yet. Create {os.path.basename(pc.rig_file(e.dir))} first (Rigging): "
                          "the animation file links the rig from it.")
                return
            ask = f"Create {os.path.basename(out)} with the rig linked from {os.path.basename(src)}, and open it in Blender?"
        elif task == "TEX":
            src = e.work_file("MDL")
            if not src and pc.category(e.data.get("category", ""))[4]:
                self.warn(f"{e.name} has no Blender file yet. Create {os.path.basename(pc.asset_file(e.dir))} first: "
                          "the Texturing file links the model.")
                return
            ask = (f"Create {os.path.basename(out)} and open it in Blender?\n\n"
                   + (f"It links {os.path.basename(src)} read-only and holds the materials: trim sheets stay linked, "
                      "Painter's maps are wired in automatically." if src else
                      f"It holds the material {e.name} (other assets link it with Load Trim Sheet)."))
        elif e.type == "environment":
            before = [pc.ENV_STEP[t] for t in pc.ENV_TASK_IDS[:pc.ENV_TASK_IDS.index(task)]
                      if os.path.isfile(pc.env_file(e.dir, t))] if task in pc.ENV_TASK_IDS else []
            ask = (f"Create {os.path.basename(out)} for {e.task_label(task)} and open it in Blender?\n\nIt syncs "
                   f"with its own Unreal sublevel ({ue_paths.env_sublevel(self.project.root, e.dir, task)})."
                   + (f"\n\nThe earlier steps ({', '.join(before)}) show in it as read-only guides." if before else ""))
        else:
            ask = f"Create {os.path.basename(out)} and open it in Blender?"
        if QMessageBox.question(self, f"No {e.task_label(task)} file yet", ask) != QMessageBox.Yes:
            return
        key = "env_dir" if e.type == "environment" else "asset_dir"
        try:
            how = apps.blender_do({"op": "open_asset", "root": self.project.root, key: e.dir, "task": task,
                                   "create": True}, src, choose=lambda: self._which_blender(os.path.basename(out)))
        except RuntimeError as ex:
            self.warn(f"Could not create the {e.task_label(task)} file: {ex}")
            return
        if how == "cancelled":
            return
        self.statusBar().showMessage(f"{os.path.basename(out)}: " + (
            "being made in your running Blender" if how == "sent to Blender" else self._blender_how(how)), 8000)
        self._started(e, task, out)

    def open_painting(self, e, app, painting=None, new=False):
        """Concept: open a painting (.psd beside the item's Blender files) in Photoshop / Moko. Several paintings:
        asks which (or a new one). None yet, or new=True: a blank one is made first (asked when not new=True)."""
        label = apps.app_label(app)
        if not self.need_app(apps.PAINT_APPS[app]["setting"]):
            return
        have = concept.paintings(e.dir)
        if painting is None and not new:
            if len(have) == 1:
                painting = have[0]
            elif have:
                names = [os.path.basename(p) for p in have] + ["New painting"]
                pick, ok = QInputDialog.getItem(self, f"Open {e.name} Concept in {label}",
                                                "Which painting? (New painting makes a blank one.)", names, 0, False)
                if not ok:
                    return
                painting = have[names.index(pick)] if pick in names[:-1] else None
                new = painting is None
        if painting is None:
            painting = concept.next_painting(e.dir)
            w, h = concept.NEW_SIZE
            if not new and QMessageBox.question(
                    self, "No concept painting yet",
                    f"Create {os.path.basename(painting)} (blank, white, {w} x {h}) beside {e.name}'s Blender files "
                    f"and open it in {label}?\n\nPublish on the Concept task writes its flattened image into the Ref "
                    "folder.") != QMessageBox.Yes:
                return
            try:
                concept.write_blank_psd(painting)
            except OSError as ex:
                self.warn(f"Could not create {os.path.basename(painting)}: {ex}")
                return
        try:
            apps.open_painting(app, painting)
        except (OSError, RuntimeError) as ex:
            self.warn(f"Could not open {os.path.basename(painting)} in {label}: {ex}")
            return
        self.statusBar().showMessage(f"{os.path.basename(painting)}: opening in {label}", 8000)
        self._started(e, "CONCEPT", painting)
        self._after_change(e.key)

    def open_step(self, e, task, direction):
        """Previous / Next step: the task before or after this one (omitted tasks skipped), opened in its app."""
        nxt = pc.next_step(e.dir, task, direction, e.data)
        if nxt:
            self.open_task(e, nxt)

    def open_in_unreal(self, e, task="IMPLEMENT"):
        """Implementation: the asset's folder in the Content Browser of the open editor, else start the editor."""
        if not self.need_uproject():
            return
        root = self.project.root
        folder = ue_paths.ue_dir_for(root, e.dir)
        if unreal.editor_running():
            def work(log, cancelled):
                return unreal.bridge_call("browse_to", {"path": folder}, root, log=log)

            def done(res):
                if isinstance(res, dict) and res.get("ok"):
                    self._started(self._fresh(e), task, f"Unreal: {folder}")
                elif isinstance(res, dict):
                    self.warn(f"Unreal could not show {folder}: {res.get('error', 'no answer')}")
            self.jobs.run(f"Showing {e.name} in Unreal", work, on_done=done, quiet=True)
            return
        if not self.need_app("ue_editor_exe"):
            return
        try:
            unreal.launch_editor(ue_paths.uproject_for_root(root))
        except (OSError, RuntimeError) as ex:
            self.warn(str(ex))
            return
        self.notices.show_notice(f"Unreal is starting. {e.name} is in {folder}.", "info")
        self._started(e, task, f"Unreal: {folder}")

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
            res, tail = apps.run_blender_job({"op": "open_in_painter", "root": root, "asset_dir": e.dir}, mdl,
                                             log=log, cancelled=cancelled)
            if not res or not res.get("ok"):
                return {"ok": False, "error": (res or {}).get("error") or "\n".join(tail[-5:]) or "no answer"}
            return res

        def done(res):
            if isinstance(res, dict) and res.get("ok"):
                self._started(self._fresh(e), "TEX", spp)
        self.jobs.run(f"Preparing {e.name} for Painter (export + bake)", work, on_done=done,
                      success_text=f"{e.name}: Painter is opening with the new project")

    def build_scene(self, e, task=None, approx_height=1.0, open_after=True):
        """First Blender file in background Blender (<Asset>.blend, or an environment step's <Env>_<Step>.blend),
        then open it."""
        if not self.need_app("blender_exe"):
            return
        if e.type == "environment":
            task = task or "BLOCKOUT"
            out = pc.env_file(e.dir, task)

            def work(log, cancelled):
                return jobs.build_env_scene(e.dir, task, log, cancelled)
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

    # ------------------------------------------------------------------ pictures for older files
    def queue_task_thumbs(self):
        """After a read of the project: items whose latest task file has no picture yet (saved before Blender made
        one on every save) get one from a hidden background Blender, once per file version. New items without a
        model keep the category placeholder until their first save."""
        p = self.project
        if not p or not p.loaded or getattr(self, "_thumb_job", None) or getattr(self, "_thumbs_paused", False) \
                or not self.settings["blender_exe"]:
            return
        tried_path = os.path.join(cache_dir(), THUMBS_TRIED)
        if not hasattr(self, "_thumbs_tried"):
            self._thumbs_tried = set(read_json(tried_path, []) or [])
            self._thumbs_failed = set()          # failed this session: tried again next time GM's Screen starts
        todo, keys = [], {}
        for e in list(p.assets.values()) + list(p.envs.values()):
            miss = e.missing_task_thumb()
            if not miss:
                continue
            task, blend = miss
            key = f"{os.path.normcase(blend)}|{e.file_info(blend)}"
            if key in self._thumbs_tried or key in self._thumbs_failed:
                continue
            todo.append([blend, pc.task_thumb(e.dir, task), task])
            keys[blend] = key
        if not todo:
            return

        def work(log, cancelled):
            return jobs.task_thumbs(todo, log, cancelled)

        def done(res):
            self._thumb_job = None
            files = res.get("files") if isinstance(res, dict) else None
            if not files:
                # Blender didn't run the job (e.g. an older add-on installed): not remembered as tried, and not
                # asked again until GM's Screen starts again (the failure notice says what to do).
                self._thumbs_paused = True
                return
            for f in files:
                key = keys.get(f.get("file"))
                if key:      # made, or nothing to draw (no model yet): remembered; a file that failed: next start
                    (self._thumbs_failed if f.get("error") else self._thumbs_tried).add(key)
            try:
                write_json(tried_path, sorted(self._thumbs_tried))
            except OSError:
                pass
            self.refresh()
        self._thumb_job = self.jobs.run(f"Making pictures for {len(todo)} older file(s)", work, on_done=done,
                                        quiet=True)

    # ------------------------------------------------------------------ Unreal levels
    def open_env_level(self, e, task=None, template=None, allow_second=False):
        """The environment's main level in Unreal with every step sublevel; the task's sublevel is made current (new
        actors go into it). In the editor that has the project open, else a new editor. A main level that does not
        exist yet is made first, as an empty level."""
        if not self.need_app("ue_editor_exe") or not self.need_uproject():
            return
        up = ue_paths.uproject_for_root(self.project.root)
        level = ue_paths.env_level(self.project.root, e.dir)
        if template is None and not unreal.level_exists(up, level):
            template = "empty"                    # new levels start empty (no sun, sky, fog or floor)
        root = self.project.root

        def work(log, cancelled):
            return unreal.open_level(root, e.dir, template, log, cancelled, allow_second=allow_second, task=task or "")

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
            if unreal.editor_running():
                try:
                    unreal.run_in_editor("print('ok')", up, wait=1.5, strict=True)
                    self.notices.show_notice("Unreal already has this project open.", "info", timeout_s=6)
                    return
                except Exception:       # no editor with this project answered: start one
                    pass
            try:
                unreal.launch_editor(up)
            except (OSError, RuntimeError) as ex:
                self.warn(str(ex))
