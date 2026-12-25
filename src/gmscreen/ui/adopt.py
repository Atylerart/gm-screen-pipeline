"""Adopting an existing project: the Convert window (move existing art and Unreal content into the pipeline layout).
When there is nothing left to convert it goes on to the structure check (every remaining mismatch between Explorer
and Unreal, with Fix), so running Convert again is how a project is checked. The work itself is in
gms_core.convert / gms_core.structure (disk) and gms_bridge.content (Unreal)."""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
                               QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from gms_core import convert, convert_apply, model, structure, ue_paths, unreal
from gms_core.util import open_path, rel

from ..core import jobs
from .widgets import button

UE_EXCLUDE = list(structure.SKIP_UE)


def scan_unreal(root, log=print):
    """Unreal's content list from the open editor, or None when no editor with the project answers."""
    try:
        res = unreal.bridge_call("content_scan", {"exclude": UE_EXCLUDE}, root, wait=3.0, log=log)
    except unreal.NoEditor:
        return None
    except Exception as e:  # noqa: BLE001  (remote execution missing, bridge not installed)
        log(f"Unreal: {e}")
        return None
    if not res.get("ok"):
        log("Unreal: " + res.get("error", "no answer"))
        return None
    return res.get("assets", [])


def unreal_move(root, payload, log=print):
    """Move in Unreal (references kept, redirectors cleaned up). Returns the result dict."""
    if payload.get("folders"):
        unreal.bridge_call("content_make_folders", {"folders": payload["folders"]}, root, log=log)
    res = {"moved": [], "errors": []}
    if payload.get("moves") or payload.get("fix_folders"):
        log(f"Unreal: moving {len(payload.get('moves', []))} item(s)…")
        cr = ue_paths.content_root(root)
        keep = payload.get("keep") or [cr] + [cr + "/" + f for f in ue_paths.starter_folders(root)]
        res = unreal.bridge_call("content_move", {"moves": payload.get("moves", []), "keep": keep,
                                                  "sweep": bool(payload.get("sweep")),
                                                  "fix_folders": payload.get("fix_folders", [])},
                                 root, wait=3.0, log=log, unattended=False)
        if not res.get("ok"):
            res.setdefault("errors", []).append(res.get("error", "Unreal did not answer"))
    if payload.get("tags"):
        t = unreal.bridge_call("content_tag", {"tags": payload["tags"]}, root, log=log)
        res.setdefault("errors", []).extend(t.get("errors", []))
    return res


# ---------------------------------------------------------------------------
# Convert
# ---------------------------------------------------------------------------
COLS = ["", "Type", "Name", "Category / goes to", "Files on disk", "In Unreal", "Note"]


class ConvertDialog(QDialog):
    """Review what Convert will do, change names / categories / Blueprint folders, untick what to leave alone."""

    def __init__(self, win):
        super().__init__(win)
        self.win, self.root = win, win.project.root
        self.rows, self.ue_items = [], None
        self.setWindowTitle("Convert / check structure")
        self.resize(1180, 680)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "<b>Convert moves your existing art and Unreal content into the pipeline layout.</b> Each row is an "
            "asset, environment or Blueprint. Change a name or category by clicking it; untick a row to leave it "
            "where it is.<br>On disk, files are moved (never deleted or overwritten) and Blender's links are fixed. "
            "In Unreal, assets, Blueprints and levels are moved with Unreal's own move, so everything that uses them "
            "keeps working, then the redirectors are cleaned up. A report is saved in .gmscreen/reports.<br>"
            "<b>Before you start:</b> close Blender and Painter; keep Unreal open with this project. Check in to "
            "version control afterwards.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.status = QLabel("Scanning…")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        hh = self.table.horizontalHeader()
        for i, mode in enumerate([QHeaderView.ResizeToContents] * 4 + [QHeaderView.Stretch] * 2 +
                                 [QHeaderView.Interactive]):
            hh.setSectionResizeMode(i, mode)
        self.table.itemChanged.connect(self._edited)
        lay.addWidget(self.table, 1)
        bb = QHBoxLayout()
        bb.addWidget(button("Scan again", self.scan, tip="Read the project folder and Unreal again (open Unreal "
                                                          "first to include its content)."))
        bb.addWidget(button("Preview…", self.preview, tip="Every file and Unreal item that will move, and where."))
        bb.addWidget(button("Check structure…", self.check_structure,
                            tip="List anything else where Unreal doesn't match Explorer (misplaced assets and levels, "
                                "leftover redirectors) and fix it."))
        bb.addStretch(1)
        self.go = button("Convert", self.apply, primary=True,
                         tip="Move the ticked rows. Nothing is deleted; a report lists everything.")
        bb.addWidget(self.go)
        bb.addWidget(button("Close", self.reject))
        lay.addLayout(bb)
        self.scan()

    # ------------------------------------------------------------------ scan
    def scan(self):
        self.status.setText("Scanning the project folder and Unreal…")
        self.go.setEnabled(False)
        root = self.root

        def work(log, cancelled):
            files = convert.scan_disk(root)
            items = scan_unreal(root, log)
            return files, items, convert.build_plan(root, files, items)

        def done(res):
            if not isinstance(res, tuple):
                return
            files, self.ue_items, self.rows = res
            ue = ("Unreal: not open, so only files on disk are listed. Open this project in Unreal (with the "
                  "GM's Screen bridge installed) and press Scan again to move Unreal content too."
                  if self.ue_items is None else f"Unreal: connected, {len(self.ue_items)} item(s) read.")
            self.status.setText(f"{len(files)} file(s) on disk outside any asset or environment. {ue}")
            self._fill()
            self.go.setEnabled(bool(self.rows))
            if not any(r["include"] for r in self.rows) and self.isVisible():
                self.status.setText(self.status.text() + " Nothing to convert: checking the structure next.")
                self.check_structure()
        self.win.jobs.run("Convert: scanning", work, on_done=done, quiet=True)

    def _fill(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if r["include"] else Qt.Unchecked)
            chk.setToolTip("Ticked: convert this row. Unticked: leave it where it is.")
            self.table.setItem(i, 0, chk)
            self.table.setItem(i, 1, _ro(r["kind"].capitalize()))
            name = QTableWidgetItem(r["name"])
            if r["kind"] not in ("asset", "environment"):
                name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            name.setToolTip("Click to rename. Letters, digits and _ only, starting with a letter.")
            self.table.setItem(i, 2, name)
            self.table.setCellWidget(i, 3, self._choice(r))
            files = [rel(f["src"], self.root) for f in r["files"]]
            it = _ro(f"{len(files)} file(s)" if files else "")
            it.setToolTip("\n".join(files))
            self.table.setItem(i, 4, it)
            ue = [u["path"] for u in r["ue"]]
            it = _ro(f"{len(ue)} item(s)" if ue else "")
            it.setToolTip("\n".join(ue))
            self.table.setItem(i, 5, it)
            self.table.setItem(i, 6, _ro(r.get("note", "")))
        self.table.blockSignals(False)

    def _choice(self, r):
        cb = QComboBox()
        if r["kind"] == "asset":
            for cid, label, *_ in model.CATEGORIES:
                cb.addItem(label, cid)
            cb.setCurrentIndex(max(0, cb.findData(r["category"])))
            cb.setToolTip("Category: the asset goes to Characters/<Name>, Props/<Category>/<Name> or "
                          "Materials/<Name>, on disk and in Unreal.")
            cb.currentIndexChanged.connect(lambda _i, r=r, cb=cb: r.update(category=cb.currentData()))
        elif r["kind"] == "blueprint":
            for f in ("Core", "Blueprints", "UI"):
                cb.addItem(f"{ue_paths.content_root(self.root)}/{f}", f)
            cb.setCurrentIndex(max(0, cb.findData(r["dest"])))
            cb.setToolTip("Unreal folder for this Blueprint. Core: game framework (GameMode, PlayerController…). "
                          "UI: widgets. Blueprints: everything else.")
            cb.currentIndexChanged.connect(lambda _i, r=r, cb=cb: r.update(dest=cb.currentData()))
        elif r["kind"] == "files":
            cb.addItem(f"Sort into {self._lay('project_ref')} / {self._lay('documents')}", "sort")
            cb.setToolTip("Images, video and other files go to the project's reference folder, documents to the "
                          "documents folder, keeping their sub-folders. Untick the row to leave the folder as it is.")
            cb.setEnabled(False)
        elif r["kind"] == "unreal":
            cb.addItem("Sort by type", "sort")
            cb.setToolTip("Each item goes to the starter folder for its type (Materials, Materials/Textures, Audio, "
                          "VFX, UI, Blueprints, Maps, Animations, Data, Core…), keeping its sub-folders. Untick the "
                          "row to leave the folder where it is (for store or sample packs).")
            cb.setEnabled(False)
        else:
            cb.addItem("Environments/" + r["name"])
            cb.setEnabled(False)
        return cb

    def check_structure(self):
        StructureDialog(self.win, "<b>Nothing left to convert.</b>" if not self.rows else "").exec()

    def _lay(self, role):
        from gms_core import layout
        return layout.load(self.root)[role]

    def _edited(self, item):
        r = self.rows[item.row()]
        if item.column() == 0:
            r["include"] = item.checkState() == Qt.Checked
        elif item.column() == 2 and r["kind"] in ("asset", "environment"):
            r["name"] = item.text().strip()

    # ------------------------------------------------------------------ preview / apply
    def _plan_text(self):
        lines = []
        for r, pairs in convert_apply.preview(self.root, self.rows):
            where = "sorted by type" if r["kind"] == "files" else rel(convert.entity_dir(self.root, r), self.root)
            lines.append(f"{r['kind'].capitalize()} {r['name']}  ->  {where}")
            lines += [f"    {rel(a, self.root)}  ->  {rel(b, self.root)}" for a, b in pairs]
        if self.ue_items is not None:
            pay = convert_apply.ue_payload(self.root, self.rows)
            if pay["moves"]:
                lines += ["", "Unreal:"] + [f"    {m[0]}  ->  {m[1]}/{m[2] or m[0].rsplit('/', 1)[-1]}"
                                            for m in pay["moves"]]
        left = [r for r in self.rows if not r["include"]]
        if left:
            lines += ["", "Left alone: " + ", ".join(r["name"] for r in left)]
        return "\n".join(lines) or "Nothing ticked."

    def preview(self):
        TextDialog("Convert: what moves", self._plan_text(), self).exec()

    def apply(self):
        errs = convert.validate(self.rows)
        if errs:
            TextDialog("Fix these first", "\n".join(errs), self).exec()
            return
        if not TextDialog("Convert now?", self._plan_text(), self, ok="Convert").exec():
            return
        root, rows, ue_on = self.root, self.rows, self.ue_items is not None
        have_blender = bool(self.win.settings["blender_exe"])
        self.go.setEnabled(False)

        def work(log, cancelled):
            disk = convert_apply.apply_disk(root, rows, log, cancelled)
            remap = None
            job = convert_apply.remap_job(root, disk["moves"])
            if job and have_blender:
                log("Fixing links inside .blend files…")
                try:
                    remap = jobs.remap_paths(job, log, cancelled)
                except Exception as e:  # noqa: BLE001
                    remap = {"ok": False, "error": str(e)}
            ue = unreal_move(root, convert_apply.ue_payload(root, rows), log) if ue_on else None
            report = convert_apply.write_report(root, rows, disk, ue, remap)
            return {"report": report, "errors": disk["errors"] + ((ue or {}).get("errors") or [])}

        def done(res):
            self.win.refresh()
            if not isinstance(res, dict):
                return
            n = len(res["errors"])
            self.win.notices.show_notice(
                "Convert finished" + (f" with {n} problem(s)" if n else "") + ". Check it in to keep it.",
                "warn" if n else "ok", [("Open report", lambda: open_path(res["report"]), res["report"])])
            self.scan()
        self.win.jobs.run("Converting the project", work, on_done=done, quiet=True)


def _ro(text):
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    return it


class TextDialog(QDialog):
    def __init__(self, title, text, parent=None, ok=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 560)
        lay = QVBoxLayout(self)
        t = QPlainTextEdit(readOnly=True)
        t.setLineWrapMode(QPlainTextEdit.NoWrap)
        t.setPlainText(text)
        lay.addWidget(t, 1)
        bb = QDialogButtonBox((QDialogButtonBox.Ok | QDialogButtonBox.Cancel) if ok else QDialogButtonBox.Close)
        if ok:
            bb.button(QDialogButtonBox.Ok).setText(ok)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


# ---------------------------------------------------------------------------
# Check structure
# ---------------------------------------------------------------------------
class StructureDialog(QDialog):
    """Every mismatch between Explorer and Unreal; tick and Fix."""

    def __init__(self, win, intro=""):
        super().__init__(win)
        self.win, self.root = win, win.project.root
        self.issues = []
        self.setWindowTitle("Check structure")
        self.resize(980, 600)
        lay = QVBoxLayout(self)
        head = QLabel((intro + "<br>" if intro else "") +
                      f"Unreal mirrors Explorer: each asset and environment has its folder under "
                      f"<b>{ue_paths.content_root(self.root)}</b> with the same path it has on disk. This lists "
                      "everything that doesn't match. Tick what to fix; moves in Unreal keep every reference.")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.status = QLabel("Checking…")
        lay.addWidget(self.status)
        split = QSplitter(Qt.Vertical)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._show)
        self.detail = QPlainTextEdit(readOnly=True)
        self.detail.setLineWrapMode(QPlainTextEdit.NoWrap)
        split.addWidget(self.list)
        split.addWidget(self.detail)
        split.setSizes([320, 200])
        lay.addWidget(split, 1)
        bb = QHBoxLayout()
        bb.addWidget(button("Check again", self.check, tip="Read the project folder and Unreal again."))
        bb.addStretch(1)
        self.fix_btn = button("Fix ticked", self.fix, primary=True, tip="Fix the ticked problems.")
        bb.addWidget(self.fix_btn)
        bb.addWidget(button("Close", self.reject))
        lay.addLayout(bb)
        self.check()

    def check(self):
        self.status.setText("Checking the project folder and Unreal…")
        self.fix_btn.setEnabled(False)
        root = self.root

        def work(log, cancelled):
            items = scan_unreal(root, log)
            disk = convert.unsorted_files(root)
            return items, structure.check(root, items or [], disk)

        def done(res):
            if not isinstance(res, tuple):
                return
            items, self.issues = res
            if items is None:
                self.issues = [i for i in self.issues if i["code"] == "unregistered"]
                self.status.setText("Unreal is not open (or the GM's Screen bridge isn't installed), so only the "
                                    "project folder was checked. Open the project in Unreal and press Check again.")
            else:
                self.status.setText(f"{len(self.issues)} problem(s)." if self.issues else
                                    "Everything matches: Unreal mirrors Explorer.")
            self.list.clear()
            for i in self.issues:
                it = QListWidgetItem(i["title"])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if (i["moves"] or i["fixup"] or i["action"] == "update_unreal")
                                 else Qt.Unchecked)
                it.setToolTip(i["detail"])
                self.list.addItem(it)
            self.fix_btn.setEnabled(bool(self.issues))
            if self.issues:
                self.list.setCurrentRow(0)
        self.win.jobs.run("Checking structure", work, on_done=done, quiet=True)

    def _show(self, row):
        self.detail.setPlainText(self.issues[row]["detail"] if 0 <= row < len(self.issues) else "")

    def fix(self):
        chosen = [self.issues[i] for i in range(self.list.count())
                  if self.list.item(i).checkState() == Qt.Checked]
        if any(i["action"] == "convert" for i in chosen):
            ConvertDialog(self.win).exec()
            chosen = [i for i in chosen if i["action"] != "convert"]
        if not chosen:
            self.check()
            return
        root = self.root
        payload = structure.fix_payload(chosen)
        sends = [(i["entity"], p) for i in chosen if i["action"] == "update_unreal" for p in ("mesh", "anims")]

        def work(log, cancelled):
            from gms_core import publish
            out = unreal_move(root, payload, log) if (payload["moves"] or payload["fix_folders"]) else {"errors": []}
            for d, p in sends:
                if publish.record(d, p):
                    r = publish.update_unreal(root, d, p, log=log, offline=False)
                    if not r.get("ok"):
                        out.setdefault("errors", []).append(r.get("message", ""))
            return out

        def done(res):
            if isinstance(res, dict) and res.get("errors"):
                TextDialog("Some fixes didn't work", "\n".join(res["errors"]), self).exec()
            self.check()
        self.win.jobs.run("Fixing structure", work, on_done=done, success_text="Structure fixed.")


def find_uproject_choice(parent, folder):
    """The .uproject in a workspace: the only one, the one picked from several, or ""."""
    from PySide6.QtWidgets import QInputDialog
    found = convert.find_uprojects(folder)
    if len(found) == 1:
        return found[0]
    if not found:
        return ""
    labels = [os.path.relpath(p, folder) for p in found]
    pick, ok = QInputDialog.getItem(parent, "Unreal project", "This folder has several Unreal projects. Which one "
                                    "goes with the art?", labels, 0, False)
    return found[labels.index(pick)] if ok else ""
