"""Review dialog for Upgrade project (core/upgrade.py): lists every move before anything is written."""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from ..core import upgrade


class UpgradeDialog(QDialog):
    def __init__(self, root, moves, blender_set, parent=None, intro_html=None, title="Upgrade project folders",
                 go_text="Upgrade"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 620)
        lay = QVBoxLayout(self)
        s = upgrade.summary(moves)
        intro = QLabel(intro_html or (
            "<b>This project was made by an older GM's Screen.</b> The new version uses clearer folder names and "
            "one work file per task (Plastic keeps the history). Nothing is deleted.<br><br>"
            f"• {s['work_files']} work file(s) lose their _v### number (the newest version becomes the work file)<br>"
            f"• {s['old_versions']} older version(s) move to an <i>_OldVersions</i> folder next to them<br>"
            f"• {s['local']} export folder(s) move to <i>.local</i>, which is never checked in<br>"
            "• Library becomes Assets, 00_Ref becomes Ref, an environment's Unique becomes Assets<br>"
            "• Links inside your .blend files are fixed by Blender in the background"
            + ("" if blender_set else " <span style='color:#f59e0b'>(Blender path is not set: links will "
                                      "not be fixed. Set it in Settings first.)</span>") + "<br><br>"
            "<b>Before you start:</b> close Blender, Painter and Unreal, and check in your pending changes. "
            "Afterwards, check in the moves so the team gets them in one go."))
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.RichText)
        lay.addWidget(intro)
        tree = QTreeWidget()
        tree.setHeaderLabels(["From", "To", "Why"])
        tree.setRootIsDecorated(False)
        tree.setToolTip("Every change the upgrade makes, in order")
        for m in moves:
            if not m.get("dst"):
                continue
            it = QTreeWidgetItem([os.path.relpath(m["src"], root), os.path.relpath(m["dst"], root), m["why"]])
            it.setToolTip(0, m["src"])
            it.setToolTip(1, m["dst"])
            tree.addTopLevelItem(it)
        for c in range(3):
            tree.resizeColumnToContents(c)
        lay.addWidget(tree, 1)
        bb = QDialogButtonBox()
        go = bb.addButton(go_text, QDialogButtonBox.AcceptRole)
        go.setToolTip("Move the files as listed. You can watch it in the background jobs (status bar).")
        later = bb.addButton("Not now", QDialogButtonBox.RejectRole)
        later.setToolTip("Keep working as is. GM's Screen asks again next time you open this project.")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
