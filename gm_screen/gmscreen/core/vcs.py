"""Version control providers for a project: which one the project uses, whether this PC is connected, and how to
connect a project folder to a repository. Plastic (Unity Version Control) is the only provider for now; add more
by appending to PROVIDERS (same methods as PlasticProvider).

The choice is stored in .gmscreen/project.json as "vcs" ("plastic", or "none" for no version control). A project
folder that is already in a Plastic workspace counts as Plastic even without the key.
"""
import os
import re

from . import plastic

NONE = "none"
IGNORE_RULES = ["**/.local", "*.tmp", "**/Publish/.gms_*", "**/TEX/.pipeline"]


class PlasticProvider:
    id = "plastic"
    name = "Plastic (Unity Version Control)"
    description = ("Shares the project with the team, locks files so two people never edit the same one, keeps "
                   "every version, and publishes on check-in.")
    install_url = "https://unity.com/products/plastic-scm"

    # -------------------------------------------------------------- state
    def available(self):
        return plastic.available()

    def signed_in(self):
        return bool(plastic.whoami()) if self.available() else False

    def workspace(self, root):
        return plastic.workspace_root(root)

    def connected(self, root):
        return bool(self.workspace(root)) and self.available()

    # -------------------------------------------------------------- repositories
    def default_server(self):
        """The server the Plastic client is set up for (e.g. myorg@cloud or host:8087), or ""."""
        try:
            out = plastic._ok(["repo", "ls", "--format={repserver}"], timeout=60)
        except plastic.PlasticError:
            return ""
        return next((ln.strip() for ln in out.splitlines() if ln.strip()), "")

    def servers(self, remembered=()):
        """Every server/organization this PC knows: the ones you used before (first), the client's connection
        profiles (cm profile list) and the client's default server. Old organizations show up too; remove them
        in Plastic (Preferences > Connection profiles) or with remove_profile()."""
        out = [s for s in remembered if s]
        try:
            txt = plastic._ok(["profile", "list", "--format={server}"], timeout=30)
            out += [ln.strip() for ln in txt.splitlines() if ln.strip()]
        except plastic.PlasticError:
            pass
        d = self.default_server()
        if d:
            out.append(d)
        seen, res = set(), []
        for s in out:
            if s.lower() not in seen:
                seen.add(s.lower())
                res.append(s)
        return res

    def profiles(self):
        """[(index, name, server, user)] of the client's connection profiles."""
        try:
            txt = plastic._ok(["profile", "list", "--format={index}#~#{name}#~#{server}#~#{user}"], timeout=30)
        except plastic.PlasticError:
            return []
        return [tuple(ln.split("#~#")) for ln in txt.splitlines() if ln.count("#~#") == 3]

    def remove_profile(self, name):
        plastic._ok(["profile", "delete", f"--name={name}"], timeout=30)

    def sign_in(self, server):
        """(ok, user, error, repos) for one server/organization. `cm whoami` only asks the client's default server, so
        the real test is listing that server's repositories; the user name comes from its connection profile."""
        user = next((u for _i, _n, s, u in self.profiles() if s.lower() == (server or "").lower() and u), "")
        try:
            repos = self.list_repos(server)
        except plastic.PlasticError as e:
            return False, user, str(e), []
        return True, user or plastic.whoami(), "", repos

    def open_client(self):
        """Start the Plastic / Unity Version Control desktop app (to sign in). Returns False if not found."""
        import subprocess
        import sys
        cm = plastic.cm_path()
        cands = []
        if cm:
            d = os.path.dirname(cm)
            cands += [os.path.join(d, n) for n in ("unityvcs.exe", "plastic.exe", "plasticx.exe")]
        cands += [r"C:\Program Files\Unity Version Control\client\unityvcs.exe",
                  r"C:\Program Files\PlasticSCM5\client\plastic.exe"]
        for c in cands:
            if os.path.isfile(c):
                subprocess.Popen([c])
                return True
        if sys.platform == "darwin":
            for app in ("/Applications/Unity Version Control.app", "/Applications/PlasticSCM.app"):
                if os.path.isdir(app):
                    subprocess.Popen(["open", app])
                    return True
        return False

    def list_repos(self, server=""):
        """[repo spec "name@server"] on server (the client's default server when empty)."""
        args = ["repo", "ls"] + ([server] if server else []) + ["--format={repname}@{repserver}"]
        out = plastic._ok(args, timeout=60)
        return sorted({ln.strip() for ln in out.splitlines() if "@" in ln.strip()}, key=str.lower)

    def create_repo(self, server, name):
        """Create a repository; returns its spec."""
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_\-. ]*$", name or ""):
            raise plastic.PlasticError("Repository names use letters, digits, spaces, '-', '_' and '.'.")
        plastic._ok(["repo", "mk"] + ([server] if server else []) + [name], timeout=120)
        return f"{name}@{server}" if server else name

    def repo_has_content(self, spec):
        """True / False, or None when it can't be told (then ask)."""
        try:
            out = plastic._ok(["find", "changeset", "on", "repository", f"'{spec}'", "--format={changesetid}",
                               "--nototal"], timeout=60)
        except plastic.PlasticError:
            return None
        ids = [ln.strip() for ln in out.splitlines() if ln.strip().isdigit()]
        return any(i != "0" for i in ids)

    # -------------------------------------------------------------- workspaces
    def list_workspaces(self):
        """[(name, path)] of this PC's Plastic workspaces."""
        try:
            out = plastic._ok(["wk", "ls", "--format={wkname}#~#{path}"], timeout=30)
        except plastic.PlasticError:
            return []
        return [tuple(ln.strip().split("#~#", 1)) for ln in out.splitlines() if "#~#" in ln]

    @staticmethod
    def default_workspace_name(root):
        return re.sub(r"[^A-Za-z0-9_\-]", "_", os.path.basename(os.path.normpath(root))) or "project"

    def move_into(self, root, ws_path, log=print, check_in=True):
        """Move the project folder into an existing workspace (<ws>/<project folder name>) and check it in.
        Returns the new project root."""
        import shutil
        dst = os.path.join(ws_path, os.path.basename(os.path.normpath(root)))
        if os.path.exists(dst):
            raise plastic.PlasticError(f"{dst} already exists in that workspace.")
        log(f"Moving {root} -> {dst}…")
        shutil.move(root, dst)
        plastic._ws_cache.clear()
        added = plastic.ensure_ignore_rules(dst, IGNORE_RULES)
        if added:
            log("Ignore rules added: " + ", ".join(added))
        if check_in:
            log("Checking in the project…")
            cs = plastic.checkin([dst] + [os.path.join(ws_path, plastic.IGNORE_FILE)],
                                 "GM's Screen: first check-in of the project")
            log(f"Checked in (changeset {cs})." if cs else "Nothing to check in.")
        return dst

    # -------------------------------------------------------------- connect
    def connect(self, root, spec, log=print, check_in=True, ws_name=""):
        """Make the project folder a workspace of repository `spec`, add the ignore rules, and (check_in) add and
        check in the project's files. Returns a message."""
        if self.workspace(root):
            raise plastic.PlasticError(f"This folder is already in a Plastic workspace ({self.workspace(root)}).")
        base = re.sub(r"[^A-Za-z0-9_\-]", "_", ws_name.strip()) if ws_name.strip() else \
            self.default_workspace_name(root)
        last = ""
        for n in range(0, 20):
            name = base if n == 0 else f"{base}_{n + 1}"
            log(f"Creating Plastic workspace '{name}' for {root} ({spec})…")
            rc, out, err = plastic.run(["wk", "mk", name, root, spec], timeout=120)
            if rc == 0:
                break
            last = (err or out).strip()
            if "exist" not in last.lower():
                raise plastic.PlasticError(last or "cm workspace create failed")
        else:
            raise plastic.PlasticError(last or "cm workspace create failed")
        plastic._ws_cache.clear()
        added = plastic.ensure_ignore_rules(root, IGNORE_RULES)
        if added:
            log("Ignore rules added: " + ", ".join(added))
        if not check_in:
            return "Connected. Nothing was checked in yet."
        log("Adding the project's files…")
        files = [os.path.join(root, f) for f in os.listdir(root) if f != ".plastic"]
        cs = plastic.checkin(files, "GM's Screen: first check-in of the project")
        return f"Connected and checked in (changeset {cs})." if cs else "Connected. There was nothing to check in."


PROVIDERS = [PlasticProvider()]


def provider(pid):
    return next((p for p in PROVIDERS if p.id == pid), None)


def chosen(project):
    """The project's provider id, "none", or "" (not chosen yet). A Plastic workspace counts as chosen."""
    v = (project.config.get("vcs") or "") if project is not None else ""
    if v:
        return v
    for p in PROVIDERS:
        if p.connected(project.root):
            return p.id
    return ""


def set_choice(project, pid):
    project.config["vcs"] = pid
    project.save_config()
