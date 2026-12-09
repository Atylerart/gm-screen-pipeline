"""Run by GM's Screen (installer / Settings > Integrations) in a background Blender:

    blender -b -noaudio --python-exit-code 1 --python blender_enable_addon.py -- game_art_setup shot_setup

Enables the given add-ons (default: game_art_setup) in the user preferences, and saves the preferences only
when one of them was not enabled yet.
Never use --factory-startup with this script: saving would replace the user's preferences with defaults.
Prints one line per add-on: "GMS_ADDON <module> enabled | already-enabled | failed".
"""
import sys

import bpy  # first: addon_utils is importable once bpy is (Blender as a Python module)
import addon_utils

names = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
changed = False
for name in names or ["game_art_setup"]:
    if name in bpy.context.preferences.addons:
        print(f"GMS_ADDON {name} already-enabled", flush=True)
        continue
    try:
        addon_utils.enable(name, default_set=True, persistent=True)
    except Exception as e:  # report, and go on with the next add-on
        print(f"GMS_ADDON_ERROR {name}: {e}", flush=True)
    if name in bpy.context.preferences.addons:
        changed = True
        print(f"GMS_ADDON {name} enabled", flush=True)
    else:
        print(f"GMS_ADDON {name} failed", flush=True)
if changed:
    bpy.ops.wm.save_userpref()
