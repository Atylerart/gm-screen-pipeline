"""Copy the shared, app-neutral modules that GM's Screen owns into the add-ons and the Unreal bridge.

    python tools/sync_shared.py [--check]

pipeline_core.py -> Game Art Setup, Shot Setup, Unreal bridge
roundtrip.py, levelsync.py, ue_import.py, publish.py, plastic.py -> Game Art Setup (also feeds Painter's gms_rt),
Unreal bridge
"""
import filecmp
import os
import shutil
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # gm_screen/
BLENDER = os.path.join(os.path.dirname(HERE), "blender")
CORE = os.path.join(HERE, "gmscreen", "core")
SRC = {"pipeline_core.py": os.path.join(CORE, "pipeline_core.py"),
       "roundtrip.py": os.path.join(CORE, "roundtrip.py"),
       "levelsync.py": os.path.join(CORE, "levelsync.py"),
       "ue_import.py": os.path.join(HERE, "gmscreen", "scripts", "ue_import.py"),
       "publish.py": os.path.join(CORE, "publish.py"),
       "plastic.py": os.path.join(CORE, "plastic.py")}
DEST = {os.path.join(BLENDER, "game_art_setup"): list(SRC),
        os.path.join(BLENDER, "shot_setup"): ["pipeline_core.py"],   # VFX: no publishing
        os.path.join(HERE, "gmscreen", "ue_bridge", "gms_bridge"): list(SRC)}


def main():
    check = "--check" in sys.argv
    bad = 0
    for d, names in DEST.items():
        for n in names:
            dst = os.path.join(d, n)
            same = os.path.isfile(dst) and filecmp.cmp(SRC[n], dst, shallow=False)
            if same:
                continue
            if check:
                print(f"DIFFERS: {dst}")
                bad += 1
            else:
                shutil.copyfile(SRC[n], dst)
                print(f"updated {dst}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
