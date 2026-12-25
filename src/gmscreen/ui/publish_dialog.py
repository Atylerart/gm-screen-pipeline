"""Choose files to publish: every task whose file was saved after its last publish (the orange dot), with a tick box
each. OK publishes the ticked ones, Publish all publishes every one, one after the other in the background."""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from gms_core import concept, publish
from gms_core.util import rel
from .widgets import label


def changed_tasks(project):
    """[(entity, task)] of every task with saved, unpublished changes (asset tasks, and environments' Concept), by
    name then task order."""
    out = []
    items = list(project.assets.values()) + list(getattr(project, "envs", {}).values())
    for e in sorted(items, key=lambda a: a.name.lower()):
        for k, _t in e.tasks():
            if e.publish_status(k) == "changed":
                out.append((e, k))
    return out


class PublishChoiceDialog(QDialog):
    """chosen(): [(entity, task)] to publish after exec() returned true; comment(): the optional note."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose files to publish")
        self.resize(720, 460)
        self.items = changed_tasks(project)
        self._all = False
        lay = QVBoxLayout(self)
        n = len(self.items)
        head = (f"{n} file{'s were' if n != 1 else ' was'} saved after the last publish." if n else
                "Nothing to publish: every file is published as saved.")
        lay.addWidget(label(
            head + " Tick the ones to publish and press OK, or press Publish all. Each is checked, exported into "
            "its asset's Export folder and imported into your Unreal, one after the other. Save your files first: "
            "unsaved changes are not included.", "Muted", wrap=True))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Publish", "Asset", "Task", "File", "Last published"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setToolTip("Tick the files to publish. Hover a row to see what its publish sends.")
        for e, k in self.items:
            src = e.work_file(k)
            if k == "CONCEPT":
                n = len(concept.to_publish(e.dir, e.data))
                what = f"{n} painting{'s' if n != 1 else ''} into the Ref folder"
            elif k == "IMAGES":
                what = f"{len(e.images())} image{'s' if len(e.images()) != 1 else ''}"
            else:
                what = os.path.basename(src) if src else "your exported textures"
            it = QTreeWidgetItem(["", e.name, e.task_label(k), what,
                                  _last_published(e, k)])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Unchecked)
            tip = e.publish_tip(k)
            for c in range(5):
                it.setToolTip(c, tip)
            self.tree.addTopLevelItem(it)
        for c in range(1, 5):
            self.tree.resizeColumnToContents(c)
        self.tree.setColumnWidth(0, 70)
        self.tree.itemChanged.connect(self._update)
        lay.addWidget(self.tree, 1)
        self.note = QLineEdit(placeholderText="What changed? (optional, shown in Activity for each publish)")
        self.note.setToolTip("A short note saved with every publish of this batch (Activity shows it).")
        lay.addWidget(self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setObjectName("Primary")
        self.ok.setToolTip("Publish the ticked files.")
        bb.button(QDialogButtonBox.Cancel).setToolTip("Close without publishing anything.")
        self.b_all = QPushButton("Publish all")
        self.b_all.setToolTip("Publish every file in the list, ticked or not.")
        self.b_all.clicked.connect(self._publish_all)
        bb.addButton(self.b_all, QDialogButtonBox.ActionRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.b_all.setEnabled(bool(self.items))
        self._update()

    def _rows(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def _update(self, *_):
        n = sum(1 for it in self._rows() if it.checkState(0) == Qt.Checked)
        self.ok.setEnabled(n > 0)
        self.ok.setText(f"OK ({n})" if n else "OK")

    def _publish_all(self):
        self._all = True
        self.accept()

    def chosen(self):
        if self._all:
            return list(self.items)
        return [x for x, it in zip(self.items, self._rows()) if it.checkState(0) == Qt.Checked]

    def comment(self):
        return self.note.text().strip()


def _last_published(e, task):
    if task == "CONCEPT":
        rec = max(concept.records(e.dir, e.data).values(), key=lambda r: r.get("time", ""), default=None)
        return _when(rec)
    recs = [publish.record(e.dir, p, e.data) for p in publish.parts_of_task(e.dir, task, e.data)]
    rec = max((r for r in recs if r), key=lambda r: r.get("time", ""), default=None)
    return _when(rec)


def _when(rec):
    if not rec:
        return "never"
    return rec.get("time", "")[:16].replace("T", " ") + (f" by {rec['user']}" if rec.get("user") else "")


class ConceptPublishDialog(QDialog):
    """Publish on a Concept task: every painting with a tick box (the ones saved after their last publish, or never
    published, ticked). OK writes the ticked paintings' flattened images into the Ref folder."""

    def __init__(self, e, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Publish {e.name} Concept")
        self.resize(680, 380)
        self.paintings = concept.paintings(e.dir)
        recs = concept.records(e.dir, e.data)
        lay = QVBoxLayout(self)
        lay.addWidget(label(
            "Tick the paintings to publish. Each one's flattened image is written into the Ref folder as "
            "<painting name>.png (replacing the one from its last publish). Nothing goes to Unreal. Save in your "
            "painting app first: unsaved changes are not included.", "Muted", wrap=True))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Publish", "Painting", "State", "Last published"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        for p in self.paintings:
            st = concept.painting_state(e.dir, p, e.data)
            it = QTreeWidgetItem(["", os.path.basename(p), publish.STATE_LABEL.get(st, st),
                                  _when(recs.get(rel(p, e.dir)))])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if st != "current" else Qt.Unchecked)
            it.setToolTip(1, f"Writes {os.path.relpath(concept.image_path(e.dir, p), e.dir)}")
            self.tree.addTopLevelItem(it)
        for c in range(1, 4):
            self.tree.resizeColumnToContents(c)
        self.tree.setColumnWidth(0, 70)
        self.tree.itemChanged.connect(self._update)
        lay.addWidget(self.tree, 1)
        self.note = QLineEdit(placeholderText="What changed? (optional, shown in Activity)")
        lay.addWidget(self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setObjectName("Primary")
        self.ok.setToolTip("Write the ticked paintings' flattened images into the Ref folder.")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._update()

    def _rows(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def _update(self, *_):
        n = sum(1 for it in self._rows() if it.checkState(0) == Qt.Checked)
        self.ok.setEnabled(n > 0)
        self.ok.setText(f"Publish ({n})" if n else "Publish")

    def chosen(self):
        return [p for p, it in zip(self.paintings, self._rows()) if it.checkState(0) == Qt.Checked]

    def comment(self):
        return self.note.text().strip()
