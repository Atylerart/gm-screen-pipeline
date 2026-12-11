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
    """Stays open while you fix things: each Fix runs, then every check runs again and the rows update in place.
    Closes only with Done."""

    def __init__(self, main, rows, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.setWindowTitle("Setup check")
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        self.head = QLabel()
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        lay.addWidget(self.scroll, 1)
        bb = QDialogButtonBox()
        self.again = bb.addButton("Check again", QDialogButtonBox.ActionRole)
        self.again.setToolTip("Run every check again (after you installed or set something outside GM's Screen)")
        self.again.clicked.connect(self.recheck)
        done = bb.addButton("Done", QDialogButtonBox.AcceptRole)
        done.setToolTip("Close the setup check. You can open it again from Help > Setup check.")
        done.clicked.connect(self.accept)
        lay.addWidget(bb)
        self.set_rows(rows)

    def set_rows(self, rows):
        self.again.setEnabled(True)
        bad = [r for r in rows if not r["ok"] and r["level"] == "required"]
        self.head.setText("<b>All set.</b> Everything this project needs is in place on this PC. Click Done."
                          if not bad else
                          f"<b>{len(bad)} thing{'s' if len(bad) != 1 else ''} to fix</b> before everything works. "
                          "Click the button on each row; this window stays open and updates as you go.")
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
            if r["fix"] and (not r["ok"] or r["level"] == "info" or r["id"] in ("name", "vcs")):
                b = QPushButton(r["fix_text"] if not r["ok"] or r["level"] == "info" or r["id"] == "vcs" else "Change")
                if not r["ok"] and r["level"] == "required":
                    b.setObjectName("Primary")
                b.setToolTip("Fix this now. This window stays open and checks again afterwards.")
                b.clicked.connect(lambda _=False, fix=r["fix"]: self._fix(fix))
                g.addWidget(b, i, 2, Qt.AlignTop)
        g.setRowStretch(len(rows), 1)
        self.scroll.setWidget(body)

    def recheck(self):
        self.again.setEnabled(False)
        self.head.setText("Checking again…")
        self.main.setup_check(show=True, dialog=self)

    def _fix(self, fix):
        self.main.setup_fix(fix, parent=self)
        self.recheck()
