"""gms_core: the pipeline rules shared by GM's Screen, the Blender add-on, the Unreal bridge and the Painter plugin.

Pure Python, standard library only (no bpy, unreal, Qt or substance_painter imports), so every app can load it.
There is one copy in the repository (src/gms_core). The build copies it into each app:
    GM's Screen          app/gms_core
    Blender add-on       game_art_setup/gms_core
    Unreal bridge        gms_bridge/gms_core
    Painter plugin       python/modules/gms_core
Inside the package every import is relative, so the copies never mix.

Modules
    util        json files, times, per-user folders, starting programs
    layout      folder and file names of a project (.gmscreen/layout.json)
    project     project root, project.json, users, settings shared with the apps
    model       categories, tasks, statuses, asset / environment folders and json
    ue_paths    where assets and levels live in Unreal
    unreal      talking to Unreal (remote execution, command-line editor)
    blender     talking to Blender (local command port, background jobs)
    painter     talking to Substance 3D Painter / Designer
    publish     the Publish button: export, validate, write Publish/<TASK>, update Unreal
    live        Live update UE (work files in your Unreal) and switching back to the publish
    levelsync   Blender layout <-> Unreal level diff and merge
    ue_import   the script that imports meshes / textures / animations inside Unreal
"""

CORE_VERSION = 5
