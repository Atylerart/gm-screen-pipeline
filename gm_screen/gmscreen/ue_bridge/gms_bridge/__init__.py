"""GM's Screen bridge for the Unreal Editor (per-user install, Documents/UnrealEngine/Python/gms_bridge).

Holds copies of pipeline_core.py, roundtrip.py, levelsync.py and ue_import.py (owned by GM's Screen)."""
BRIDGE_VERSION = "1.0.0"

_started = False


def startup():
    global _started
    if _started:
        return
    import unreal
    from . import menus
    menus.register()
    _started = True
    unreal.log(f"[GM's Screen] Bridge {BRIDGE_VERSION} loaded")
