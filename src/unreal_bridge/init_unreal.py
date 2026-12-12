# GM's Screen Unreal bridge (installed per user by GM's Screen into Documents/UnrealEngine/Python).
# Unreal runs every init_unreal.py on its Python path at editor start. This adds the GM's Screen menus:
# Edit in Blender, Edit in Substance, Edit Level in Blender, Sync Blender Asset Library.
try:
    import gms_bridge
    gms_bridge.startup()
except Exception as _e:  # never break the editor start
    import unreal
    unreal.log_warning(f"[GM's Screen] Bridge not loaded: {_e}")
