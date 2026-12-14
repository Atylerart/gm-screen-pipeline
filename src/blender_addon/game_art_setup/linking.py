"""Link Asset: place pipeline assets in an environment step file (linked from their asset files)."""
import os

import bpy
from bpy.props import EnumProperty

from .common import current_env, current_task, load_last_root, project_root, step_collection_name
from .gms_core import model, publish
from .gms_core.util import rel


# ---------------------------------------------------------------------------
# Link Asset (layouts)
# ---------------------------------------------------------------------------
def library_asset_items(self, context):
    root = project_root() or load_last_root()
    if not root:
        return [("", "(no project)", "")]
    env_dir, _ = current_env()
    items = []
    for d in model.iter_assets(root):
        data = model.entity_data(d)
        if not model.category(data.get("category", ""))[4]:
            continue
        if data.get("environment") and (not env_dir or data["environment"] != os.path.basename(env_dir)):
            continue
        label = f"{data.get('category', '?')} / {data.get('name', os.path.basename(d))}"
        items.append((d, label, d))
    return sorted(items, key=lambda i: i[1].lower()) or [("", "(no mesh assets found)", "")]


def link_entry(asset_dir):
    """Link the asset's library entry (the collection named after it in its model file: its blockout while Unreal
    has the placeholder, then the published mesh). (collection, placeholder). An asset file that has no entry yet
    gets one first (background Blender). Raises ValueError with a message."""
    data = model.entity_data(asset_dir)
    name = model.library_entry_name(asset_dir, data)
    src = model.existing_work_file(asset_dir, "MDL")
    if not src:
        raise ValueError(f"{model.entity_name(asset_dir, data)} has no Blender file yet")
    for c in bpy.data.collections:
        if c.library is not None and c.name == name and \
                os.path.normcase(os.path.normpath(bpy.path.abspath(c.library.filepath))) == os.path.normcase(src):
            return c, bool((data.get("library") or {}).get("placeholder"))
    for attempt in range(2):
        with bpy.data.libraries.load(src, link=True, relative=True) as (data_from, data_to):
            data_to.collections = [name] if name in data_from.collections else []
        if data_to.collections and data_to.collections[0] is not None:
            data = model.entity_data(asset_dir)
            return data_to.collections[0], bool((data.get("library") or {}).get("placeholder"))
        root = project_root()
        if attempt or not root or not publish.update_library(root, asset_dir):
            break
    raise ValueError(f"{os.path.basename(src)} has no asset library entry: open it and save it once")


def step_collection(context):
    """The open environment step file's own collection (Blockout, Layout, ...), else the scene's top collection."""
    name = step_collection_name(current_task())
    top = context.scene.collection
    return next((c for c in top.children if c.name == name and c.library is None and c.override_library is None),
                top)


def place_asset(context, asset_dir, location, target=None):
    """Link an asset's library entry from its Blender file and place it as an instance at location (in target, else
    this step's collection). Returns (instance object, is_placeholder). Raises ValueError with a message."""
    coll, placeholder = link_entry(asset_dir)
    inst = bpy.data.objects.new(coll.name, None)
    inst.instance_type = "COLLECTION"
    inst.instance_collection = coll
    inst.location = location
    inst["gms_asset"] = rel(asset_dir, project_root()) if project_root() else ""
    (target or step_collection(context)).objects.link(inst)
    return inst, placeholder


class GAS_OT_link_asset(bpy.types.Operator):
    """Place an asset at the 3D cursor, linked from its Blender file (its blockout while the finished mesh isn't
    there yet). Linked = it updates when the asset file changes"""
    bl_idname = "gameart.link_asset"
    bl_label = "Link Asset"
    bl_property = "asset"

    asset: EnumProperty(name="Asset", items=library_asset_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.asset:
            return {"CANCELLED"}
        try:
            inst, placeholder = place_asset(context, self.asset, context.scene.cursor.location.copy())
        except ValueError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        src = model.existing_work_file(self.asset, "MDL")
        self.report({"INFO"}, f"Linked {inst.name} from {os.path.basename(src)}"
                    + (" (its blockout: the finished mesh isn't there yet)" if placeholder else ""))
        return {"FINISHED"}


classes = (GAS_OT_link_asset,)
