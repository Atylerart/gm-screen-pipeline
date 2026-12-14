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
    _after_start(_import_pending)


def _after_start(fn, delay=8.0):
    """Run fn once the editor has finished starting (a few seconds after the first frames)."""
    import time
    import unreal
    state = {"t0": time.time()}

    def tick(_dt):
        if time.time() - state["t0"] < delay:
            return
        unreal.unregister_slate_post_tick_callback(state["handle"])
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            unreal.log_warning(f"[GM's Screen] {e}")
    state["handle"] = unreal.register_slate_post_tick_callback(tick)


def run_here(code):
    """Run pipeline import code in this editor and return its result dict (what it prints after the result tag)."""
    import contextlib
    import io
    from .gms_core import unreal as ue
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(code, "gms_import", "exec"), {"__name__": "__gms_import__"})
    return ue.parse_result(out.getvalue().splitlines()) or {"ok": False, "error": "no result"}


def _import_pending():
    """Publishes this Unreal didn't get while it was closed or failed: import them now."""
    import unreal
    from .common import project_root
    from .gms_core import publish
    root = project_root(quiet=True)
    if not root or not publish.pending_imports(root):
        return
    n = publish.import_pending(root, log=lambda m: unreal.log(f"[GM's Screen] {m}"), run_code=run_here)
    if n:
        unreal.log(f"[GM's Screen] Imported {n} publish(es) that Unreal hadn't got yet")
