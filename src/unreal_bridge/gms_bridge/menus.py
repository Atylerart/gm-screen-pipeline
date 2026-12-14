"""Editor menus (ToolMenus). Content Browser asset menus are per class: ContentBrowser.AssetContextMenu.<Class>."""
import unreal

from . import edit as ops

OWNER = "GMScreenBridge"
SECTION = "GMScreen"
_entries = []          # keep the Python entry objects alive


@unreal.uclass()
class GmsMenuEntry(unreal.ToolMenuEntryScript):
    action = unreal.uproperty(str)

    @unreal.ufunction(override=True)
    def execute(self, context):
        run(str(self.action))


ACTIONS = {
    "asset_blender": lambda: ops.from_content_browser(ops.edit_in_blender, "mesh"),
    "asset_rig": lambda: ops.from_content_browser(ops.edit_in_blender, "rig"),
    "asset_substance": lambda: ops.from_content_browser(ops.edit_in_substance),
    "actor_blender": lambda: ops.edit_in_blender("mesh"),
    "actor_substance": ops.edit_in_substance,
    "level_blender": ops.edit_level_in_blender,
    "library_sync": ops.sync_asset_library,
    "asset_show": lambda: ops.from_content_browser(ops.show_in_gmscreen),
    "actor_show": ops.show_in_gmscreen,
}


def run(action):
    try:
        ACTIONS[action]()
    except Exception as e:  # shown, never raised into the editor
        import traceback
        unreal.log_error(f"[GM's Screen] {action} failed: {e}\n{traceback.format_exc()}")
        ops.message(f"{action} failed: {e}")


def _add(menu_name, name, label, tooltip, action, section=SECTION, section_label="GM's Screen"):
    menus = unreal.ToolMenus.get()
    menu = menus.extend_menu(menu_name)
    if menu is None:
        return
    try:
        menu.add_section(section, section_label)
    except Exception:
        pass
    e = GmsMenuEntry()
    e.set_editor_property("action", action)
    e.init_entry(OWNER, menu_name, section, name, label, tooltip)
    menu.add_menu_entry_object(e)
    _entries.append(e)


def register():
    menus = unreal.ToolMenus.get()
    for cls in ("StaticMesh", "SkeletalMesh", "AnimSequence"):
        _add(f"ContentBrowser.AssetContextMenu.{cls}", "GmsEditInBlender", "Edit in Blender",
             "Open this asset's work file in Blender (copies it into the GM's Screen library first if needed)",
             "asset_blender")
    _add("ContentBrowser.AssetContextMenu.SkeletalMesh", "GmsEditRigInBlender", "Edit Rig in Blender",
         "Open this skeletal mesh's RIG file in Blender", "asset_rig")
    for cls in ("StaticMesh", "SkeletalMesh", "MaterialInstanceConstant", "Material", "Texture2D"):
        _add(f"ContentBrowser.AssetContextMenu.{cls}", "GmsEditInSubstance", "Edit in Substance",
             "Open the Substance Painter project (Designer for Material assets); creates it if there is none",
             "asset_substance")
    for cls in ("StaticMesh", "SkeletalMesh", "AnimSequence", "MaterialInstanceConstant", "Texture2D"):
        _add(f"ContentBrowser.AssetContextMenu.{cls}", "GmsShowInGMScreen", "Show in GM's Screen",
             "Select this asset in GM's Screen (status, tasks, notes, activity). Starts GM's Screen if it is closed",
             "asset_show")
    for menu_name in ("LevelEditor.ActorContextMenu", "LevelEditor.LevelEditorSceneOutliner.ContextMenu"):
        _add(menu_name, "GmsActorShow", "Show in GM's Screen",
             "Select the selected actor's asset in GM's Screen (or the level's environment if it has none)",
             "actor_show")
        _add(menu_name, "GmsActorEditInBlender", "Edit in Blender",
             "One mesh actor: edit its asset. Several actors or other actors: edit the level in Blender",
             "actor_blender")
        _add(menu_name, "GmsActorEditInSubstance", "Edit in Substance", "Texture the selected actor's mesh",
             "actor_substance")
        _add(menu_name, "GmsLevelInBlender", "Edit Level in Blender",
             "Sync this level with its Blender layout file and open it in Blender", "level_blender")
    main = menus.extend_menu("LevelEditor.MainMenu")
    try:
        main.add_sub_menu(OWNER, "", "GMScreen", "GM's Screen", "GM's Screen round trip")
    except Exception:
        pass
    sub = "LevelEditor.MainMenu.GMScreen"
    try:
        menus.register_menu(sub, "", unreal.MultiBoxType.MENU, False)
    except Exception:
        pass
    _add(sub, "GmsMainLevel", "Edit Level in Blender", "Sync this level with Blender and open it there",
         "level_blender", "Level", "Level")
    _add(sub, "GmsMainActor", "Edit Selected in Blender", "Edit the selected actor's asset in Blender",
         "actor_blender", "Level", "Level")
    _add(sub, "GmsMainSubstance", "Edit Selected in Substance", "Texture the selected actor's mesh",
         "actor_substance", "Level", "Level")
    _add(sub, "GmsLibrary", "Sync Blender Asset Library",
         "Mirror the Content Browser (meshes and Blueprints) into the project's Blender asset library",
         "library_sync", "Library", "Library")
    menus.refresh_all_widgets()
