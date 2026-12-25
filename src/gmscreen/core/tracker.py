"""Notes, activity and the Dev Tracker's issues: the Store's team-tracking files (one file per item or writer).
Mixed into Store."""
import glob
import os
import re
import uuid

from gms_core import project
from gms_core.util import now_iso, os_user, read_json, write_json

from .listing import list_dir

ISSUES_DIR, NOTES_DIR = "issues", "notes"         # under .gmscreen/ (Store also uses them)


class TrackerMixin:
    # --- notes
    @staticmethod
    def _safe(key):
        return re.sub(r"[^A-Za-z0-9_.-]", "__", key)

    def notes(self, key):
        if self._notes is None:
            return self._read_note_folder(self._safe(key), list_dir) if self.read_on_demand else []
        return [dict(n) for n in self._notes.get(self._safe(key), [])]

    def add_note(self, key, text, task=""):
        t = now_iso()
        uid = self.user_id or os_user()
        stamp = re.sub(r"[^0-9]", "", t)[:14]
        path = os.path.join(self.gms, NOTES_DIR, self._safe(key), f"{stamp}_{uid}_{uuid.uuid4().hex[:6]}.json")
        note = {"entity": key, "task": task, "author": uid, "time": t, "text": text}
        self._touched()
        write_json(path, note)
        if self._notes is not None:
            self._notes.setdefault(self._safe(key), []).append(dict(note, _path=path))
        self.log("note", key, task=task, text=text[:120])
        return note

    def delete_note(self, note):
        self._touched()
        try:
            os.remove(note["_path"])
        except (OSError, KeyError):
            pass
        if self._notes is not None:
            for sub, rows in self._notes.items():
                self._notes[sub] = [n for n in rows if n.get("_path") != note.get("_path")]

    def note_counts(self):
        if self._notes is not None:
            return {sub: len(rows) for sub, rows in self._notes.items()}
        d = os.path.join(self.gms, NOTES_DIR)
        out = {}
        if os.path.isdir(d):
            for sub in os.listdir(d):
                out[sub] = len(glob.glob(os.path.join(glob.escape(d), glob.escape(sub), "*.json")))
        return out

    # --- activity
    def log(self, action, key, task="", frm="", to="", text=""):
        self._touched()
        entry = project.log_activity(self.root, action, key, task, frm, to, text, uid=self.user_id or os_user())
        if self._activity is not None:
            self._activity.insert(0, entry)

    def activity(self, limit=200, key=None):
        if self._activity is None:
            rows = self._read_activity(list_dir) if self.read_on_demand else []
        else:
            rows = self._activity
        if key is not None:
            rows = [e for e in rows if e.get("entity") == key]
        return rows[:limit]

    # --- issues (Dev Tracker)
    def issues(self):
        """Issues read now (only changed files are read again)."""
        self._issues = self._read_issues(list_dir)
        return [dict(i) for i in self._issues]

    def cached_issues(self):
        if self._issues is None:
            return self.issues() if self.read_on_demand else []
        return [dict(i) for i in self._issues]

    @staticmethod
    def _issue_num(key):
        m = re.search(r"(\d+)$", key)
        return int(m.group(1)) if m else 0

    def _issue_path(self, key):
        return os.path.join(self.gms, ISSUES_DIR, key + ".json")

    def new_issue(self, **fields):
        prefix = self.config.get("issue_prefix", "GMS")
        nums = [self._issue_num(os.path.splitext(os.path.basename(p))[0])
                for p in glob.glob(os.path.join(glob.escape(self.gms), ISSUES_DIR, "*.json"))]
        key = f"{prefix}-{(max(nums) if nums else 0) + 1}"
        t = now_iso()
        issue = {"schema": 1, "key": key, "title": "", "type": "task", "status": "backlog", "priority": "none",
                 "assignee": "", "labels": [], "milestone": "", "description": "", "assets": [], "created": t,
                 "created_by": self.user_id or os_user(), "updated": t}
        issue.update(fields)
        self._touched()
        write_json(self._issue_path(key), issue)
        self.log("create", "issue:" + key, text=issue["title"])
        return issue

    def save_issue(self, issue, changed=""):
        old = read_json(self._issue_path(issue["key"]), {}) or {}
        issue["updated"] = now_iso()
        self._touched()
        write_json(self._issue_path(issue["key"]), issue)
        if old.get("status") != issue.get("status"):
            self.log("status", "issue:" + issue["key"], frm=old.get("status", ""), to=issue["status"])
        elif changed:
            self.log("edit", "issue:" + issue["key"], text=changed)

    def delete_issue(self, key):
        self._touched()
        try:
            os.remove(self._issue_path(key))
            self.log("delete", "issue:" + key)
        except OSError:
            pass

    def milestones(self):
        """Milestones used by issues, assets and environments, and the project's list."""
        ents = [e.milestone for e in list(self.assets.values()) + list(self.envs.values()) if e.milestone]
        return sorted({i.get("milestone") for i in self.issues() if i.get("milestone")} | set(ents) |
                      set(self.config.get("milestones", [])))

    def labels(self):
        s = set(self.config.get("labels", []))
        for i in self.issues():
            s.update(i.get("labels", []))
        return sorted(s)
