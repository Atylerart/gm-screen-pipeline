"""Settings > Folder Layout: every folder and file name of a Game project, in one place.

The names live in <project>/.gmscreen/layout.json (gms_core.layout.ROLES lists them). GM's Screen, the Blender
add-on, the Unreal bridge and the Painter plugin all build their paths from it. Changing a name moves the existing
folders (reviewed first) and fixes the links inside .blend files; check the result in to your version control
yourself so the team gets it.
"""
from PySide6.QtCore import Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from gms_core import layout

GROUPS = [("Top folders", "top"), ("Inside every asset and environment", "entity"), ("File names", "file"),
          ("Generated files", "path")]


def preview(names):
    """Text tree of an example asset and environment with these names."""
    n = names
    try:
        af = n["asset_file"].format(asset="Crate") + ".blend"
        anim = n["anim_file"].format(asset="Hero") + ".blend"
        ef = n["env_file"].format(env="Harbor", step="Blockout") + ".blend"
        spp = n["painter_file"].format(asset="Crate") + ".spp"
    except (KeyError, IndexError, ValueError):
        return "(fix the file names first)"
    return "\n".join([
        "<project>/            (Unreal's Content/<Project>/ mirrors it)",
        f"  {n['props']}/Prop/Crate/",
        "    asset.json",
        f"    {af}          (Blockout, High, Low, Collision)",
        f"    {spp}",
        f"    {n['ref']}/",
        f"    {n['export']}/            (what Unreal imports; Publish writes it)",
        "    .local/            (your own scratch files, never checked in)",
        f"  {n['characters']}/Hero/",
        f"    {n['animations']}/{anim}",
        f"  {n['materials']}/MetalPainted/",
        f"  {n['environments']}/Harbor/",
        "    environment.json",
        f"    {ef}          (Blockout and Layout)",
        "    Lamp/              (an asset only Harbor uses, laid out like Crate)",
        f"    {n['ref']}/",
        f"  {n['asset_library']}",
        f"  {n['project_ref']}/   {n['documents']}/   {n['story']}/   (project-wide folders)",
    ])


class FolderLayoutPage(QWidget):
    apply_requested = Signal(dict, dict)        # old names, new names

    def __init__(self, project, parent=None):   # project: core.store.Store
        super().__init__(parent)
        self.project = project
        self.saved = layout.read_names(project.root)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Every folder and file name in this project. All the tools (GM's Screen, Blender, Unreal, Painter) "
            "read them from here, so a change here is a change everywhere.<br>"
            "Changing a name <b>moves the existing files</b>: you see the full list before anything happens. "
            "None of these can be removed, only renamed.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        body = QHBoxLayout()
        form_w = QWidget()
        form = QFormLayout(form_w)
        self.edits = {}
        for title, kind in GROUPS:
            h = QLabel(f"<b>{title}</b>")
            form.addRow(h)
            for role, default, what, k in layout.ROLES:
                if k != kind:
                    continue
                e = QLineEdit(self.saved.get(role, default))
                e.setPlaceholderText(default)
                e.setToolTip(f"{what}\nDefault: {default}"
                             + ("\nUse {asset} or {env} where the name goes." if kind == "file" else ""))
                e.textChanged.connect(self._changed)
                self.edits[role] = e
                form.addRow(what.split(" (")[0], e)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_w)
        body.addWidget(scroll, 3)
        right = QVBoxLayout()
        right.addWidget(QLabel("<b>Preview</b> (an example asset and environment)"))
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        self.preview.setFont(f)
        self.preview.setToolTip("How the project will look with these names")
        right.addWidget(self.preview, 1)
        self.errors = QLabel()
        self.errors.setWordWrap(True)
        self.errors.setStyleSheet("color:#ef4444;")
        right.addWidget(self.errors)
        body.addLayout(right, 2)
        lay.addLayout(body, 1)
        row = QHBoxLayout()
        self.b_reset = QPushButton("Back to defaults")
        self.b_reset.setToolTip("Fill in the standard names (nothing changes until you click Apply)")
        self.b_reset.clicked.connect(lambda: self._fill(layout.DEFAULTS))
        self.b_undo = QPushButton("Undo my edits")
        self.b_undo.setToolTip("Go back to the names the project uses now")
        self.b_undo.clicked.connect(lambda: self._fill(self.saved))
        self.b_apply = QPushButton("Review and apply…")
        self.b_apply.setObjectName("Primary")
        self.b_apply.setToolTip("Shows every file that will move. Nothing happens until you confirm there.")
        self.b_apply.clicked.connect(lambda: self.apply_requested.emit(dict(self.saved), self.names()))
        row.addWidget(self.b_reset)
        row.addWidget(self.b_undo)
        row.addStretch(1)
        row.addWidget(self.b_apply)
        lay.addLayout(row)
        self._changed()

    def names(self):
        return {r: (self.edits[r].text().strip() or self.edits[r].placeholderText()) for r in self.edits}

    def _fill(self, names):
        for r, e in self.edits.items():
            e.setText(names.get(r, layout.DEFAULTS[r]))

    def _changed(self, *_):
        n = self.names()
        errs = layout.validate(n)
        self.errors.setText("\n".join(errs))
        self.preview.setPlainText(preview(n))
        changed = n != self.saved
        self.b_apply.setEnabled(changed and not errs)
        self.b_apply.setToolTip("Fix the problems in red first" if errs else
                                "Nothing changed yet" if not changed else
                                "Shows every file that will move. Nothing happens until you confirm there.")
