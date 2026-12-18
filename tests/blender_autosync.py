"""Sync Level run by itself (after Unreal started) shows its messages as popups: a timer has nowhere to show an
operator report. Run by test_blender.py with the built add-on folder as the last argument."""
import sys

import bpy

sys.path.insert(0, sys.argv[-1])
import game_art_setup as gas  # noqa: E402

gas.register()
from game_art_setup import levelsync_ops as L  # noqa: E402

msgs = []
L.notify = lambda t, icon="INFO", **k: msgs.append((icon, t))
L.prepare_sync = lambda ctx, prefer, create=False: ("error", "Sync: No answer from Unreal")
assert bpy.ops.gameart.level_sync("INVOKE_DEFAULT", auto=True) == {"CANCELLED"}
assert msgs == [("ERROR", "Sync: No answer from Unreal")], msgs
with L.ui_ctx():
    pass
print("AUTOSYNC OK")
