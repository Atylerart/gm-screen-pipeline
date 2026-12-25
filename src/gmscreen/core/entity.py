"""One asset or environment in memory (its asset.json / environment.json, task files and publish state)."""
import os

from gms_core import concept, images, layout, model, publish
from gms_core.util import read_json, rel

from .listing import Listing, file_stamp, list_dir

BLANK_THUMB_BYTES = 2048      # a task picture this small is one flat colour (nothing was in view): not shown


# ---------------------------------------------------------------------------
# Entity: an asset or an environment
# ---------------------------------------------------------------------------

def blank_thumb(stamp):
    """True for a task picture of nothing (one flat colour compresses to a tiny file)."""
    return bool(stamp) and stamp[1] < BLANK_THUMB_BYTES

class Entity:
    def __init__(self, root, folder, data, kind, mtime=None):
        self.root = root
        self.dir = folder
        self.data = data
        self.type = kind                       # "asset" | "environment"
        self.key = rel(folder, root)           # e.g. Props/Prop/Crate
        self.name = data.get("name") or os.path.basename(folder)
        self.json_path = os.path.join(folder, model.ASSET_JSON if kind == "asset" else model.ENV_JSON)
        if mtime is None:
            st = file_stamp(self.json_path)
            mtime = st[0] if st else 0
        self.mtime = mtime
        self.scanned = False                   # True: the file lists come from scan_files()
        self._work = {}                        # task -> work file path (existing only)
        self._files = {}                       # path -> (mtime, size)
        self._custom_thumb = None
        self._task_thumbs = None               # task -> (png path, (mtime, size)): pictures Blender made on save
        self._ref_image = None
        self._images = None                    # a 2D / UI asset's images (paths)
        self._tex_sets = None
        self._thumbs = None
        self._pub = None                       # part -> publish status ("" -> the whole asset)

    def reload_json(self):
        data = read_json(self.json_path)
        if isinstance(data, dict):
            self.data = data
            self.name = data.get("name") or os.path.basename(self.dir)
            self._thumbs = None
            self._pub = None
        return self

    def mark_new(self):
        self.scanned = True
        self._tex_sets = {}
        self._images = []
        self._thumbs = None
        self._pub = {}

    # --- fields
    @property
    def category(self):
        return self.data.get("category", "") if self.type == "asset" else "Environment"

    @property
    def environment(self):
        return self.data.get("environment", "") if self.type == "asset" else self.name

    @property
    def mesh_type(self):
        return self.data.get("mesh_type", "static")

    @property
    def description(self):
        return self.data.get("description", "")

    @property
    def tags(self):
        return self.data.get("tags", [])

    @property
    def priority(self):
        """low | medium | high | urgent, or "" (none)."""
        return self.data.get("priority", "")

    @property
    def milestone(self):
        return self.data.get("milestone", "")

    @property
    def updated(self):
        return self.data.get("updated", "")

    def tasks(self):
        """Ordered [(task_id, dict)]: the pipeline's tasks only (a task the pipeline no longer has, such as the
        old Painting task in an asset.json made before it was removed, is not shown)."""
        t = self.data.get("tasks", {})
        known = model.ENV_ALL_TASKS if self.type == "environment" else model.ASSET_TASKS
        if self.type == "environment" and "CONCEPT" not in t:      # made before environments had Concept
            t = dict(t, CONCEPT=model.new_task_entry())
        order = [k for k in known if k in t]
        return [(k, t[k]) for k in order]

    def task(self, task_id):
        return dict(self.tasks()).get(task_id)

    def status(self):
        return model.rollup_status([t.get("status", "not_started") for k, t in self.tasks()
                                    if k in self.data.get("tasks", {})])

    def assignees(self):
        return sorted({t.get("assignee") for _, t in self.tasks() if t.get("assignee")})

    def has_model(self):
        return self.type == "asset" and model.category(self.category)[4]

    def type_label(self):
        return "Environment" if self.type != "asset" else model.category(self.category)[1]

    def task_label(self, task_id):
        if self.type == "environment":
            return model.env_task(task_id)[1]
        return model.TASK_LABELS.get(task_id, task_id)

    def task_code(self, task_id):
        if self.type == "environment":
            return model.env_task(task_id)[2]
        return model.TASK_CODES.get(task_id, task_id)

    def task_app(self, task_id):
        """blender | painter | unreal | files. Environment tasks are "blender" (each also opens its sublevel)."""
        return model.TASK_APPS.get(task_id, "blender")

    def publish_status(self, task_id=""):
        """none | placeholder | current | changed for a task's part (task_id) or the whole asset ("" for
        environments and Unreal tasks). Read on the scan thread (it may hash the source file)."""
        if self.type != "asset" and task_id != "CONCEPT":
            return ""
        if self._pub is None:
            self._read_publish()
        return self._pub.get(task_id or "", "")

    def publish_tip(self, task_id):
        if task_id == "CONCEPT":
            st = self.publish_status("CONCEPT")
            n = len(concept.paintings(self.dir))
            return {"changed": "A painting was saved after its last publish. Publish writes its flattened image "
                               "into the Ref folder.",
                    "none": f"{n} painting{'s' if n != 1 else ''}, none published yet. Publish writes the flattened "
                            "images into the Ref folder.",
                    "current": "Every painting's flattened image in the Ref folder is up to date."}.get(st, "")
        if self.type != "asset" or not publish.part_of(task_id):
            return ""
        if task_id == "IMAGES" and self.publish_status(task_id) == "changed":
            return "An image was added, saved or taken out since the last publish. Publish updates the Unreal textures."
        return publish.task_tip(self.dir, task_id, self.data, state=self.publish_status(task_id))

    def _read_publish(self):
        """Each task's own state (see publish.task_state), and the asset's: the tasks' combined."""
        pub = {}
        if self.type == "asset":
            for t, _ in self.tasks():
                st = publish.task_state(self.dir, t, self.data)
                if st:
                    pub[t] = st
            pub[""] = publish.combine(list(pub.values()))
        elif any(t == "CONCEPT" for t, _ in self.tasks()):
            pub["CONCEPT"] = publish.task_state(self.dir, "CONCEPT", self.data)
        self._pub = pub

    # --- files
    def work_file(self, task_id):
        """The task's work file if it exists, else ""."""
        if self.scanned:
            return self._work.get(task_id, "")
        return model.existing_work_file(self.dir, task_id)

    def designer_graph(self):
        return model.latest_sbs(self.dir) if self.type == "asset" else ""

    def file_info(self, path):
        info = self._files.get(path)
        if info is None and not self.scanned:
            info = file_stamp(path)
        return info

    def images(self):
        """A 2D / UI asset's images (paths, in name order)."""
        if self.task("IMAGES") is None:
            return []
        return images.images(self.dir) if self._images is None else self._images

    def texture_sets(self):
        """{set: {map: path}}: this person's Painter exports."""
        if self._tex_sets is None:
            return model.texture_sets(self.dir) if self.type == "asset" else {}
        return self._tex_sets

    def _first_ref_image(self):
        if self.scanned:
            return self._ref_image
        ref = model.ref_dir(self.dir)
        if os.path.isdir(ref):
            for f in sorted(os.listdir(ref)):
                if f.lower().endswith(model.IMAGE_EXT) and not f.lower().endswith(".exr"):
                    path = os.path.join(ref, f)
                    return path, file_stamp(path)
        return None

    def missing_task_thumb(self):
        """(task, .blend work file) of the latest task that has a .blend, when that task needs a picture: none yet or
        a blank one, else None. (Saving in Blender and every Publish make the picture again.)"""
        thumbs = self._task_thumb_files()
        for k, _t in reversed(self.tasks()):
            f = self.work_file(k)
            if f and f.lower().endswith(".blend"):
                t = thumbs.get(k)
                return (k, f) if not t or blank_thumb(t[1]) else None
        return None

    def _task_thumb_files(self):
        if self.scanned and self._task_thumbs is not None:
            return self._task_thumbs
        out = {}
        for k, _t in self.tasks():
            p = model.task_thumb(self.dir, k)
            st = file_stamp(p)
            if st:
                out[k] = (p, st)
        return out

    def _custom(self):
        if self.scanned:
            return self._custom_thumb
        t = os.path.join(self.dir, model.THUMBNAIL_FILE)
        st = file_stamp(t)
        return (t, st) if st else None

    def _src(self, kind, path):
        st = self.file_info(path)
        return (kind, path, st) if st else None

    def thumbnail_sources(self):
        """Candidate images, best first, as (kind, path, (mtime, size)): thumbnail.png, the work file's preview,
        the BC texture, a 2D / UI asset's images, the first reference image."""
        if self._thumbs is not None:
            return self._thumbs
        out = []
        c = self._custom()
        if c:
            out.append(("image",) + c)
        # The latest task first: its picture (made by Blender on save), else the preview inside its .blend. So a
        # textured asset shows its Texturing file, and an environment its latest step.
        latest = [k for k, _t in reversed(self.tasks())]
        thumbs = self._task_thumb_files()
        for task in latest:
            if task in thumbs and not blank_thumb(thumbs[task][1]):
                out.append(("image",) + thumbs[task])
                break
        for task in latest:
            f = self.work_file(task)
            if f and f.lower().endswith(".blend"):
                out.append(self._src("blend", f))
                break
        for s in self.texture_sets().values():
            if "BC" in s:
                out.append(self._src("image", s["BC"]))
                break
        out += [self._src("image", p) for p in self.images()]
        r = self._first_ref_image()
        if r and r[1]:
            out.append(("image",) + r)
        out = [x for x in out if x]
        if self.scanned:
            self._thumbs = out
        return out

    def scan_files(self, lister=list_dir, entries=None):
        """Work files, textures, refs and the thumbnail, one listing per folder (scan thread)."""
        entries = entries if entries is not None else (lister(self.dir) or Listing())
        self._work, self._files = {}, {}
        lay = layout.for_path(self.dir)
        t = entries.file(model.THUMBNAIL_FILE)
        self._custom_thumb = (os.path.join(self.dir, t.name), (t.mtime, t.size)) if t else None
        listed = {}
        self._task_thumbs = {}

        def sub(*names):
            path, ents = self.dir, entries
            for n in names:
                if n in (".", ""):                     # a file directly in the entity folder (<Asset>.blend)
                    continue
                en = ents.folder(n) if ents else None
                if en is None:
                    return os.path.join(self.dir, *names), None
                path = os.path.join(path, en.name)
                if path not in listed:
                    listed[path] = lister(path)
                ents = listed[path]
            return path, ents

        def files(folder, ents, test):
            out = []
            for en in (ents or {}).values():
                if not en.is_dir and test(en.name):
                    p = os.path.join(folder, en.name)
                    self._files[p] = (en.mtime, en.size)
                    out.append((en.name, p))
            return out

        tasks = model.ENV_TASK_IDS if self.type == "environment" else model.ASSET_TASKS
        for task in tasks:
            target = model.work_file(self.dir, task)
            if not target:
                continue
            folder, ents = sub(*rel(os.path.dirname(target), self.dir).split("/"))
            hit = ents.file(os.path.basename(target)) if ents else None
            if hit:
                p = os.path.join(folder, hit.name)
                self._files[p] = (hit.mtime, hit.size)
                self._work[task] = p
        if self.type == "asset":
            efolder, eents = sub(layout.LOCAL_DIR, layout.TEXTURES_SUBDIR) if entries.folder(layout.LOCAL_DIR) \
                else (None, None)
            sets = {}
            for name, p in sorted(files(efolder, eents, lambda n: bool(model.TEX_FILE_RE.match(n)))):
                m = model.TEX_FILE_RE.match(name)
                sets.setdefault(m.group("set"), {})[m.group("map").upper()] = p
            self._tex_sets = sets
        else:
            self._tex_sets = {}
        self._images = []
        if entries.folder(layout.IMAGES_DIR):
            ifolder, ients = sub(layout.IMAGES_DIR)
            self._images = [p for _n, p in sorted(files(ifolder, ients, images.is_image), key=lambda x: x[0].lower())]
        rfolder, rents = sub(lay.ref)
        refs = sorted(files(rfolder, rents, lambda n: n.lower().endswith(model.IMAGE_EXT)
                            and not n.lower().endswith(".exr")))
        self._ref_image = (refs[0][1], self._files[refs[0][1]]) if refs else None
        if entries.folder(layout.PIPELINE_DIR):
            tfolder, tents = sub(layout.PIPELINE_DIR, model.TASK_THUMBS_DIR)
            for name, p in files(tfolder, tents, lambda n: n.lower().endswith(".png")):
                self._task_thumbs[os.path.splitext(name)[0].upper()] = (p, self._files[p])
        self._read_publish()
        self.scanned = True
        self._thumbs = None
        self.thumbnail_sources()
        return self
