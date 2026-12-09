"""VFX project model: shots -> effects -> tasks, read from the folders plus shot.json / effect.json.

Existing shots need no json: a shot is a folder named like a shot code, an effect is a folder in it with CG or
Comp inside. A task without a stored status counts as In Progress when it has a work file, else Not Started.

scan_shot() reads everything the views show (work file versions, thumbnails, the Source folder, the media
signature) with one listing per folder and no file contents except shot.json / effect.json. GM's Screen runs it on
its scan thread, because shared and cloud drives (Google Drive, network shares) answer slowly; the views then only
read memory. Objects that were not scanned (scripts, tests) read the disk on demand instead.
Nothing here writes; Project does the writes through pipeline_core.
"""
import os
import re
from datetime import date

from . import pipeline_core as pc
from .util import Listing, list_dir, read_json, read_json_entry

IMAGE_THUMB_EXT = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".tga")
TASK_THUMB_FILE = "thumbnail.png"
EFFECT_MARKERS = (pc.EFFECT_JSON, "CG", "Comp")
NOT_EFFECTS = {pc.SOURCE_DIR.lower(), pc.PLACEHOLDER_EFFECT.lower()}


def parse_due(text):
    try:
        return date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


def file_stamp(path):
    """(mtime, size) of a file or folder, or None. Only for objects that were not scanned."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime, (0 if os.path.isdir(path) else st.st_size)


def _json_dict(data):
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# Rules applied to folder listings (same results as the pipeline_core functions named in each docstring)
# ---------------------------------------------------------------------------
def shot_folders(root, entries):
    """Names of the shot folders in the root listing: named like a shot code, or holding a shot.json
    (pipeline_core.is_shot_dir)."""
    out = []
    for name in sorted(entries or {}, key=str.lower):
        en = entries[name]
        if not en.is_dir or name.startswith("."):
            continue
        if pc.SHOT_DIR_RE.match(name) or os.path.isfile(os.path.join(root, name, pc.SHOT_JSON)):
            out.append(name)
    return out


def effect_candidates(entries):
    """Folders in a shot folder that may be effects (pipeline_core.is_effect_dir before looking inside)."""
    return [entries[n] for n in sorted(entries or {}, key=str.lower)
            if entries[n].is_dir and not n.startswith(".") and n.lower() not in NOT_EFFECTS]


def is_effect_listing(entries):
    """An effect folder has CG, Comp or effect.json inside."""
    return bool(entries) and any(entries.find(x) is not None for x in EFFECT_MARKERS)


def refs_from(source_dir, entries):
    """Newest ref movie per plate: {plate: path} (pipeline_core.find_refs)."""
    best = {}
    for en in (entries or {}).values():
        m = pc.REF_RE.match(en.name)
        if m and not en.is_dir:
            plate, ver = m["plate"].lower(), int(m["ver"])
            if plate not in best or ver > best[plate][0]:
                best[plate] = (ver, os.path.join(source_dir, en.name))
    return {k: v[1] for k, v in best.items()}


def track_dirs_from(source_dir, entries):
    """Newest track folder per plate: {plate: path} (pipeline_core.find_track_dirs)."""
    best = {}
    for en in (entries or {}).values():
        m = pc.TRACK_DIR_RE.match(en.name)
        if m and en.is_dir:
            plate, ver = m["plate"].lower(), int(m["ver"])
            if plate not in best or ver > best[plate][0]:
                best[plate] = (ver, os.path.join(source_dir, en.name))
    return {k: v[1] for k, v in best.items()}


def work_files(task_id, dirs):
    """[(version, mtime, path, size)] oldest first: the task's .blend / .nk files in its folder and its Output
    folder; files without _vNNN count as version 0 (pipeline_core.shot_versions). dirs: [(folder, listing)]."""
    ext = "." + pc.shot_task_ext(task_id)
    out = []
    for folder, entries in dirs:
        for en in (entries or {}).values():
            if not en.is_dir and en.name.lower().endswith(ext) and not en.name.startswith("."):
                m = pc.SHOT_VERSION_RE.search(en.name)
                out.append((int(m.group(1)) if m else 0, en.mtime, os.path.join(folder, en.name), en.size))
    out.sort()
    return out


def task_thumbs_from(folder, entries, out_dir, out_entries, latest):
    """Task thumbnail sources, best first: thumbnail.png in the task folder, the newest render in Output (image or
    movie), the latest work file's preview (.blend). Each is (kind, path, (mtime, size))."""
    out = []
    t = entries.file(TASK_THUMB_FILE) if entries else None
    if t:
        out.append(("image", os.path.join(folder, t.name), (t.mtime, t.size)))
    newest = None
    for en in (out_entries or {}).values():
        if not en.is_dir and en.name.lower().endswith(IMAGE_THUMB_EXT + pc.MOVIE_EXT) and \
                (newest is None or en.mtime > newest.mtime):
            newest = en
    if newest:
        kind = "movie" if newest.name.lower().endswith(pc.MOVIE_EXT) else "image"
        out.append((kind, os.path.join(out_dir, newest.name), (newest.mtime, newest.size)))
    if latest and latest[2].lower().endswith(".blend"):
        out.append(("blend", latest[2], (latest[1], latest[3])))
    return out


# ---------------------------------------------------------------------------
# Effect
# ---------------------------------------------------------------------------
class Effect:
    type = "effect"

    def __init__(self, shot, name, data=None):
        self.shot = shot
        self.name = name
        self.root = shot.root
        self.dir = os.path.join(shot.dir, name)
        self.key = f"{shot.code}/{name}"
        self.json_path = os.path.join(self.dir, pc.EFFECT_JSON)
        self.data = _json_dict(read_json(self.json_path) if data is None else data)
        self.has_json = bool(self.data)
        self.scanned = False         # True: the file lists below come from scan_effect(); no disk reads
        self.has_delivery = False
        self._versions = {}          # task -> [(version, path)] oldest first
        self._files = {}             # work file -> (mtime, size)
        self._task_thumbs = {}       # task -> [(kind, path, stamp)]
        self._thumbs = None

    def mark_new(self):
        """Folders just created by GM's Screen: no files yet (no need to look)."""
        self.scanned = True
        self.has_delivery = True
        for tid in pc.SHOT_TASK_IDS:
            self._versions[tid] = []
            self._task_thumbs[tid] = []
        self._thumbs = None

    def reload_json(self):
        """After a write: read effect.json again. The file lists stay (a json write does not change them)."""
        self.data = _json_dict(read_json(self.json_path))
        self.has_json = bool(self.data)

    # --- fields
    @property
    def code(self):
        return self.shot.code

    @property
    def description(self):
        return self.data.get("description", "")

    @property
    def tags(self):
        return self.data.get("tags", [])

    @property
    def updated(self):
        return self.data.get("updated", "")

    @property
    def category(self):
        return self.shot.sequence

    def assets(self):
        return list(self.data.get("assets", []))

    # --- files
    def versions(self, task_id):
        """[(version, path)] oldest first."""
        if task_id not in self._versions:
            if self.scanned:
                return []
            self._versions[task_id] = pc.shot_versions(self.dir, task_id)
        return self._versions[task_id]

    def task_versions(self, task_id):
        """[(version, path, ext)] newest last (same shape as Entity.task_versions)."""
        return [(v, p, os.path.splitext(p)[1][1:].lower()) for v, p in self.versions(task_id)]

    def latest_file(self, task_id, ext=None):
        v = self.versions(task_id)
        return v[-1][1] if v else None

    def file_info(self, path):
        """(mtime, size) of a work file, from the scan (read now for objects that were not scanned)."""
        info = self._files.get(path)
        if info is None and not self.scanned:
            info = file_stamp(path)
        return info

    def add_work_file(self, task_id, path):
        """A file GM's Screen just wrote (a new comp script): listed before the next scan."""
        st = file_stamp(path) or (0, 0)
        self._files[path] = st
        vs = [x for x in self.versions(task_id) if x[1] != path]
        m = pc.SHOT_VERSION_RE.search(os.path.basename(path))
        vs.append((int(m.group(1)) if m else 0, path))
        vs.sort(key=lambda x: (x[0], (self._files.get(x[1]) or (0, 0))[0], x[1]))
        self._versions[task_id] = vs

    # --- tasks
    def task(self, task_id):
        stored = (self.data.get("tasks") or {}).get(task_id)
        t = pc.new_task_entry()
        if stored:
            t.update(stored)
        if not stored or not stored.get("status"):
            t["status"] = "wip" if self.versions(task_id) else "not_started"
            t["derived"] = True
        return t

    def tasks(self):
        return [(k, self.task(k)) for k in pc.SHOT_TASK_IDS]

    def status(self):
        return pc.rollup_status([t.get("status", "not_started") for _, t in self.tasks()])

    def assignees(self):
        return sorted({t.get("assignee") for _, t in self.tasks() if t.get("assignee")})

    # --- thumbnails
    def task_thumbnail_sources(self, task_id):
        """[(kind, path, stamp)] best first (see task_thumbs_from)."""
        if task_id not in self._task_thumbs:
            if self.scanned:
                return []
            folder = pc.shot_task_dir(self.dir, task_id)
            out_dir = os.path.join(folder, pc.OUTPUT_DIR)
            files = work_files(task_id, [(folder, list_dir(folder)), (out_dir, list_dir(out_dir))])
            self._task_thumbs[task_id] = task_thumbs_from(folder, list_dir(folder), out_dir, list_dir(out_dir),
                                                          files[-1] if files else None)
        return self._task_thumbs[task_id]

    def thumbnail_sources(self):
        """Effect thumbnail: renders / custom thumbnails of the most advanced task first (Comp first), then
        work file previews, then the shot's ref movie."""
        if self._thumbs is None:
            per_task = [self.task_thumbnail_sources(t) for t in reversed(pc.SHOT_TASK_IDS)]
            self._thumbs = ([s for src in per_task for s in src if s[0] != "blend"]
                            + [s for src in per_task for s in src if s[0] == "blend"]
                            + self.shot.thumbnail_sources())
        return self._thumbs


def scan_effect(shot, name, entries, lister=list_dir, json_cache=None):
    """Effect with its tasks' work files and thumbnails, from listings (scan thread)."""
    d = os.path.join(shot.dir, name)
    ej = entries.file(pc.EFFECT_JSON)
    data = read_json_entry(os.path.join(d, ej.name), ej, json_cache) if ej else None
    e = Effect(shot, name, data or {})
    e.scanned = True
    e.has_delivery = entries.folder("Delivery") is not None
    lists = {d: entries}

    def get(path):
        if path not in lists:
            lists[path] = lister(path)
        return lists[path]

    def walk(rel_path):
        """(path, listing) of a sub folder, using the real names on disk; listing None if it is missing."""
        path = d
        for part in rel_path.split("/"):
            en = get(path).folder(part) if get(path) else None
            if en is None:
                return os.path.join(d, *rel_path.split("/")), None
            path = os.path.join(path, en.name)
        return path, get(path)

    for tid, _label, rel_path, _code, _app in pc.SHOT_TASKS:
        folder, ents = walk(rel_path)
        out_dir, outs = walk(rel_path + "/" + pc.OUTPUT_DIR) if ents is not None else \
            (os.path.join(folder, pc.OUTPUT_DIR), None)
        files = work_files(tid, [(folder, ents), (out_dir, outs)])
        e._versions[tid] = [(v, p) for v, _m, p, _s in files]
        for _v, m, p, s in files:
            e._files[p] = (m, s)
        e._task_thumbs[tid] = task_thumbs_from(folder, ents, out_dir, outs, files[-1] if files else None)
    return e


# ---------------------------------------------------------------------------
# Shot
# ---------------------------------------------------------------------------
class Shot:
    type = "shot"

    def __init__(self, root, folder, data=None):
        self.root = root
        self.dir = folder
        self.code = os.path.basename(folder)
        self.name = self.code
        self.key = self.code
        self.json_path = os.path.join(folder, pc.SHOT_JSON)
        self.data = _json_dict(read_json(self.json_path) if data is None else data)
        self.has_json = bool(self.data)
        self.source_dir = os.path.join(folder, pc.SOURCE_DIR)
        self.effects = []
        self.scanned = False         # True: Source listing, refs and thumbnails come from scan_shot()
        self.source = None           # Listing of the Source folder (scan); None when there is none
        self._custom_thumb = None    # (path, stamp) of thumbnail.png (scan)
        self._refs = None
        self._tracks = None
        self._media_sig = None
        self._thumb_sources = None
        self.info = {}               # derived media info (frames, fps, size), filled by the app's media cache

    def reload_json(self):
        self.data = _json_dict(read_json(self.json_path))
        self.has_json = bool(self.data)

    # --- fields
    @property
    def sequence(self):
        if self.data.get("sequence"):
            return self.data["sequence"]
        m = re.match(r"[A-Za-z]+", self.code)
        return m.group(0).upper() if m else ""

    @property
    def category(self):
        return self.sequence

    @property
    def description(self):
        return self.data.get("description", "")

    @property
    def tags(self):
        return self.data.get("tags", [])

    @property
    def updated(self):
        dates = [self.data.get("updated", "")] + [e.updated for e in self.effects]
        return max(dates) if dates else ""

    @property
    def due(self):
        return self.data.get("due", "")

    def due_date(self):
        return parse_due(self.due)

    def days_left(self):
        d = self.due_date()
        return (d - date.today()).days if d else None

    def status(self):
        if not self.effects:
            return "not_started"
        return pc.rollup_status([e.status() for e in self.effects])

    def assignees(self):
        return sorted({u for e in self.effects for u in e.assignees()})

    def effect(self, name):
        return next((e for e in self.effects if e.name == name), None)

    # --- source media
    @property
    def has_source(self):
        return self.source is not None if self.scanned else os.path.isdir(self.source_dir)

    def source_entries(self):
        """Entries of the Source folder, sorted by name (from the scan)."""
        listing = self.source if self.scanned else list_dir(self.source_dir)
        return sorted((listing or {}).values(), key=lambda en: en.name.lower())

    def refs(self):
        if self._refs is None:
            self._refs = refs_from(self.source_dir, self.source) if self.scanned else pc.find_refs(self.source_dir)
        return self._refs

    def ref(self):
        refs = self.refs()
        return refs[sorted(refs)[0]] if refs else None

    def track_dirs(self):
        if self._tracks is None:
            self._tracks = track_dirs_from(self.source_dir, self.source) if self.scanned \
                else pc.find_track_dirs(self.source_dir)
        return self._tracks

    def plates(self):
        return sorted(set(self.refs()) | set(self.track_dirs()))

    def _stamp(self, path):
        if self.scanned:
            en = (self.source or Listing()).find(os.path.basename(path))
            return (en.mtime, en.size) if en else None
        return file_stamp(path)

    def media_signature(self):
        """Changes when the ref movie or the newest track folder changes (for the info / thumbnail cache)."""
        if self._media_sig is None:
            parts = []
            tracks = self.track_dirs()
            for path in [self.ref()] + [tracks[k] for k in sorted(tracks)]:
                st = self._stamp(path) if path else None
                if st:
                    parts.append(f"{os.path.basename(path)}:{int(st[0])}:{st[1]}")
            self._media_sig = "|".join(parts)
        return self._media_sig

    def frame_range(self):
        """(first, last, fps, origin): shot.json values win (set by GM's Screen when it builds the shot file,
        or typed in Info), then what was read from the track / ref movie."""
        d, i = self.data, self.info
        first = d.get("frame_in") if d.get("frame_in") is not None else i.get("frame_in")
        last = d.get("frame_out") if d.get("frame_out") is not None else i.get("frame_out")
        fps = d.get("fps") or i.get("fps")
        origin = "shot" if d.get("frame_in") is not None else i.get("origin", "")
        if first is None and i.get("frames"):
            # Only the ref movie's length is known: frame numbers are a guess until there is a track.
            first, last, origin = 1, i["frames"], "ref movie length"
        return first, last, fps, origin

    @property
    def has_custom_thumb(self):
        if self.scanned:
            return self._custom_thumb is not None
        return os.path.isfile(os.path.join(self.dir, pc.THUMBNAIL_FILE))

    def thumbnail_sources(self):
        if self._thumb_sources is None:
            out = []
            if self.scanned:
                if self._custom_thumb:
                    out.append(("image",) + self._custom_thumb)
            else:
                custom = os.path.join(self.dir, pc.THUMBNAIL_FILE)
                st = file_stamp(custom)
                if st:
                    out.append(("image", custom, st))
            ref = self.ref()
            st = self._stamp(ref) if ref else None
            if ref and st:
                out.append(("movie", ref, st))
            self._thumb_sources = out
        return self._thumb_sources


def scan_shot(root, folder, lister=list_dir, entries=None, json_cache=None):
    """A Shot with its effects, tasks, work files, thumbnails and Source listing, read with one listing per folder
    (plus shot.json / effect.json). None if the folder cannot be read. Runs on the scan thread."""
    if entries is None:
        entries = lister(folder)
        if entries is None:
            return None
    sj = entries.file(pc.SHOT_JSON)
    data = read_json_entry(os.path.join(folder, sj.name), sj, json_cache) if sj else None
    s = Shot(root, folder, data or {})
    s.scanned = True
    t = entries.file(pc.THUMBNAIL_FILE)
    if t:
        s._custom_thumb = (os.path.join(folder, t.name), (t.mtime, t.size))
    src = entries.folder(pc.SOURCE_DIR)
    if src:
        s.source_dir = os.path.join(folder, src.name)
        s.source = lister(s.source_dir)
    for en in effect_candidates(entries):
        ents = lister(os.path.join(folder, en.name))
        if is_effect_listing(ents):
            s.effects.append(scan_effect(s, en.name, ents, lister, json_cache))
    s.media_signature()
    s.thumbnail_sources()
    for e in s.effects:
        e.thumbnail_sources()
    return s


def scan_shots(root, lister=list_dir):
    """{code: Shot} for every shot folder directly in root (synchronous; the app uses Project.build_snapshot)."""
    shots = {}
    entries = lister(root)
    for name in shot_folders(root, entries):
        s = scan_shot(root, os.path.join(root, name), lister)
        if s is not None:
            shots[s.key] = s
    return shots


# Frame range / fps from the track files (text formats only; no DCC needed)
# ---------------------------------------------------------------------------
MAYA_TIME_UNITS = {"game": 15.0, "film": 24.0, "pal": 25.0, "ntsc": 30.0, "show": 48.0, "palf": 50.0,
                   "ntscf": 60.0, "23.976fps": 23.976, "29.97fps": 29.97, "29.97df": 29.97, "47.952fps": 47.952,
                   "59.94fps": 59.94}
READ_LIMIT = 32 * 1024 * 1024


def _read_text(path, limit=READ_LIMIT):
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
    except OSError:
        return ""
    if b"\0" in data[:4096]:
        return ""          # binary (usdc / binary .ma / .mb)
    return data.decode("utf-8", errors="replace")


def _num(s):
    try:
        v = float(s)
        return int(v) if v.is_integer() else v
    except (TypeError, ValueError):
        return None


def nuke_info(path):
    """Root first_frame / last_frame / fps, else the range of the first animated curve."""
    text = _read_text(path)
    out = {}
    root = re.search(r"^Root\s*\{(.*?)^\}", text, re.S | re.M)
    if root:
        body = root.group(1)
        for key, name in (("first_frame", "frame_in"), ("last_frame", "frame_out"), ("fps", "fps")):
            m = re.search(rf"^\s*{key}\s+([-\d.]+)", body, re.M)
            if m:
                out[name] = _num(m.group(1))
    if "frame_in" not in out:
        lo = hi = None
        for m in re.finditer(r"\{curve\b([^{}]*)\}", text):
            frame = None
            for tok in m.group(1).split():
                if tok.startswith("x") and _num(tok[1:]) is not None:
                    frame = _num(tok[1:])
                    continue
                if _num(tok) is None or frame is None:
                    continue
                lo = frame if lo is None else min(lo, frame)
                hi = frame if hi is None else max(hi, frame)
                frame += 1
            if lo is not None and hi is not None and hi > lo:
                break
        if lo is not None and hi is not None and hi > lo:
            out["frame_in"], out["frame_out"] = int(lo), int(hi)
    return out


def maya_info(path):
    """playbackOptions -min/-max (or the key range of the animation curves) and currentUnit -t."""
    text = _read_text(path)
    out = {}
    m = re.search(r"currentUnit[^;]*?-t\s+\"?([\w.]+)", text)
    if m:
        unit = m.group(1)
        fps = MAYA_TIME_UNITS.get(unit)
        if fps is None and unit.endswith("fps"):
            fps = _num(unit[:-3])
        if fps:
            out["fps"] = fps
    m = re.search(r"playbackOptions[^;\"]*?-min\s+([-\d.]+)[^;\"]*?-max\s+([-\d.]+)", text)
    if m:
        out["frame_in"], out["frame_out"] = int(float(m.group(1))), int(float(m.group(2)))
        return out
    lo = hi = None
    for km in re.finditer(r"\.ktv\[[^\]]*\]\"?\s+((?:[-\d.e+]+\s+)+)", text):
        vals = km.group(1).split()
        frames = [float(v) for v in vals[0::2] if _num(v) is not None]
        if frames:
            lo = min(frames) if lo is None else min(lo, min(frames))
            hi = max(frames) if hi is None else max(hi, max(frames))
    if lo is not None and hi is not None and hi > lo:
        out["frame_in"], out["frame_out"] = int(round(lo)), int(round(hi))
    return out


def usda_info(path):
    text = _read_text(path, 256 * 1024)
    if not text.startswith("#usda"):
        return {}
    head = text[:20000]
    out = {}
    for key, name in (("startTimeCode", "frame_in"), ("endTimeCode", "frame_out")):
        m = re.search(rf"\b{key}\s*=\s*([-\d.]+)", head)
        if m:
            out[name] = int(float(m.group(1)))
    m = re.search(r"\b(?:framesPerSecond|timeCodesPerSecond)\s*=\s*([\d.]+)", head)
    if m:
        out["fps"] = _num(m.group(1))
    return out


def track_info(track_dir):
    """{'frame_in', 'frame_out', 'fps', 'origin'} from the text files in a track folder (best effort)."""
    try:
        names = sorted(os.listdir(track_dir), key=str.lower)
    except OSError:
        return {}
    readers = [((".usda", ".usd"), usda_info), ((".nk",), nuke_info), ((".ma",), maya_info)]
    out = {}
    for exts, fn in readers:
        for n in names:
            if n.lower().endswith(exts) and os.path.isfile(os.path.join(track_dir, n)):
                info = fn(os.path.join(track_dir, n))
                if "frame_in" in info and "frame_in" not in out:
                    out.update({k: info[k] for k in ("frame_in", "frame_out")})
                    out["origin"] = n
                if info.get("fps") and "fps" not in out:
                    out["fps"] = info["fps"]
                if "frame_in" in out and "fps" in out:
                    return out
    return out
