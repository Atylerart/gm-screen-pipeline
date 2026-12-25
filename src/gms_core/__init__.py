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
    apps        talking to Blender (command port, background jobs), Painter / Designer, GM's Screen
    publish     the Publish button: export into the asset's Export folder, import into Unreal, status dots
    images      2D / UI assets: the Images folder, Unreal texture names, export
    convert     adopt an existing project into the layout;  structure: Unreal vs Explorer mismatches
    levelsync   Blender layout <-> Unreal level diff and merge
    relayout    Settings > Folder Layout: plan and apply folder renames
    ue_import   the script that imports meshes / textures / animations inside Unreal
"""
