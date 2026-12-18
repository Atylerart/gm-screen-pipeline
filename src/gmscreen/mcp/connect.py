"""Connect to Claude: add GM's Screen's MCP server to Claude Desktop and Claude Code on this PC (or take it out
again), so any Claude chat or Claude Code session can work in GM's Screen projects.

  Claude Desktop  "mcpServers" in claude_desktop_config.json:
                    Windows  %APPDATA%\\Claude, and the Microsoft Store / MSIX copy under
                             %LOCALAPPDATA%\\Packages\\Claude_*\\LocalCache\\Roaming\\Claude
                    macOS    ~/Library/Application Support/Claude
                  Claude Desktop reads it when it starts: restart it after connecting.
  Claude Code     user scope (every folder): `claude mcp add-json --scope user` when the claude command is found,
                  else "mcpServers" in ~/.claude.json; and the gm-screen skill (what GM's Screen is, the pipeline's
                  rules, how to use the tools) in ~/.claude/skills/gm-screen/SKILL.md.
The MCP server also sends the same skill text to every client as its instructions. Skills in a claude.ai account
(Claude Desktop chats, the website, the phone apps) can only be added by the person, in Claude's settings.

The server entry is {"command": <python / app>, "args": [..., "--mcp"]} from server_command(): the Python that
runs this GM's Screen, so it always matches the installed version.
"""
import glob
import json
import os
import shutil
import subprocess
import sys

from gms_core.util import IS_MAC, IS_WIN, no_window_flags

from . import SERVER_NAME

CONFIG_FILE = "claude_desktop_config.json"
SKILL_NAME = "gm-screen"


def app_root():
    """Folder with gm_screen.py (app/ when installed, src/ or .dev/app when run from the repository)."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def server_command():
    """(command, args) that starts this GM's Screen's MCP server."""
    script = os.path.join(app_root(), "gm_screen.py")
    exe = sys.executable or ""
    base = os.path.basename(exe).lower()
    if IS_WIN:
        # From source: the venv's python.exe (never pythonw.exe: Claude talks to the server over stdin / stdout).
        # Installed: sys.executable is GMScreen.exe (a window program); python.exe is next to it.
        if base == "python.exe":
            return exe, [script, "--mcp"]
        for cand in (os.path.join(sys.prefix, "python.exe"), os.path.join(os.path.dirname(exe), "python.exe")):
            if os.path.isfile(cand):
                return cand, [script, "--mcp"]
        return exe, [script, "--mcp"]
    if base.startswith("python"):
        return exe, [script, "--mcp"]
    return exe, ["--mcp"]          # the macOS app's launcher (GMScreen.app/Contents/MacOS/GMScreen) runs gm_screen.py


def server_entry():
    cmd, args = server_command()
    return {"command": cmd, "args": args}


# ---------------------------------------------------------------------------
# Claude Desktop
# ---------------------------------------------------------------------------
def desktop_dirs():
    """Claude Desktop settings folders on this PC (existing ones; else the usual one)."""
    if IS_WIN:
        roaming = os.environ.get("APPDATA") or os.path.expanduser(r"~\AppData\Roaming")
        local = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
        cands = [os.path.join(roaming, "Claude")] + sorted(
            glob.glob(os.path.join(glob.escape(local), "Packages", "Claude_*", "LocalCache", "Roaming", "Claude")))
        main = cands[0]
    elif IS_MAC:
        main = os.path.expanduser("~/Library/Application Support/Claude")
        cands = [main]
    else:
        main = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "Claude")
        cands = [main]
    found = [d for d in cands if os.path.isdir(d)]
    return found or [main]


def _read_config(path):
    """The json in path ({} when missing or empty). Raises ValueError when it isn't valid json."""
    if not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8-sig") as f:
        text = f.read()
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a json object")
    return data


def _write_config(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".gmscreen.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _set_server(path, entry):
    """Add (entry) or remove (None) our server in a config file with "mcpServers". Returns a message."""
    try:
        data = _read_config(path)
    except (OSError, ValueError) as e:
        return False, f"could not read {path} ({e}); left it unchanged"
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    if entry is None:
        if SERVER_NAME not in servers:
            return True, f"not in {path}"
        servers.pop(SERVER_NAME)
    else:
        if servers.get(SERVER_NAME) == entry:
            return True, f"already in {path}"
        servers[SERVER_NAME] = entry
    data["mcpServers"] = servers
    try:
        _write_config(path, data)
    except OSError as e:
        return False, f"could not write {path} ({e})"
    return True, ("removed from " if entry is None else "added to ") + path


def connect_desktop(log=print, entry=None):
    ok = True
    for d in desktop_dirs():
        good, msg = _set_server(os.path.join(d, CONFIG_FILE), entry or server_entry())
        log(f"Claude Desktop: {msg}")
        ok = ok and good
    return ok


def disconnect_desktop(log=print):
    ok = True
    for d in desktop_dirs():
        path = os.path.join(d, CONFIG_FILE)
        if os.path.isfile(path):
            good, msg = _set_server(path, None)
            log(f"Claude Desktop: {msg}")
            ok = ok and good
    return ok


def desktop_connected():
    """[config files that have our server]."""
    out = []
    for d in desktop_dirs():
        path = os.path.join(d, CONFIG_FILE)
        try:
            if SERVER_NAME in (_read_config(path).get("mcpServers") or {}):
                out.append(path)
        except (OSError, ValueError):
            pass
    return out


# ---------------------------------------------------------------------------
# Claude Code
# ---------------------------------------------------------------------------
def code_config():
    return os.path.join(os.path.expanduser("~"), ".claude.json")


def claude_cli():
    exe = shutil.which("claude")
    if not exe and IS_WIN:
        for cand in (os.path.expanduser(r"~\.local\bin\claude.exe"),
                     os.path.join(os.environ.get("APPDATA", ""), "npm", "claude.cmd")):
            if os.path.isfile(cand):
                return cand
    if not exe and not IS_WIN:
        cand = os.path.expanduser("~/.local/bin/claude")
        exe = cand if os.path.isfile(cand) else None
    return exe or ""


def _cli(args, timeout=60):
    try:
        p = subprocess.run([claude_cli()] + args, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, creationflags=no_window_flags())
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return p.returncode, (p.stdout + p.stderr).strip()


def skill_source():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill", SKILL_NAME, "SKILL.md")


def skill_dest():
    return os.path.join(os.path.expanduser("~"), ".claude", "skills", SKILL_NAME, "SKILL.md")


def install_skill(log=print):
    """The gm-screen skill for Claude Code (every folder). Replaced on every connect: it ships with GM's Screen."""
    src, dst = skill_source(), skill_dest()
    if not os.path.isfile(src):
        log("Claude Code skill: not in this copy of GM's Screen (skipped)")
        return True
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    except OSError as e:
        log(f"Claude Code skill: could not write {dst} ({e})")
        return False
    log(f"Claude Code skill: {dst}")
    return True


def remove_skill(log=print):
    d = os.path.dirname(skill_dest())
    if os.path.isdir(d):
        try:
            shutil.rmtree(d)
            log(f"Claude Code skill: removed {d}")
        except OSError as e:
            log(f"Claude Code skill: could not remove {d} ({e})")
            return False
    return True


def connect_code(log=print, entry=None):
    entry = entry or server_entry()
    if claude_cli():
        _cli(["mcp", "remove", SERVER_NAME, "--scope", "user"])
        rc, out = _cli(["mcp", "add-json", SERVER_NAME, json.dumps(entry), "--scope", "user"])
        if rc == 0:
            log("Claude Code: added (user scope, every folder)")
            return True
        log(f"Claude Code: 'claude mcp add-json' failed ({out[-300:]}); writing {code_config()} instead")
    elif not os.path.isfile(code_config()):
        log("Claude Code: not found on this PC (skipped)")
        return True
    good, msg = _set_server(code_config(), entry)
    log(f"Claude Code: {msg}")
    return good


def disconnect_code(log=print):
    if claude_cli():
        rc, out = _cli(["mcp", "remove", SERVER_NAME, "--scope", "user"])
        log("Claude Code: removed" if rc == 0 else "Claude Code: not connected")
    if os.path.isfile(code_config()) and code_connected():
        good, msg = _set_server(code_config(), None)
        log(f"Claude Code: {msg}")
        return good
    return True


def code_connected():
    try:
        return SERVER_NAME in (_read_config(code_config()).get("mcpServers") or {})
    except (OSError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Both
# ---------------------------------------------------------------------------
def connect(log=print):
    """Add GM's Screen to Claude Desktop and Claude Code. True when nothing failed."""
    entry = server_entry()
    log(f"GM's Screen for Claude: {entry['command']} {' '.join(entry['args'])}")
    ok = connect_desktop(log, entry)
    ok = connect_code(log, entry) and ok
    ok = install_skill(log) and ok
    log("Restart Claude Desktop (quit it from the tray / menu bar) to load GM's Screen. Claude Code picks it up "
        "in new sessions.")
    return ok


def disconnect(log=print):
    ok = disconnect_desktop(log)
    ok = remove_skill(log) and ok
    return disconnect_code(log) and ok


def status_rows():
    """[(what, state)] for Settings > Integrations."""
    d = desktop_connected()
    return [("Claude Desktop: GM's Screen tools", "connected" if d else ""),
            ("Claude Code: GM's Screen tools", "connected" if code_connected() else ""),
            ("Claude Code: gm-screen skill", "connected" if os.path.isfile(skill_dest()) else "")]
