"""GM's Screen bridge for the Unreal Editor (installed per user into Documents/UnrealEngine/Python/gms_bridge).

    ops      everything that runs in the editor: menu actions and the functions Blender, Painter and GM's Screen
             call through remote execution (ops.remote)
    menus    Content Browser, viewport, Outliner and main-menu entries
    gms_core the shared pipeline rules (a copy made when GM's Screen is built)
"""
BRIDGE_VERSION = "2.0.0"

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
