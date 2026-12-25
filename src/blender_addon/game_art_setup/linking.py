"""Link Asset: place pipeline assets in an environment step file (linked from their asset files)."""
import os

import bpy
from bpy.props import EnumProperty

from .common import current_env, current_task, load_last_root, log, project_root, step_collection_name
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


def _abs(lib):
    return os.path.normcase(os.path.normpath(bpy.path.abspath(lib.filepath)))


def _is_placeholder(asset_dir, data=None):
    rec = publish.record(asset_dir, "mesh", data)
    return not rec or bool(rec.get("placeholder"))


def _linked_entry(name, src):
    for c in bpy.data.collections:
        if c.library is not None and c.name == name and _abs(c.library) == os.path.normcase(os.path.normpath(src)):
            return c
    return None


def link_entry(asset_dir):
    """Link the asset's library entry from its library file (the model file: its blockout while Unreal has the
    placeholder, or the bare mesh; the Texturing file: the mesh with its materials). (collection, placeholder). A
    file that has no entry yet gets one first (background Blender). Raises ValueError with a message."""
    data = model.entity_data(asset_dir)
    name = model.library_entry_name(asset_dir, data)
    if not model.existing_work_file(asset_dir, "MDL"):
        raise ValueError(f"{model.entity_name(asset_dir, data)} has no Blender file yet")
    src = publish.library_file(asset_dir, data)
    have = _linked_entry(name, src)
    if have is not None:
        return have, _is_placeholder(asset_dir, data)
    for attempt in range(2):
        with bpy.data.libraries.load(src, link=True, relative=True) as (data_from, data_to):
            data_to.collections = [name] if name in data_from.collections else []
        if data_to.collections and data_to.collections[0] is not None:
            return data_to.collections[0], _is_placeholder(asset_dir)
        root = project_root()
        if attempt or not root or not publish.update_library(root, asset_dir):
            break
    raise ValueError(f"{os.path.basename(src)} has no asset library entry: open it and save it once")


def _static_entry_name(asset_dir, data):
    """The entry's name before the asset changed to skeletal (SM_<Asset>), or ""."""
    if not model.is_skeletal(data) or not model.prefixed(data) or not data.get("changed_to_skeletal"):
        return ""
    return model.engine_asset_name(model.entity_name(asset_dir, data), "STATIC")


def refresh_entries():
    """Placed assets whose entry is linked from the asset's other work file (the model file, before the textured
    entry moved to the Texturing file), or under its name before the asset changed to skeletal, are switched to the
    library file's entry. Returns how many."""
    n = 0
    for c in [c for c in bpy.data.collections if c.library is not None and c.override_library is None]:
        path = _abs(c.library)
        asset_dir, tasks = model.file_tasks(path)
        if tasks not in (["MDL"], ["TEX"]) or model.entity_kind(asset_dir) != "asset":
            continue
        data = model.entity_data(asset_dir)
        want = model.library_entry_name(asset_dir, data)
        if c.name not in (want, _static_entry_name(asset_dir, data)):
            continue
        src = publish.library_file(asset_dir, data)
        if (os.path.normcase(os.path.normpath(src)) == path and c.name == want) or not os.path.isfile(src):
            continue
        try:
            new, _p = link_entry(asset_dir)
        except ValueError as e:
            log(str(e))
            continue
        c.user_remap(new)
        n += 1
        log(f"{new.name}: now linked from {os.path.basename(src)}")
    return n


@bpy.app.handlers.persistent
def on_load_post(*_a):
    """Environment step files pick up entries that moved to the Texturing file."""
    if bpy.app.background or not bpy.data.filepath or not model.file_tasks(bpy.data.filepath)[1]:
        return
    if model.entity_kind(model.file_tasks(bpy.data.filepath)[0]) != "environment":
        return
    try:
        refresh_entries()
    except Exception as e:  # noqa: BLE001
        log(f"Placed assets not refreshed: {e}")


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
        src = publish.library_file(self.asset)
        self.report({"INFO"}, f"Linked {inst.name} from {os.path.basename(src)}"
                    + (" (its blockout: the finished mesh isn't there yet)" if placeholder else ""))
        return {"FINISHED"}


classes = (GAS_OT_link_asset,)


def register():
    bpy.app.handlers.load_post.append(on_load_post)


def unregister():
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
