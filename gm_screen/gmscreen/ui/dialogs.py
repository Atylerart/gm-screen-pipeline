"""New asset / environment / project dialogs. Each shows a review of what will be written."""
import os

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ..core import pipeline_core as pc
from ..core.jobs import ref_images
from ..core.util import list_dir
from .widgets import ChoiceCombo


class NewAssetDialog(QDialog):
    def __init__(self, project, parent=None, env=""):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle("New Asset")
        self.resize(620, 560)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(placeholderText="e.g. Crate_Wood_A")
        self.dest = ChoiceCombo([("", "Shared asset (Assets folder)")] + [(e.name, f"Only in {e.name}") for e in
                                                     sorted(project.envs.values(), key=lambda e: e.name)])
        self.dest.set_value(env)
        self.cat = ChoiceCombo([(c[0], c[1]) for c in pc.CATEGORIES])
        self.cat.set_value("Prop")
        self.mesh = ChoiceCombo([("STATIC", "Static mesh (SM_)"), ("SKELETAL", "Skeletal mesh (SK_)")])
        self.tex = QComboBox()
        for s in pc.TEXTURE_SIZES:
            self.tex.addItem(str(s), s)
        self.tex.setCurrentText("2048")
        self.height = QDoubleSpinBox(minimum=0.01, maximum=1000, value=1.0, suffix=" m", decimals=2)
        self.engine = ChoiceCombo([("UE5", "Unreal Engine 5"), ("UNITY", "Unity"), ("GODOT", "Godot / glTF")])
        self.refs = QLineEdit(placeholderText="optional folder of reference images")
        browse = QPushButton("Browse…")
        browse.setToolTip("Pick the folder in a file browser")
        browse.clicked.connect(self._browse)
        refrow = QHBoxLayout()
        refrow.addWidget(self.refs)
        refrow.addWidget(browse)
        self.desc = QPlainTextEdit()
        self.desc.setFixedHeight(60)
        self.build = QCheckBox("Build the MDL file in Blender now (background)")
        self.build.setChecked(True)
        self.assign_me = QCheckBox("Assign all tasks to me")
        self.assign_me.setChecked(True)
        form.addRow("Name", self.name)
        form.addRow("Destination", self.dest)
        form.addRow("Category", self.cat)
        form.addRow("Mesh type", self.mesh)
        form.addRow("Texture size", self.tex)
        form.addRow("Approx. height", self.height)
        form.addRow("Engine preset", self.engine)
        form.addRow("References", refrow)
        form.addRow("Description", self.desc)
        form.addRow("", self.build)
        form.addRow("", self.assign_me)
        lay.addLayout(form)
        self.review = QLabel()
        self.review.setObjectName("Muted")
        self.review.setWordWrap(True)
        lay.addWidget(self.review, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Create")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        for w in (self.name, self.refs):
            w.textChanged.connect(self._update)
        for w in (self.dest, self.cat, self.mesh, self.engine):
            w.picked.connect(self._update)
        self.cat.picked.connect(self._cat_changed)
        self._cat_changed()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Reference images folder")
        if d:
            self.refs.setText(d)

    def _cat_changed(self, *_):
        c = pc.category(self.cat.value())
        self.mesh.set_value(c[2])
        self.mesh.setEnabled(c[4])
        self.height.setEnabled(c[4])
        self.build.setEnabled(c[4])
        self._update()

    def values(self):
        return {"name": self.name.text().strip(), "env": self.dest.value(), "cat": self.cat.value(),
                "mesh_type": self.mesh.value() if pc.category(self.cat.value())[4] else "STATIC",
                "tex_size": self.tex.currentData(), "height": self.height.value(),
                "engine": self.engine.value(), "refs": self.refs.text().strip(),
                "description": self.desc.toPlainText().strip(),
                "build": self.build.isChecked() and pc.category(self.cat.value())[4],
                "assign_me": self.assign_me.isChecked()}

    def _update(self, *_):
        v = self.values()
        err = pc.validate_name(v["name"])
        d = pc.asset_dir_for(self.project.root, v["name"] or "<Name>", v["cat"], v["env"])
        if not err and os.path.exists(d):
            err = "An asset with this name already exists there"
        refs = ref_images(v["refs"])
        if v["refs"] and not os.path.isdir(v["refs"]):
            err = err or "Reference folder not found"
        tasks = pc.tasks_for(v["cat"], v["mesh_type"])
        lines = [f"<b>Will create:</b> {d}",
                 f"Folders: {', '.join(pc.asset_folders(v['cat'], v['mesh_type']))}",
                 f"asset.json with tasks: {', '.join(tasks) or 'none'}"]
        if pc.category(v["cat"])[4]:
            lines.append(f"Engine name: {pc.engine_asset_name(v['name'] or '<Name>', v['mesh_type'])}")
            if v["build"]:
                lines.append(f"Blender (background): MDL/{v['name'] or '<Name>'}_MDL.blend with "
                             f"collections, scale reference and refs")
        if refs:
            lines.append(f"Copy {len(refs)} reference image(s) to Ref")
        if err:
            lines.insert(0, f"<span style='color:#ef4444'><b>{err}</b></span>")
        self.review.setText("<br>".join(lines))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not err)


class NewEnvDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle("New Environment")
        self.resize(520, 300)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(placeholderText="PascalCase, e.g. DesertOutpost")
        self.desc = QPlainTextEdit()
        self.desc.setFixedHeight(60)
        self.build = QCheckBox("Build the Blockout file in Blender now (background)")
        self.build.setChecked(True)
        self.assign_me = QCheckBox("Assign the tasks to me")
        self.assign_me.setChecked(True)
        form.addRow("Name", self.name)
        form.addRow("Description", self.desc)
        form.addRow("", self.build)
        form.addRow("", self.assign_me)
        lay.addLayout(form)
        self.review = QLabel()
        self.review.setObjectName("Muted")
        self.review.setWordWrap(True)
        lay.addWidget(self.review, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Create")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.name.textChanged.connect(self._update)
        self.build.toggled.connect(self._update)
        self._update()

    def values(self):
        return {"name": self.name.text().strip(), "description": self.desc.toPlainText().strip(),
                "build": self.build.isChecked(), "assign_me": self.assign_me.isChecked()}

    def _update(self, *_):
        n = self.name.text().strip()
        err = pc.validate_name(n)
        d = pc.env_dir_for(self.project.root, n or "<Name>")
        if not err and os.path.exists(d):
            err = "Environment already exists"
        tasks = ", ".join(t[1] for t in pc.ENV_TASKS)
        lines = [f"<b>Will create:</b> {d}", "Folders: Blockout, Layout, Assets, Ref",
                 f"environment.json with the tasks {tasks}"]
        if self.build.isChecked():
            lines.append(f"Blender (background): Blockout/{n or '<Name>'}_Blockout.blend")
        lines.append("Set Dressing, Lighting and Polish open the environment's level in Unreal.")
        if err:
            lines.insert(0, f"<span style='color:#ef4444'><b>{err}</b></span>")
        self.review.setText("<br>".join(lines))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not err)


MODE_TEXT = {
    pc.MODE_GAME: ("Game project", "Assets, environments and a dev tracker. Creates Library, Environments, "
                   ".blender_project and .gmscreen."),
    pc.MODE_VFX: ("VFX project", "Shots, effects and tasks, plus a shared asset library. Shots are the folders named "
                  "like a shot code (ABC0010) directly in the project folder; existing shots are picked up as they "
                  "are. Creates .gmscreen (and .blender_project if the folder is not in a Blender project yet)."),
}


class ModePicker(QWidget):
    """Game / VFX radio buttons with a line of explanation each."""

    def __init__(self, mode=pc.MODE_GAME, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for m, _label in pc.MODES:
            title, text = MODE_TEXT[m]
            rb = QRadioButton(title)
            rb.setStyleSheet("font-weight:600;")
            self.group.addButton(rb)
            self.buttons[m] = rb
            lay.addWidget(rb)
            t = QLabel(text)
            t.setObjectName("Muted")
            t.setWordWrap(True)
            t.setContentsMargins(24, 0, 0, 6)
            lay.addWidget(t)
        self.set_mode(mode)

    def set_mode(self, mode):
        self.buttons.get(mode, self.buttons[pc.MODE_GAME]).setChecked(True)

    def mode(self):
        return next(m for m, b in self.buttons.items() if b.isChecked())


def looks_like_vfx(folder):
    """True if the folder holds a shot folder (ABC0010). One listing; stops at the first shot folder."""
    try:
        with os.scandir(folder) as it:
            for e in it:
                if pc.SHOT_DIR_RE.match(e.name) and e.is_dir():
                    return True
    except OSError:
        pass
    return False


class ProjectModeDialog(QDialog):
    """Asked when a folder is opened that is not a GM's Screen project yet."""

    def __init__(self, folder, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Open as GM's Screen project")
        self.resize(560, 300)
        lay = QVBoxLayout(self)
        t = QLabel(f"<b>{folder}</b><br>is not a GM's Screen project yet. What kind of project is it?")
        t.setWordWrap(True)
        lay.addWidget(t)
        vfx = looks_like_vfx(folder)
        self.picker = ModePicker(pc.MODE_VFX if vfx else pc.MODE_GAME)
        lay.addWidget(self.picker)
        if vfx:
            lay.addWidget(QLabel("Shot folders were found, so VFX is selected."))
        lay.addWidget(QLabel("GM's Screen adds a .gmscreen folder here; nothing else is changed."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Open")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def mode(self):
        return self.picker.mode()


class NewProjectDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.resize(620, 380)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.folder = QLineEdit(placeholderText="Any folder: a Plastic workspace, a shared drive…")
        b = QPushButton("Browse…")
        b.setToolTip("Pick the folder in a file browser")
        b.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(b)
        self.name = QLineEdit()
        form.addRow("Folder", row)
        form.addRow("Project name", self.name)
        lay.addLayout(form)
        self.picker = ModePicker(pc.MODE_GAME)
        lay.addWidget(self.picker)
        self.note = QLabel()
        self.note.setObjectName("Muted")
        self.note.setWordWrap(True)
        lay.addWidget(self.note, 1)
        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.timeout.connect(self._check)
        self.folder.textChanged.connect(lambda _t: self._check_timer.start(400))   # when typing stops
        self.bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.bb.button(QDialogButtonBox.Ok).setText("Create")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        self._check()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Project folder")
        if d:
            self.folder.setText(os.path.normpath(d))
            if not self.name.text():
                self.name.setText(os.path.basename(os.path.normpath(d)))

    def _check(self, *_):
        d = self.folder.text().strip()
        notes, ok = [], bool(d)
        if d and os.path.isdir(d):
            bp = pc.find_project_root(d)
            if bp and os.path.normcase(os.path.normpath(bp)) != os.path.normcase(os.path.normpath(d)):
                notes.append(f"This folder is inside the Blender project {bp}. GM's Screen will use that folder "
                             "as the project, so Blender and GM's Screen agree on the project root.")
            if os.path.isfile(os.path.join(bp or d, ".gmscreen", "project.json")):
                notes.append("This is already a GM's Screen project: it will just be opened.")
            if looks_like_vfx(bp or d):
                notes.append("Shot folders found here: choose VFX project to track them.")
        self.note.setText("\n\n".join(notes))
        self.bb.button(QDialogButtonBox.Ok).setEnabled(ok)

    def root(self):
        d = os.path.normpath(self.folder.text().strip())
        if os.path.isdir(d):
            return pc.find_project_root(d) or d
        return d

    def mode(self):
        return self.picker.mode()


# ---------------------------------------------------------------------------
# VFX
# ---------------------------------------------------------------------------
def _review(widget, lines, err):
    if err:
        lines.insert(0, f"<span style='color:#ef4444'><b>{err}</b></span>")
    widget.setText("<br>".join(lines))


class NewShotDialog(QDialog):
    """New Shot / Effect: the Shot Setup add-on's steps in one window. Nothing is written until Create."""

    def __init__(self, project, settings, parent=None, shot=None):
        super().__init__(parent)
        self.project, self.settings = project, settings
        self.fixed_shot = shot.code if shot else None
        self.setWindowTitle(f"New Effect in {shot.code}" if shot else "New Shot / Effect")
        self.resize(760, 820)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.src = QLineEdit(placeholderText="Folder with the shot's source media (the shot code is read from its path)")
        b = QPushButton("Browse…")
        b.setToolTip("Pick the folder in a file browser")
        b.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.src)
        row.addWidget(b)
        form.addRow("Source folder", row)
        self.shot_label = QLabel()
        form.addRow("Shot", self.shot_label)
        self.effect = QLineEdit(placeholderText="e.g. Underwater")
        form.addRow("Effect name", self.effect)
        self.task = ChoiceCombo([("", "None (folders only)")] +
                                [(t[0], t[1]) for t in pc.SHOT_TASKS if t[4] == "blender"])
        self.task.set_value("TRACKING")
        form.addRow("First Blender file", self.task)
        lay.addLayout(form)

        lay.addWidget(QLabel("<b>Source items to copy</b> into the shot's Source folder"))
        self.items = QListWidget()
        self.items.setMinimumHeight(150)
        lay.addWidget(self.items, 1)
        r2 = QHBoxLayout()
        r2.addWidget(QPushButton("All", clicked=lambda: self._check_all(True)))
        r2.addWidget(QPushButton("None", clicked=lambda: self._check_all(False)))
        self.overwrite = QCheckBox("Overwrite existing?")
        r2.addWidget(self.overwrite)
        r2.addStretch(1)
        lay.addLayout(r2)

        form2 = QFormLayout()
        self.track = ChoiceCombo([])
        form2.addRow("Tracking to import", self.track)
        self.desc = QPlainTextEdit()
        self.desc.setFixedHeight(54)
        form2.addRow("Effect description", self.desc)
        self.due_on = QCheckBox("Shot due date")
        self.due = QDateEdit(QDate.currentDate().addDays(14))
        self.due.setCalendarPopup(True)
        self.due.setDisplayFormat("yyyy-MM-dd")
        self.due.setEnabled(False)
        self.due_on.toggled.connect(self.due.setEnabled)
        form2.addRow(self.due_on, self.due)
        self.assign_me = QCheckBox("Assign the first task to me (In Progress)")
        self.assign_me.setChecked(True)
        form2.addRow("", self.assign_me)
        lay.addLayout(form2)

        self.review = QLabel()
        self.review.setObjectName("Muted")
        self.review.setWordWrap(True)
        self.review.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(self.review)
        sc.setMinimumHeight(150)
        lay.addWidget(sc)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Create")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self._src_timer = QTimer(self)
        self._src_timer.setSingleShot(True)
        self._src_timer.timeout.connect(self._src_changed)
        self.src.textChanged.connect(lambda _t: self._src_timer.start(300))   # list the folder when typing stops
        self.effect.textChanged.connect(self._update)
        self.task.picked.connect(self._update)
        self.track.picked.connect(self._update)
        self.overwrite.toggled.connect(self._update)
        self.items.itemChanged.connect(self._items_changed)
        if shot and shot.data.get("source") and os.path.isdir(shot.data["source"]):
            self.src.setText(shot.data["source"])
        self._src_changed()

    # ------------------------------------------------------------------
    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Source folder for this shot", self.src.text())
        if d:
            self.src.setText(os.path.normpath(d))
            self._src_changed()

    def _check_all(self, on):
        self.items.blockSignals(True)
        for i in range(self.items.count()):
            self.items.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.items.blockSignals(False)
        self._items_changed()

    def shot_code(self):
        return self.fixed_shot or pc.parse_shotcode(self.src.text().strip())

    def shot_dir(self):
        code = self.shot_code()
        return pc.shot_dir_for(self.project.root, code) if code else ""

    def _src_changed(self, *_):
        self._src_timer.stop()
        src = self.src.text().strip()
        self.items.blockSignals(True)
        self.items.clear()
        listing = list_dir(src) if src else None
        if listing is not None:
            for en in sorted(listing.values(), key=lambda x: x.name.lower()):
                n = en.name
                it = QListWidgetItem(("📁 " if en.is_dir else "    ") + n)
                it.setData(Qt.UserRole, n)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked)
                self.items.addItem(it)
        self.items.blockSignals(False)
        code = self.shot_code()
        if code:
            exists = os.path.isdir(self.shot_dir())
            self.shot_label.setText(f"<b>{code}</b>  ·  " + ("existing shot folder, reused" if exists else "new shot folder"))
        else:
            self.shot_label.setText("<span style='color:#ef4444'>No shot code (3-5 letters + 3-5 digits) in this path</span>")
        self._items_changed()

    def checked(self):
        return [self.items.item(i).data(Qt.UserRole) for i in range(self.items.count())
                if self.items.item(i).checkState() == Qt.Checked]

    def _is_dir_item(self, name):
        for i in range(self.items.count()):
            it = self.items.item(i)
            if it.data(Qt.UserRole) == name:
                return it.text().startswith("📁")
        return False

    def _items_changed(self, *_):
        """Tracking choices = newest track folder per plate after the copy (existing Source + checked items)."""
        code = self.shot_code()
        cur = self.track.value()
        best = {}
        shot_src = os.path.join(self.shot_dir(), pc.SOURCE_DIR) if code else ""
        src = self.src.text().strip()
        existing = (list_dir(shot_src) if shot_src else None) or {}
        checked = set(self.checked())
        src_dirs = {n for n in checked if self._is_dir_item(n)}
        for base, names in ((shot_src, [e.name for e in existing.values() if e.is_dir]), (src, src_dirs)):
            for n in names:
                m = pc.TRACK_DIR_RE.match(n)
                if m:
                    plate, ver = m["plate"].lower(), int(m["ver"])
                    if plate not in best or ver >= best[plate][0]:
                        best[plate] = (ver, n, base)
        choices = []
        for plate in sorted(best):
            _v, n, base = best[plate]
            files = sorted((list_dir(os.path.join(base, n)) or {}).values(), key=lambda x: x.name.lower())
            for en in files:
                f = en.name
                if f.lower().endswith(pc.TRACK_IMPORT_EXT) and not en.is_dir:
                    dest = os.path.join(shot_src, n, f)
                    choices.append((dest + "|" + plate, f"{n} / {f}"))
        choices.append(("", "Skip (don't import)"))
        self.track.set_choices(choices)
        if cur and any(c[0] == cur for c in choices):
            self.track.set_value(cur)
        else:
            pref = next((c[0] for ext in (".abc", ".usd", ".usdc", ".usda", ".fbx") for c in choices
                         if c[0].split("|")[0].lower().endswith(ext)), "")
            self.track.set_value(pref)
        self._update()

    def values(self):
        track, _, plate = self.track.value().partition("|")
        return {"src": self.src.text().strip(), "shot": self.shot_code(), "effect": self.effect.text().strip(),
                "task": self.task.value(), "items": self.checked(), "overwrite": self.overwrite.isChecked(),
                "track": track, "plate": plate, "description": self.desc.toPlainText().strip(),
                "due": self.due.date().toString("yyyy-MM-dd") if self.due_on.isChecked() else "",
                "assign_me": self.assign_me.isChecked()}

    def _update(self, *_):
        v = self.values()
        err = ""
        src_ok = v["src"] and os.path.isdir(v["src"])
        if v["src"] and not src_ok:
            err = "Source folder not found"
        elif not v["shot"]:
            err = "Pick a source folder whose path has the shot code (e.g. ...\\ELOT0229\\...)"
        else:
            err = pc.validate_effect_name(v["effect"])
            if v["effect"] and not err and os.path.exists(os.path.join(self.shot_dir(), v["effect"])):
                err = f"Effect already exists: {os.path.join(self.shot_dir(), v['effect'])}"
        if not err and not os.path.isdir(self.project.root):
            err = f"Project folder not reachable: {self.project.root}"
        shot_dir = self.shot_dir() or "<shot>"
        eff = v["effect"] or "<Effect>"
        lines = ["<b>On Create:</b>"]
        if os.path.isdir(shot_dir):
            lines.append(f"Reuse shot folder: {shot_dir}")
            if not os.path.isfile(os.path.join(shot_dir, pc.SHOT_JSON)):
                lines.append("Add shot.json (description, due date, frame range)")
        else:
            lines.append(f"Create shot folder: {shot_dir}  (Source, {pc.PLACEHOLDER_EFFECT}, shot.json)")
        lines.append(f"Create effect folder: {os.path.join(shot_dir, eff)}  (CG/…, Comp, Delivery, effect.json)")
        if v["items"]:
            from ..core.jobs import plan_copy
            pairs, skipped = plan_copy(v["src"], v["items"], os.path.join(shot_dir, pc.SOURCE_DIR), v["overwrite"])
            lines.append(f"Copy {len(pairs)} item(s) to {os.path.join(shot_dir, pc.SOURCE_DIR)} in the background"
                         + (f"; skip {len(skipped)} already there ({', '.join(skipped[:3])}"
                            f"{'…' if len(skipped) > 3 else ''})" if skipped else ""))
        else:
            lines.append("Copy nothing (no source items checked)")
        if v["task"]:
            out = pc.shot_task_file(os.path.join(shot_dir, eff), v["shot"] or "<SHOT>", eff, v["task"], 1)
            lines.append(f"Blender (background): {out}")
            lines.append("  from your startup scene" + (f", importing {os.path.basename(v['track'])} (Tracking "
                                                        "collection, scene camera, frame range, ref movie background)"
                                                        if v["track"] else ", no tracking import"))
            if v["assign_me"]:
                lines.append(f"{pc.shot_task(v['task'])[1]}: In Progress, assigned to "
                             f"{self.project.user_name(self.project.user_id)}")
            if not self.settings["blender_exe"]:
                lines.append("<span style='color:#f59e0b'>Blender path is not set (Settings): the .blend is skipped.</span>")
        lines.append("Cancel = nothing is created.")
        _review(self.review, lines, err)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not err and bool(v["effect"]))


class NewVfxAssetDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle("New Asset")
        self.resize(600, 480)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(placeholderText="e.g. Shark_A")
        self.type = ChoiceCombo([(t[0], t[1]) for t in pc.VFX_ASSET_TYPES])
        self.type.set_value("Prop")
        self.refs = QLineEdit(placeholderText="optional folder of reference images")
        browse = QPushButton("Browse…")
        browse.setToolTip("Pick the folder in a file browser")
        browse.clicked.connect(self._browse)
        refrow = QHBoxLayout()
        refrow.addWidget(self.refs)
        refrow.addWidget(browse)
        self.desc = QPlainTextEdit()
        self.desc.setFixedHeight(60)
        self.build = QCheckBox("Create the first file of the first task in Blender now (background, your startup scene)")
        self.build.setChecked(True)
        self.assign_me = QCheckBox("Assign all tasks to me")
        self.assign_me.setChecked(True)
        form.addRow("Name", self.name)
        form.addRow("Type", self.type)
        form.addRow("References", refrow)
        form.addRow("Description", self.desc)
        form.addRow("", self.build)
        form.addRow("", self.assign_me)
        lay.addLayout(form)
        self.review = QLabel()
        self.review.setObjectName("Muted")
        self.review.setWordWrap(True)
        lay.addWidget(self.review, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Create")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.name.textChanged.connect(self._update)
        self.refs.textChanged.connect(self._update)
        self.type.picked.connect(self._update)
        self.build.toggled.connect(self._update)
        self._update()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Reference images folder")
        if d:
            self.refs.setText(d)

    def values(self):
        t = pc.vfx_asset_type(self.type.value())
        return {"name": self.name.text().strip(), "type": t[0], "refs": self.refs.text().strip(),
                "description": self.desc.toPlainText().strip(), "build": self.build.isChecked(),
                "first_task": t[2][0], "assign_me": self.assign_me.isChecked()}

    def _update(self, *_):
        v = self.values()
        err = pc.validate_name(v["name"])
        d = pc.vfx_asset_dir_for(self.project.root, v["type"], v["name"] or "<Name>")
        if not err and os.path.exists(d):
            err = "An asset with this name already exists"
        if v["refs"] and not os.path.isdir(v["refs"]):
            err = err or "Reference folder not found"
        t = pc.vfx_asset_type(v["type"])
        lines = [f"<b>Will create:</b> {d}", f"Folders: {', '.join(pc.vfx_asset_folders(v['type']))}",
                 f"asset.json with tasks: {', '.join(pc.vfx_asset_task(x)[1] for x in t[2])}"]
        refs = ref_images(v["refs"])
        if refs:
            lines.append(f"Copy {len(refs)} reference image(s) to {pc.VFX_REF_DIR}")
        if v["build"]:
            lines.append(f"Blender (background): {pc.vfx_asset_task_file(d, v['name'] or '<Name>', t[2][0])}")
        _review(self.review, lines, err)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not err)


class CastDialog(QDialog):
    """Pick the library assets used in an effect (the breakdown)."""

    def __init__(self, project, effect, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Assets in {effect.key}")
        self.resize(480, 560)
        lay = QVBoxLayout(self)
        self.search = QLineEdit(placeholderText="Filter…")
        lay.addWidget(self.search)
        self.list = QListWidget()
        cur = set(effect.assets())
        for a in sorted(project.assets.values(), key=lambda a: (a.category, a.name.lower())):
            it = QListWidgetItem(f"{a.name}    ·  {a.type_label()}")
            it.setData(Qt.UserRole, a.key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if a.key in cur else Qt.Unchecked)
            self.list.addItem(it)
        if not project.assets:
            lay.addWidget(QLabel("No assets yet: create them on the Assets page (Create > New Asset)."))
        lay.addWidget(self.list, 1)
        self.search.textChanged.connect(self._filter)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _filter(self, text):
        words = text.lower().split()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(not all(w in it.text().lower() for w in words))

    def selected(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]
