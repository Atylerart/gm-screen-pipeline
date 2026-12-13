"""Game Art Setup: the Blender side of GM's Screen (game projects, Unreal Engine 5).

New assets and environments, one work file per task, Substance Painter round trip, Publish, Live update UE,
Sync Level with Unreal, and the project's Blender asset library. Folder and naming rules come from gms_core (shared
with GM's Screen, the Unreal bridge and the Painter plugin; copied into this add-on when it is built).

Modules:
    common     the open file's project / asset / task, messages, threads
    scene      collections, units, exporter, reference images, materials
    export     Unreal FBX exports (mesh, one file per action)
    assets     New Asset / New Environment, task files, Link Asset, status
    painter    Send to Painter, materials from Painter's textures, live textures
    publish    the Publish button; publish <-> work file links for Live update UE
    roundtrip  Live update UE switch, Send to Unreal Now, send on save
    server     command port for Unreal and GM's Screen; Bring into Library
    levelsync_ops, library   Sync Level, the asset library
    jobs       background Blender jobs (GM's Screen)
    panels     the Pipeline sidebar tab and preferences
"""
bl_info = {
    "name": "Game Art Setup",
    "author": "GM's Screen",
    "version": (2, 0, 0),
    "blender": (5, 3, 0),
    "location": "View3D > Sidebar > Pipeline",
    "description": "Game assets and environments for Unreal Engine 5: task files, Substance Painter, Publish, "
                   "Live update UE, level and asset library sync",
    "category": "Pipeline",
}

_MODULES = ("assets", "export", "painter", "publish", "roundtrip", "server", "levelsync_ops", "library", "panels")


def _modules():
    import importlib
    return [importlib.import_module(f".{m}", __package__) for m in _MODULES]


def _safe_std():
    """Blender started without a console (by another program, detached) can have unusable stdout / stderr: every
    print() then raises OSError [Errno 22], including the one at the start of Blender's own FBX export. Point them
    at the null device when they don't work."""
    import os
    import sys
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        try:
            stream.write("")
            stream.flush()
        except (AttributeError, OSError, ValueError):
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def register():
    _safe_std()
    import bpy
    for mod in _modules():
        for c in getattr(mod, "classes", ()):
            bpy.utils.register_class(c)
        if hasattr(mod, "register"):
            mod.register()


def unregister():
    import bpy
    for mod in reversed(_modules()):
        if hasattr(mod, "unregister"):
            mod.unregister()
        for c in reversed(getattr(mod, "classes", ())):
            bpy.utils.unregister_class(c)
