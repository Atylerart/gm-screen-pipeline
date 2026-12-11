"""Setup check dialog: everything this PC needs for the open project, each row with a Fix button."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFrame, QGridLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

MARK = {True: ("✓", "#22c55e"), "required": ("✗", "#ef4444"), "recommended": ("!", "#f59e0b"),
        "info": ("i", "#3b82f6")}
LEVEL_TIP = {"required": "Needed: parts of the pipeline don't work without it.",
             "recommended": "Recommended: works without it, but you miss something (sharing, locks, publishing).",
             "info": "Can't be checked automatically. Click the button to see how to check it."}


class SetupCheckDialog(QDialog):
    def __init__(self, main, rows, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.setWindowTitle("Setup check")
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        bad = [r for r in rows if not r["ok"] and r["level"] == "required"]
        head = QLabel(("<b>All set.</b> Everything this project needs is in place on this PC." if not bad else
                       f"<b>{len(bad)} thing{'s' if len(bad) != 1 else ''} to fix</b> before everything works. "
                       "Click the button on each row; GM's Screen does the rest."))
        head.setWordWrap(True)
        lay.addWidget(head)
        body = QWidget()
        g = QGridLayout(body)
        g.setColumnStretch(1, 1)
        order = {"required": 0, "recommended": 1, "info": 2}
        rows = sorted(rows, key=lambda r: (r["ok"], order.get(r["level"], 3)))
        for i, r in enumerate(rows):
            sym, col = MARK[True] if r["ok"] and r["level"] != "info" else MARK[r["level"]]
            m = QLabel(sym)
            m.setStyleSheet(f"color:{col}; font-size:16pt; font-weight:700;")
            m.setToolTip("OK" if r["ok"] and r["level"] != "info" else LEVEL_TIP[r["level"]])
            m.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            t = QLabel(f"<b>{r['title']}</b><br><span style='color:#a1a1aa'>{r['detail']}</span>")
            t.setWordWrap(True)
            t.setTextFormat(Qt.RichText)
            g.addWidget(m, i, 0)
            g.addWidget(t, i, 1)
            if r["fix"] and (not r["ok"] or r["level"] == "info" or r["id"] == "name"):
                b = QPushButton(r["fix_text"] if not r["ok"] or r["level"] == "info" else "Change")
                if not r["ok"] and r["level"] == "required":
                    b.setObjectName("Primary")
                b.setToolTip("Fix this now")
                b.clicked.connect(lambda _=False, fix=r["fix"]: self._fix(fix))
                g.addWidget(b, i, 2, Qt.AlignTop)
            line = QFrame()
            line.setFrameShape(QFrame.HLine)
            line.setStyleSheet("color:#2a2a30;")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)
        bb = QDialogButtonBox()
        again = bb.addButton("Check again", QDialogButtonBox.ActionRole)
        again.setToolTip("Run every check again (after you installed or set something)")
        again.clicked.connect(lambda: (self.accept(), self.main.setup_check(show=True)))
        close = bb.addButton("Close", QDialogButtonBox.RejectRole)
        close.clicked.connect(self.reject)
        lay.addWidget(bb)

    def _fix(self, fix):
        self.accept()
        self.main.setup_fix(fix)
