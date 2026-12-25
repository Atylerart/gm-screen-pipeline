"""New asset / environment / project dialogs. Each shows a review of what will be written."""
import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)

from gms_core import layout
from gms_core import model as pc
from ..core.jobs import ref_images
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
        for w in (self.dest, self.cat, self.mesh):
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
        self.tex.setEnabled("TEX" in c[3])
        self._update()

    def values(self):
        return {"name": self.name.text().strip(), "env": self.dest.value(), "cat": self.cat.value(),
                "mesh_type": self.mesh.value() if pc.category(self.cat.value())[4] else "STATIC",
                "tex_size": self.tex.currentData(), "height": self.height.value(),
                "refs": self.refs.text().strip(),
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
                 f"Folders: {', '.join(pc.asset_folders(self.project.root, v['cat'], v['mesh_type']))}",
                 f"asset.json with tasks: {', '.join(tasks) or 'none'}"]
        if pc.category(v["cat"])[4]:
            lines.append(f"Engine name: {pc.engine_asset_name(v['name'] or '<Name>', v['mesh_type'])}")
            if v["build"]:
                mdl = os.path.relpath(pc.asset_file(d, v["name"] or "<Name>"), d).replace(os.sep, "/")
                lines.append(f"Blender (background): {mdl} with collections, the Unreal exporter, a scale "
                             "reference and the reference images")
        if "IMAGES" in tasks:
            lines.append("Put the finished images in the Images folder; Publish imports each one into Unreal as a "
                         "texture")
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
        tasks = ", ".join(pc.env_task(t)[1] for t in pc.ENV_ALL_TASKS)
        lay = layout.load(self.project.root)
        lines = [f"<b>Will create:</b> {d}",
                 f"Folders: {lay.ref}, {lay.export} (the environment's own assets go in its folder too)",
                 f"environment.json with the tasks {tasks}"]
        if self.build.isChecked():
            blk = os.path.relpath(pc.env_file(d, "BLOCKOUT", n or "<Name>"), d).replace(os.sep, "/")
            lines.append(f"Blender (background): {blk}, the Blockout step's file")
        lines.append("Every step after Concept has its own Blender file and its own Unreal sublevel, synced both ways; the "
                     "environment's main level in Unreal holds every step's sublevel.")
        if err:
            lines.insert(0, f"<span style='color:#ef4444'><b>{err}</b></span>")
        self.review.setText("<br>".join(lines))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not err)


class NewProjectDialog(QDialog):
    """Pick a folder (and a name) for a new project. An existing GM's Screen project there is just opened."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.resize(620, 300)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.folder = QLineEdit(placeholderText="Any folder: your version-control workspace, a shared drive…")
        self.folder.setToolTip("The folder the project lives in. Assets, Environments, Ref, Documents and Story "
                               "are made inside it.")
        b = QPushButton("Browse…")
        b.setToolTip("Pick the folder in a file browser.")
        b.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(b)
        self.name = QLineEdit()
        self.name.setToolTip("Shown in the title bar and used as the Unreal content folder name by default.")
        form.addRow("Folder", row)
        form.addRow("Project name", self.name)
        lay.addLayout(form)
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
        notes = []
        if d and os.path.isdir(d):
            root = layout.find_root(d)
            if root and os.path.normcase(os.path.normpath(root)) != os.path.normcase(os.path.normpath(d)):
                notes.append(f"This folder is inside the project {root}. That folder will be used as the "
                             "project, so Blender and GM's Screen agree on the project root.")
            elif root:
                notes.append("This is already a GM's Screen project: it will just be opened.")
        else:
            notes.append("Pick a folder. It is created if it does not exist yet.")
        lay = layout.DEFAULTS
        notes.append(f"Creates {lay['characters']}, {lay['props']}, {lay['materials']} and {lay['environments']}, "
                     "and a .gmscreen folder (the tracker's data). "
                     f"{lay['project_ref']}, {lay['documents']} and {lay['story']} are made when first used.")
        self.note.setText("\n\n".join(notes))
        self.bb.button(QDialogButtonBox.Ok).setEnabled(bool(d))

    def root(self):
        d = os.path.normpath(self.folder.text().strip())
        if os.path.isdir(d):
            return layout.find_root(d) or d
        return d


class MovesDialog(QDialog):
    """Review a list of moves ({"src", "dst", "why"}) before anything happens."""

    def __init__(self, root, moves, intro_html, parent=None, title="Change folder layout", go_text="Move files and apply"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        t = QLabel(intro_html)
        t.setWordWrap(True)
        lay.addWidget(t)
        lst = QPlainTextEdit(readOnly=True)
        lst.setLineWrapMode(QPlainTextEdit.NoWrap)

        def r(p):
            try:
                return os.path.relpath(p, root)
            except ValueError:
                return p
        lst.setPlainText("\n".join(f"{r(m['src'])}  →  {r(m['dst'])}   ({m.get('why', '')})" for m in moves)
                         or "Nothing to move: only the names for new items change.")
        lay.addWidget(lst, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText(go_text)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
