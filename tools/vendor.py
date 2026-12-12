"""Copy the shared gms_core package into each app that ships it (run by the build and by the tests).

    python tools/vendor.py <dest>...     copies src/gms_core to <dest>/gms_core
    python tools/vendor.py --addon <out> builds the Blender add-on folder <out>/game_art_setup (add-on + gms_core
                                          + the Painter plugin, which the add-on can install into Painter)
    python tools/vendor.py --integrations <out>
                                          builds <out>/blender/game_art_setup and <out>/unreal/{init_unreal.py,
                                          gms_bridge (+ gms_core)}: what GM's Screen installs into the other apps
                                          (src/integrations is the folder the app uses when run from the repo)
    python tools/vendor.py --app <out>    a runnable GM's Screen in <out>: gm_screen.py, gmscreen, gms_core and
                                          integrations (the installers stage this)

The copies are build output (git ignores them): edit src/gms_core only.
"""
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
CORE = os.path.join(SRC, "gms_core")
ADDON = os.path.join(SRC, "blender_addon", "game_art_setup")
PAINTER_PLUGIN = os.path.join(SRC, "painter_plugin", "pipeline_bridge.py")
UE_BRIDGE = os.path.join(SRC, "unreal_bridge")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")


def copy_core(dest_parent):
    dst = os.path.join(dest_parent, "gms_core")
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(CORE, dst, ignore=IGNORE)
    return dst


def build_addon(out_parent):
    """<out_parent>/game_art_setup: a complete add-on, ready to zip or to put on sys.path."""
    dst = os.path.join(out_parent, "game_art_setup")
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(ADDON, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "gms_core", "painter_plugin"))
    copy_core(dst)
    if os.path.isfile(PAINTER_PLUGIN):
        os.makedirs(os.path.join(dst, "painter_plugin"))
        shutil.copy2(PAINTER_PLUGIN, os.path.join(dst, "painter_plugin"))
    return dst


def build_integrations(out):
    """<out>/blender/game_art_setup and <out>/unreal (init_unreal.py + gms_bridge with gms_core inside)."""
    shutil.rmtree(out, ignore_errors=True)
    build_addon(os.path.join(out, "blender"))
    ue = os.path.join(out, "unreal")
    shutil.copytree(UE_BRIDGE, ue, ignore=IGNORE)
    copy_core(os.path.join(ue, "gms_bridge"))
    return out


def build_app(out):
    """A runnable GM's Screen: <out>/gm_screen.py, gmscreen/, gms_core/, integrations/."""
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    shutil.copy2(os.path.join(SRC, "gm_screen.py"), out)
    shutil.copytree(os.path.join(SRC, "gmscreen"), os.path.join(out, "gmscreen"), ignore=IGNORE)
    copy_core(out)
    build_integrations(os.path.join(out, "integrations"))
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--addon"]:
        print(build_addon(args[1]))
    elif args[:1] == ["--integrations"]:
        print(build_integrations(args[1]))
    elif args[:1] == ["--app"]:
        print(build_app(args[1]))
    else:
        for d in args:
            print(copy_core(d))
