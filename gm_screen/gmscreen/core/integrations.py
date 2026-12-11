"""Install / update / remove the DCC integrations that ship with GM's Screen:

  * Blender: the Game Art Setup and Shot Setup add-ons, copied into the user add-ons folder of every
    Blender 5.3+ on this PC (%APPDATA%/Blender Foundation/Blender/<ver>/scripts/addons/<module>) and enabled
    in its preferences when that is safe (Blender closed, first-run setup done). An old single-file
    Shot Setup 1.0 (scripts/addons/shot_setup.py) is renamed to shot_setup.py.bak so Blender loads the new one.
  * Substance 3D Painter: pipeline_bridge.py, copied to Documents/Adobe/Adobe Substance 3D Painter/python/startup,
    and the shared round-trip module gms_rt (roundtrip.py, pipeline_core.py, ue_import.py) to .../python/modules.
  * Unreal Editor (per user, every project): the GM's Screen bridge (menus Edit in Blender / Edit in Substance /
    Edit Level in Blender / Sync Blender Asset Library) in Documents/UnrealEngine/Python: gms_bridge/ and an
    init_unreal.py that loads it. An init_unreal.py of your own there is kept; two marked lines are added to it.

Used by the Windows installer and uninstaller, and by Settings > Integrations:

    python -m gmscreen.core.integrations install [--blender] [--painter] [--unreal] [--no-enable]
    python -m gmscreen.core.integrations uninstall
    python -m gmscreen.core.integrations status

What was written is recorded in <app data>/integrations.json, so uninstall removes only that.
Messages are plain ASCII (the installer shows them in its log).
"""
import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

from . import pipeline_core as pc
from .settings import blender_installs
from .util import (IS_MAC, IS_WIN, app_binary, app_data_dir, app_root, natural_key, no_window_flags, now_iso,
                   process_running, read_json, write_json)

ADDON_MODULE = "game_art_setup"        # also carries the Painter plugin (painter/pipeline_bridge.py)
ADDON_NAME = "Game Art Setup"
SHOT_MODULE = "shot_setup"
SHOT_NAME = "Shot Setup"
ADDONS = [(ADDON_MODULE, ADDON_NAME), (SHOT_MODULE, SHOT_NAME)]   # (module folder, bl_info name)
LEGACY_SHOT_FILE = "shot_setup.py"     # Shot Setup 1.0 was a single-file add-on
PLUGIN_FILE = "pipeline_bridge.py"
MIN_BLENDER = (5, 3)          # the add-ons' bl_info["blender"]
MANIFEST_FILE = "integrations.json"
ENABLE_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts",
                             "blender_enable_addon.py")


# ---------------------------------------------------------------------------
# What ships with this copy of GM's Screen
# ---------------------------------------------------------------------------
def bundled_addon_parent():
    """Folder that contains game_art_setup/ and shot_setup/ (app/integrations/blender in an installed copy),
    or ""."""
    d = os.path.join(app_root(), "integrations", "blender")
    return d if any(os.path.isfile(os.path.join(d, m, "__init__.py")) for m, _ in ADDONS) else ""


def bundled_addon_dir(module=ADDON_MODULE):
    parent = bundled_addon_parent()
    d = os.path.join(parent, module) if parent else ""
    return d if d and os.path.isfile(os.path.join(d, "__init__.py")) else ""


def bundled_addons():
    """[(module, name, folder)] of the add-ons that ship with this copy of GM's Screen."""
    return [(m, n, bundled_addon_dir(m)) for m, n in ADDONS if bundled_addon_dir(m)]


def bundled_plugin():
    d = bundled_addon_dir()
    p = os.path.join(d, "painter", PLUGIN_FILE) if d else ""
    return p if p and os.path.isfile(p) else ""


SHARED_FILES = ("roundtrip.py", "pipeline_core.py", "levelsync.py", "ue_import.py", "publish.py", "plastic.py")
UE_INIT = "init_unreal.py"
UE_MARK_BEGIN = "# >>> GM's Screen bridge >>>"
UE_MARK_END = "# <<< GM's Screen bridge <<<"
UE_INIT_BLOCK = (UE_MARK_BEGIN + "\ntry:\n    import gms_bridge\n    gms_bridge.startup()\nexcept Exception as _gms_e:\n"
                 "    import unreal\n    unreal.log_warning(f\"[GM's Screen] Bridge not loaded: {_gms_e}\")\n"
                 + UE_MARK_END + "\n")


def bundled_ue_bridge():
    """Folder holding init_unreal.py and gms_bridge/ (app/integrations/unreal), or ""."""
    d = os.path.join(app_root(), "integrations", "unreal")
    if os.path.isfile(os.path.join(d, "gms_bridge", "__init__.py")):
        return d
    d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ue_bridge")
    return d if os.path.isfile(os.path.join(d, "gms_bridge", "__init__.py")) else ""


def ue_python_dir():
    """Unreal's per-user Python folder (on sys.path of every project; its init_unreal.py runs at editor start)."""
    return os.path.join(pc.documents_dir(), "UnrealEngine", "Python")


def painter_modules_dir():
    return os.path.join(os.path.dirname(pc.painter_startup_dir()), "modules")


def bridge_version(d):
    m = re.search(r'BRIDGE_VERSION\s*=\s*"([^"]+)"', _read(os.path.join(d, "gms_bridge", "__init__.py")))
    return m.group(1) if m else ""


def rt_version(path):
    m = re.search(r"RT_VERSION\s*=\s*(\d+)", _read(path))
    return m.group(1) if m else ""


def install_unreal(log=print):
    src = bundled_ue_bridge()
    if not src:
        log("Unreal: no bundled Unreal bridge in this copy of GM's Screen; skipped.")
        return False
    dst_dir = ue_python_dir()
    dst = os.path.join(dst_dir, "gms_bridge")
    before = bridge_version(dst_dir) if os.path.isdir(dst) else ""
    try:
        os.makedirs(dst_dir, exist_ok=True)
        _replace_tree(os.path.join(src, "gms_bridge"), dst)
        init = os.path.join(dst_dir, UE_INIT)
        text = _read(init) if os.path.isfile(init) else ""
        if not text.strip():
            shutil.copyfile(os.path.join(src, UE_INIT), init)
        elif "gms_bridge" not in text:
            with open(init, "a", encoding="utf-8", newline="\n") as f:
                f.write(("\n" if not text.endswith("\n") else "") + UE_INIT_BLOCK)
            log(f"  Added the GM's Screen lines to your existing {init}")
    except OSError as e:
        log(f"Unreal: could not install the bridge to {dst_dir}: {e}")
        return False
    version = bridge_version(src)
    manifest = load_manifest()
    manifest.setdefault("unreal", {})[dst] = {"version": version, "installed": now_iso()}
    save_manifest(manifest)
    what = f"updated {before} -> {version}" if before else f"installed {version}"
    log(f"Unreal: GM's Screen bridge {what}\n  {dst_dir}")
    if is_running("UnrealEditor.exe"):
        log("  Unreal Editor is running: restart it to load the menus.")
    log("  Each Unreal project also needs: GM's Screen > Settings > Project > Set up Unreal project.")
    return True


def install_painter_modules(log=print):
    src_dir = bundled_addon_dir()
    if not src_dir:
        return False
    dst = os.path.join(painter_modules_dir(), "gms_rt")
    try:
        os.makedirs(dst, exist_ok=True)
        with open(os.path.join(dst, "__init__.py"), "w", encoding="utf-8") as f:
            f.write('"""GM\'s Screen round-trip helpers for the Painter pipeline plugin (installed by GM\'s Screen)."""\n')
        for n in SHARED_FILES:
            if os.path.isfile(os.path.join(src_dir, n)):
                shutil.copyfile(os.path.join(src_dir, n), os.path.join(dst, n))
    except OSError as e:
        log(f"Painter: could not copy the round-trip module to {dst}: {e}")
        return False
    manifest = load_manifest()
    manifest.setdefault("painter_modules", {})[dst] = {"version": rt_version(os.path.join(dst, "roundtrip.py")),
                                                       "installed": now_iso()}
    save_manifest(manifest)
    log(f"Painter: round-trip module installed\n  {dst}")
    return True


def _read(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def addon_version(addon_dir):
    """'1.1.2' from bl_info, read as text (no bpy needed), or ''."""
    m = re.search(r'"version"\s*:\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)',
                  _read(os.path.join(addon_dir, "__init__.py")))
    return ".".join(m.groups()) if m else ""


def plugin_version(path):
    m = re.search(r'^PLUGIN_VERSION\s*=\s*["\']([^"\']+)["\']', _read(path), re.M)
    return m.group(1) if m else ""


def is_our_addon(addon_dir):
    text = _read(os.path.join(addon_dir, "__init__.py"))
    return any(f'"name": "{name}"' in text for _, name in ADDONS)


def retire_legacy_shot_setup(addons_dir, log=print):
    """Shot Setup 1.0 was scripts/addons/shot_setup.py. Next to the new shot_setup/ folder Blender would see
    two add-ons with one name, so the old file becomes shot_setup.py.bak (only if it is ours)."""
    old = os.path.join(addons_dir, LEGACY_SHOT_FILE)
    if not os.path.isfile(old) or f'"name": "{SHOT_NAME}"' not in _read(old):
        return False
    try:
        os.replace(old, old + ".bak")
    except OSError as e:
        log(f"  could not rename the old single-file Shot Setup {old}: {e}\n"
            "  Delete it by hand, or Blender may load the old version.")
        return False
    log(f"  old single-file Shot Setup 1.0 renamed to {LEGACY_SHOT_FILE}.bak")
    return True


def is_our_plugin(path):
    text = _read(path)
    return "PLUGIN_VERSION" in text and "Pipeline bridge" in text


# ---------------------------------------------------------------------------
# Finding Blender
# ---------------------------------------------------------------------------
def blender_config_root():
    if IS_WIN:
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Blender Foundation", "Blender")
    if IS_MAC:
        return os.path.expanduser("~/Library/Application Support/Blender")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "blender")


def parse_version(text):
    m = re.match(r"^(\d+)\.(\d+)$", text.strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def config_versions():
    """{(5, 3): '<config root>/5.3', ...} for Blender versions that have a user folder on this PC."""
    found = {}
    for d in glob.glob(os.path.join(blender_config_root(), "*")):
        v = parse_version(os.path.basename(d))
        if v and os.path.isdir(d):
            found[v] = d
    return found


def exe_version(exe, timeout=60):
    """(major, minor) from 'blender --version', or None."""
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=timeout,
                           creationflags=no_window_flags(), errors="replace", stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"Blender\s+(\d+)\.(\d+)", r.stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def blender_exes(extra=()):
    """{(major, minor): exe} for every Blender we can find: the usual install folders plus GM's Screen's
    Blender setting. Newest install wins when two have the same version."""
    seen, out = set(), {}
    cands = list(blender_installs()) + [app_binary(e) for e in extra if e]
    for exe in sorted(cands, key=natural_key):
        if os.path.basename(exe).lower() == "blender-launcher.exe":   # GUI stub; blender.exe prints the version
            exe = os.path.join(os.path.dirname(exe), "blender.exe")
        key = os.path.normcase(os.path.abspath(exe))
        if key in seen or not os.path.isfile(exe):
            continue
        seen.add(key)
        v = exe_version(exe)
        if v:
            out[v] = exe
    return out


def is_running(image):
    """True if a program with this Windows image name runs (Windows: tasklist, macOS: pgrep; False elsewhere)."""
    return process_running(image)


def _vtext(v):
    return f"{v[0]}.{v[1]}"


# ---------------------------------------------------------------------------
# Manifest of what we wrote
# ---------------------------------------------------------------------------
def manifest_path():
    return os.path.join(app_data_dir(), MANIFEST_FILE)


def load_manifest():
    data = read_json(manifest_path(), {}) or {}
    data.setdefault("blender", {})
    data.setdefault("painter", {})
    return data


def save_manifest(data):
    if any(data.get(k) for k in ("blender", "painter", "unreal", "painter_modules")):
        write_json(manifest_path(), data)
    elif os.path.isfile(manifest_path()):
        os.remove(manifest_path())


# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
def _replace_tree(src, dst):
    """Copy src over dst so no stale files from an older version stay behind."""
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    tmp = dst + ".gms_new"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=ignore, copy_function=shutil.copyfile)
    if os.path.isdir(dst):
        old = dst + ".gms_old"
        shutil.rmtree(old, ignore_errors=True)
        os.replace(dst, old)
        os.replace(tmp, dst)
        shutil.rmtree(old, ignore_errors=True)
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(tmp, dst)


def enable_addons(exe, modules, log=print, timeout=300):
    """Enable the add-ons in that Blender's preferences (background Blender, saves userpref.blend only when
    something changed). Returns {module: 'enabled' | 'already-enabled' | 'failed'}."""
    cmd = [exe, "-b", "-noaudio", "--python-exit-code", "1", "--python", ENABLE_SCRIPT, "--"] + list(modules)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=no_window_flags(),
                           errors="replace", stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"    could not run Blender: {e}")
        return {m: "failed" for m in modules}
    found = dict(re.findall(r"^GMS_ADDON (\S+) (\S+)", r.stdout or "", re.M))
    states = {m: found.get(m, "failed") for m in modules}
    if "failed" in states.values():
        tail = "\n".join(((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-12:])
        log(f"    Blender exited with code {r.returncode}:\n{tail}")
    return states


def install_blender(log=print, enable=True, settings_exe=""):
    """Copy the bundled add-ons into every Blender 5.3+ user folder and enable them. Returns True if no errors."""
    addons = bundled_addons()
    if not addons:
        log("Blender: no bundled add-ons in this copy of GM's Screen; skipped.")
        return False
    names = " and ".join(n for _, n, _ in addons)
    exes = {v: e for v, e in blender_exes([settings_exe]).items() if v >= MIN_BLENDER}
    targets = {v: d for v, d in config_versions().items() if v >= MIN_BLENDER}
    for v in exes:
        targets.setdefault(v, os.path.join(blender_config_root(), _vtext(v)))
    if not targets:
        log(f"Blender: no Blender {_vtext(MIN_BLENDER)} or newer found on this computer; add-ons not installed.\n"
            "  Install Blender, then use GM's Screen > Settings > Integrations > Install / update.")
        return True
    running = enable and is_running("blender.exe")
    manifest = load_manifest()
    ok = True
    for v in sorted(targets):
        cfg = targets[v]
        addons_dir = os.path.join(cfg, "scripts", "addons")
        copied = []
        for module, name, src in addons:
            dst = os.path.join(addons_dir, module)
            version = addon_version(src)
            before = addon_version(dst) if os.path.isdir(dst) else ""
            try:
                _replace_tree(src, dst)
            except OSError as e:
                log(f"Blender {_vtext(v)}: could not copy {name} to {dst}: {e}")
                ok = False
                continue
            manifest["blender"][dst] = {"module": module, "version": version, "blender": _vtext(v),
                                        "installed": now_iso()}
            what = f"updated {before} -> {version}" if before else f"installed {version}"
            log(f"Blender {_vtext(v)}: {name} {what}\n  {dst}")
            if module == SHOT_MODULE:
                retire_legacy_shot_setup(addons_dir, log)
            copied.append((module, name))
        if not enable or not copied:
            continue
        listed = " and ".join(f"'{n}'" for _, n in copied)
        exe = exes.get(v)
        if not exe:
            log(f"  Blender {_vtext(v)} program not found: enable {listed} in Edit > Preferences > Add-ons.")
        elif running:
            log("  Blender is running: preferences left alone. Restart Blender to load the new add-on files\n"
                f"  (if {listed} is not enabled yet, enable it in Edit > Preferences > Add-ons).")
        elif not os.path.isfile(os.path.join(cfg, "config", "userpref.blend")):
            log(f"  Blender {_vtext(v)} has not been started yet: after its first-run screen, enable\n"
                f"  {listed} in Edit > Preferences > Add-ons (GM's Screen jobs load them either way).")
        else:
            states = enable_addons(exe, [m for m, _ in copied], log)
            for module, name in copied:
                state = states.get(module, "failed")
                if state == "enabled":
                    log(f"  {name}: enabled in Blender's preferences")
                elif state == "already-enabled":
                    log(f"  {name}: already enabled in Blender's preferences")
                else:
                    log(f"  {name}: could not enable it automatically: enable '{name}' in Edit > Preferences > "
                        "Add-ons.")
                    ok = False
    save_manifest(manifest)
    if ok:
        log(f"Blender: {names} done.")
    return ok


def install_painter(log=print):
    src = bundled_plugin()
    if not src:
        log("Painter: no bundled Painter plugin in this copy of GM's Screen; skipped.")
        return False
    dst = os.path.join(pc.painter_startup_dir(), PLUGIN_FILE)
    before = plugin_version(dst) if os.path.isfile(dst) else ""
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    except OSError as e:
        log(f"Painter: could not copy the plugin to {dst}: {e}")
        return False
    version = plugin_version(src)
    manifest = load_manifest()
    manifest["painter"][dst] = {"version": version, "installed": now_iso()}
    save_manifest(manifest)
    what = f"updated {before} -> {version}" if before else f"installed {version}"
    log(f"Painter: pipeline plugin {what}\n  {dst}")
    install_painter_modules(log)
    if is_running("Adobe Substance 3D Painter.exe"):
        log("  Painter is running: restart it to load the plugin.")
    return True


# ---------------------------------------------------------------------------
# Uninstall / status
# ---------------------------------------------------------------------------
def uninstall(log=print):
    manifest = load_manifest()
    ok = True
    for dst in list(manifest["blender"]):
        if os.path.isdir(dst) and is_our_addon(dst):
            try:
                shutil.rmtree(dst)
                log(f"Blender: removed {dst}")
            except OSError as e:
                log(f"Blender: could not remove {dst}: {e}")
                ok = False
                continue
        manifest["blender"].pop(dst, None)
    for dst in list(manifest["painter"]):
        if os.path.isfile(dst) and is_our_plugin(dst):
            try:
                os.remove(dst)
                log(f"Painter: removed {dst}")
            except OSError as e:
                log(f"Painter: could not remove {dst}: {e}")
                ok = False
                continue
        manifest["painter"].pop(dst, None)
    for key in ("unreal", "painter_modules"):
        for dst in list(manifest.get(key, {})):
            if os.path.isdir(dst):
                try:
                    shutil.rmtree(dst)
                    log(f"Removed {dst}")
                except OSError as e:
                    log(f"Could not remove {dst}: {e}")
                    ok = False
                    continue
            manifest[key].pop(dst, None)
            if key == "unreal":
                init = os.path.join(os.path.dirname(dst), UE_INIT)
                text = _read(init) if os.path.isfile(init) else ""
                if UE_MARK_BEGIN in text:
                    text = re.sub(re.escape(UE_MARK_BEGIN) + r".*?" + re.escape(UE_MARK_END) + r"\n?", "", text,
                                  flags=re.S)
                    with open(init, "w", encoding="utf-8", newline="\n") as f:
                        f.write(text)
                elif "gms_bridge.startup()" in text:
                    os.remove(init)
    save_manifest(manifest)
    return ok


def status():
    """Rows for the Settings dialog: (what, installed version or '', bundled version or '')."""
    rows = []
    bundled = {m: addon_version(d) for m, _, d in bundled_addons()}
    for v, cfg in sorted(config_versions().items()):
        if v < MIN_BLENDER:
            continue
        for module, name in ADDONS:
            dst = os.path.join(cfg, "scripts", "addons", module)
            have = addon_version(dst) if os.path.isdir(dst) else ""
            if not have and module == SHOT_MODULE and os.path.isfile(os.path.join(cfg, "scripts", "addons",
                                                                                  LEGACY_SHOT_FILE)):
                have = "1.0 (single file)"
            rows.append((f"Blender {_vtext(v)}: {name}", have, bundled.get(module, "")))
    dst = os.path.join(pc.painter_startup_dir(), PLUGIN_FILE)
    plugin = plugin_version(bundled_plugin()) if bundled_plugin() else ""
    rows.append(("Painter plugin", plugin_version(dst) if os.path.isfile(dst) else "", plugin))
    src = bundled_ue_bridge()
    have = bridge_version(ue_python_dir()) if os.path.isdir(os.path.join(ue_python_dir(), "gms_bridge")) else ""
    rows.append(("Unreal Editor menus (all projects)", have, bridge_version(src) if src else ""))
    return rows


# ---------------------------------------------------------------------------
# Command line (installer)
# ---------------------------------------------------------------------------
def _settings_blender():
    data = read_json(os.path.join(app_data_dir(), "settings.json"), {}) or {}
    return data.get("blender_exe", "")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gmscreen.core.integrations")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install")
    i.add_argument("--blender", action="store_true")
    i.add_argument("--painter", action="store_true")
    i.add_argument("--unreal", action="store_true")
    i.add_argument("--no-enable", action="store_true", help="copy the add-on but leave Blender's preferences alone")
    sub.add_parser("uninstall")
    sub.add_parser("status")
    args = ap.parse_args(argv)

    def log(msg):
        print(msg, flush=True)

    if args.cmd == "install":
        ok = True
        if args.blender:
            ok = install_blender(log, enable=not args.no_enable, settings_exe=_settings_blender()) and ok
        if args.painter:
            ok = install_painter(log) and ok
        if args.unreal:
            ok = install_unreal(log) and ok
        return 0 if ok else 1
    if args.cmd == "uninstall":
        return 0 if uninstall(log) else 1
    for what, have, bundled in status():
        log(f"{what}: {have or 'not installed'} (bundled {bundled or '-'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
