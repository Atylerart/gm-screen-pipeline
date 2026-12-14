"""Link Asset: place pipeline assets in an environment step file (linked from their asset files)."""
import os

import bpy
from bpy.props import EnumProperty

from .common import COLL_BLOCKOUT, COLL_LOW, current_env, load_last_root, project_root
from .gms_core import model
from .gms_core.util import rel
from .scene import export_collection_name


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


def placed_collection(src, name, mesh_type):
    """(collection name, is_placeholder) to link from an asset's Blender file: its EXPORT_ collection, or the
    Blockout collection while Low is still empty (the same rule Publish uses for Unreal's placeholder)."""
    exp = export_collection_name(name, mesh_type.upper())
    with bpy.data.libraries.load(src, link=False) as (data_from, _data_to):
        colls = list(data_from.collections)
    if exp not in colls:
        exp = next((c for c in colls if c.startswith("EXPORT_")), None)
    if COLL_BLOCKOUT in colls and asset_low_empty(src):
        return COLL_BLOCKOUT, True
    return exp, False


def asset_low_empty(src):
    """True when the asset file's Low collection has no mesh (read from the file's own asset.json record)."""
    d = model.find_asset_dir(src)
    pub = (model.entity_data(d).get("publish") or {}).get("mesh") or {} if d else {}
    if pub:
        return bool(pub.get("placeholder"))
    return not os.path.isfile(src) or _low_count(src) == 0


def _low_count(src):
    try:
        with bpy.data.libraries.load(src, link=False) as (data_from, data_to):
            data_to.collections = [COLL_LOW] if COLL_LOW in data_from.collections else []
        coll = data_to.collections[0] if data_to.collections else None
        n = len([o for o in coll.all_objects if o.type == "MESH"]) if coll else 0
        if coll:
            bpy.data.collections.remove(coll)
        return n
    except Exception:  # noqa: BLE001
        return 1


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
        data = model.entity_data(self.asset)
        name = data.get("name", os.path.basename(self.asset))
        src = model.existing_work_file(self.asset, "MDL")
        if not src:
            self.report({"ERROR"}, f"{name} has no Blender file yet")
            return {"CANCELLED"}
        coll_name, placeholder = placed_collection(src, name, data.get("mesh_type", "static"))
        with bpy.data.libraries.load(src, link=True, relative=True) as (data_from, data_to):
            data_to.collections = [coll_name] if coll_name in data_from.collections else []
        if not data_to.collections or data_to.collections[0] is None:
            self.report({"ERROR"}, f"No EXPORT_ or Blockout collection in {os.path.basename(src)}")
            return {"CANCELLED"}
        inst = bpy.data.objects.new(name, None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = data_to.collections[0]
        inst.location = context.scene.cursor.location
        inst["gms_asset"] = rel(self.asset, project_root()) if project_root() else ""
        target = bpy.data.collections.get("Unique_Instances" if data.get("environment") else "Library_Instances")
        (target or context.scene.collection).objects.link(inst)
        self.report({"INFO"}, f"Linked {name} from {os.path.basename(src)}"
                    + (" (its blockout: the finished mesh isn't there yet)" if placeholder else ""))
        return {"FINISHED"}


classes = (GAS_OT_link_asset,)
