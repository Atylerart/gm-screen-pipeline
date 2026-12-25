"""Level sync between a Blender layout file and an Unreal level: shared data model, unit and axis conversion,
and a three-way merge. Pure Python (no bpy, no unreal); used by the Blender add-on and the Unreal bridge.

A level is a dict {"items": {id: item}}. Every placed thing has a permanent id: a custom property
("gms_id") on the Blender object and an actor tag ("gms:<id>") in Unreal.

item = {
  "id": str, "name": str,
  "type": "mesh" | "light" | "camera" | "empty" | "proxy",
  "ref": str        what a mesh shows:  lib:<path of the asset folder, relative to the project root>
                                        env:<mesh name>            (mesh made in the layout file)
                                        ue:/Game/Path/SM_Name      (Unreal asset that is not in the pipeline)
                                        bp:/Game/Path/BP_Name      (Blueprint, placed as a whole)
                    proxies: cls:<Unreal class name>
  "xf": {"t": [x, y, z] cm, "q": [x, y, z, w], "s": [x, y, z]}   world transform, in Unreal space
  "parent": id or "", "folder": "A/B" (Unreal Outliner folder = Blender collection path),
  "light": {...}, "camera": {...}, "geom": hash of an env mesh,
}

All transforms are stored in Unreal space: centimetres, left-handed, Z up (Blender Y is flipped).
"""
import copy
import json
import math
import os
import uuid

SYNC_VERSION = 1
SYNC_FILE = "level_sync.json"          # in <Env>/.pipeline/
ID_PROP = "gms_id"
TAG_PREFIX = "gms:"
REF_PROP = "gms_ref"

GROUPS = ("xf", "parent", "folder", "ref", "props", "geom")
GROUP_LABEL = {"xf": "Transform", "parent": "Parent", "folder": "Folder", "ref": "Mesh", "props": "Settings",
               "geom": "Geometry"}
# Kinds whose forward axis differs: Blender lights/cameras look down -Z (up +Y); Unreal's look down +X (up +Z).
AIMED = ("light", "camera")

TOL_T = 0.01      # cm
TOL_Q = 1e-5      # |dot| distance
TOL_S = 1e-5
TOL_REL = 1e-4

LUMENS_PER_WATT = 683.0


def new_id():
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------------------
# Quaternion helpers (x, y, z, w order, as Unreal's FQuat)
# ---------------------------------------------------------------------------
def q_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return [aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz]


def q_conj(q):
    return [-q[0], -q[1], -q[2], q[3]]


def q_norm(q):
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    q = [c / n for c in q]
    if q[3] < 0:              # one canonical sign
        q = [-c for c in q]
    return q


def q_from_matrix(m):
    """Quaternion (x, y, z, w) of a 3x3 rotation matrix m[row][col] (column-vector convention)."""
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        w = 0.25 * s
        x = (m[2][1] - m[1][2]) / s
        y = (m[0][2] - m[2][0]) / s
        z = (m[1][0] - m[0][1]) / s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2
        w = (m[2][1] - m[1][2]) / s
        x = 0.25 * s
        y = (m[0][1] + m[1][0]) / s
        z = (m[0][2] + m[2][0]) / s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2
        w = (m[0][2] - m[2][0]) / s
        x = (m[0][1] + m[1][0]) / s
        y = 0.25 * s
        z = (m[1][2] + m[2][1]) / s
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2
        w = (m[1][0] - m[0][1]) / s
        x = (m[0][2] + m[2][0]) / s
        y = (m[1][2] + m[2][1]) / s
        z = 0.25 * s
    return q_norm([x, y, z, w])


def q_rotate(q, v):
    p = q_mul(q_mul(q, [v[0], v[1], v[2], 0.0]), q_conj(q))
    return p[:3]


# Unreal actor axes expressed in the (Y-mirrored) Blender local frame of a light/camera:
# UE +X (forward) = Blender -Z, UE +Y = Blender +X, UE +Z (up) = Blender +Y; mirrored -> rows below.
_C = [[0.0, 1.0, 0.0], [0.0, 0.0, -1.0], [-1.0, 0.0, 0.0]]
Q_AIM = q_from_matrix(_C)


# ---------------------------------------------------------------------------
# Blender <-> Unreal transforms
# ---------------------------------------------------------------------------
def b2u_xf(loc, quat_wxyz, scale, kind="mesh"):
    """Blender world loc (m), quaternion (w, x, y, z) and scale -> Unreal xf dict."""
    # Both apps are Z up, but Blender is right-handed and Unreal is left-handed: Unreal's Y axis points the other
    # way. So every position flips Y (and goes from metres to centimetres), and every rotation is "mirrored"
    # across the XZ plane. Mirroring a rotation R gives S*R*S with S = diag(1, -1, 1); for a quaternion that is
    # simply negating its X and Z parts (and reordering w,x,y,z -> x,y,z,w, Unreal's FQuat order).
    w, x, y, z = quat_wxyz
    q = [-x, y, -z, w]                       # mirror across XZ: S R S
    s = list(scale)
    if kind in AIMED:
        # Lights and cameras also "look" down different local axes (Blender -Z, Unreal +X): rotate by the fixed
        # offset Q_AIM, and reorder the scale to the same axes.
        q = q_mul(q, Q_AIM)
        s = [scale[2], scale[0], scale[1]]
    return {"t": [loc[0] * 100.0, -loc[1] * 100.0, loc[2] * 100.0], "q": q_norm(q), "s": [float(c) for c in s]}


def u2b_xf(xf, kind="mesh"):
    """Unreal xf dict -> (loc m, quaternion (w, x, y, z), scale) in Blender. Exact inverse of b2u_xf (tested in
    tests/test_levelsync.py with random transforms)."""
    t, q, s = xf["t"], list(xf["q"]), list(xf["s"])
    if kind in AIMED:
        q = q_mul(q, q_conj(Q_AIM))
        s = [s[1], s[2], s[0]]
    x, y, z, w = q_norm(q)
    qb = (w, -x, y, -z)
    return (t[0] / 100.0, -t[1] / 100.0, t[2] / 100.0), qb, tuple(s)


def aabb_of(points):
    """Axis-aligned box {"min","max"} of a list of 3D points."""
    xs, ys, zs = zip(*points)
    return {"min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]}


def b2u_point(p, unit=1.0):
    """Blender world point (Blender units) -> Unreal cm."""
    return [p[0] * 100.0 * unit, -p[1] * 100.0 * unit, p[2] * 100.0 * unit]


def bounds_hint(ec, ee, c, e):
    """Plain-language guess at why Unreal's bounds differ from Blender's."""
    def close(a, b, tol):
        return abs(a - b) <= tol
    big = max(max(ee), 1e-6)
    tol = max(2.0, 0.02 * big)
    ratios = [e[i] / ee[i] for i in range(3) if ee[i] > 1.0]
    if ratios and all(abs(r - 0.01) < 0.002 for r in ratios):
        return "Mesh is 100x too small in Unreal (FBX unit scale ignored on import)."
    if ratios and all(abs(r - 100.0) < 20.0 for r in ratios):
        return "Mesh is 100x too big in Unreal (unit scale applied twice)."
    if not all(close(e[i], ee[i], tol) for i in range(3)):
        if sorted(round(x, 0) for x in e) == sorted(round(x, 0) for x in ee):
            return "Same size but axes swapped: the mesh or actor is rotated 90 degrees relative to Blender."
        return "Different size: actor scale or mesh scale differs."
    if close(c[0], ec[0], tol) and close(c[1], -ec[1], tol) and close(c[2], ec[2], tol):
        return "Mirrored across Y (left/right flipped)."
    d = [round(c[i] - ec[i], 1) for i in range(3)]
    return f"Right size, wrong place: off by {d} cm (pivot or position offset)."


# Lights: Unreal intensity is stored in candelas (point, spot, rect) or lux (directional).
def watts_to_ue(kind, watts):
    if kind == "sun":
        return watts * LUMENS_PER_WATT                       # W/m2 -> lux
    if kind == "rect":
        return watts * LUMENS_PER_WATT / math.pi              # Lambertian emitter, on its axis
    return watts * LUMENS_PER_WATT / (4.0 * math.pi)          # point, spot


def ue_to_watts(kind, value):
    if kind == "sun":
        return value / LUMENS_PER_WATT
    if kind == "rect":
        return value * math.pi / LUMENS_PER_WATT
    return value * 4.0 * math.pi / LUMENS_PER_WATT


def lumens_to_candela(lm, cos_half=-1.0):
    return lm / (2.0 * math.pi * (1.0 - cos_half))


def unitless_to_candela(v):
    return v / 625.0          # Unreal: candela = unitless * 16 / (100 * 100)


def linear_to_srgb(c):
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def srgb_to_linear(c):
    c = max(0.0, min(1.0, c))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def fov_to_focal(fov_deg, sensor_w=36.0):
    return sensor_w / (2.0 * math.tan(math.radians(fov_deg) / 2.0))


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------
def _num_eq(a, b, tol):
    return abs(a - b) <= tol + TOL_REL * max(abs(a), abs(b))


def _val_eq(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return _num_eq(float(a), float(b), 1e-4)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_val_eq(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_val_eq(x, y) for x, y in zip(a, b))
    return a == b


def xf_eq(a, b):
    if not a or not b:
        return a == b
    if any(not _num_eq(x, y, TOL_T) for x, y in zip(a["t"], b["t"])):
        return False
    if any(not _num_eq(x, y, TOL_S) for x, y in zip(a["s"], b["s"])):
        return False
    dot = abs(sum(x * y for x, y in zip(a["q"], b["q"])))
    return 1.0 - dot <= TOL_Q


def group_value(item, group):
    if item is None:
        return None
    if group == "props":
        return {"name": item.get("name", ""), "type": item.get("type"), "light": item.get("light"),
                "camera": item.get("camera")}
    return item.get(group, "" if group in ("parent", "folder", "ref", "geom") else None)


def group_eq(group, a, b):
    if group == "xf":
        return xf_eq(a, b)
    return _val_eq(a, b)


def set_group(item, group, value):
    if group == "props":
        for k in ("name", "type", "light", "camera"):
            if value.get(k) is None:
                item.pop(k, None)
            else:
                item[k] = copy.deepcopy(value[k])
    else:
        item[group] = copy.deepcopy(value)


# ---------------------------------------------------------------------------
# Three-way merge
# ---------------------------------------------------------------------------
SIDES = ("blender", "ue")


def other(side):
    return "ue" if side == "blender" else "blender"


def merge(base, blender, ue, prefer="ue", delete_default=False):
    """Compare both sides with the last synced state (base). Returns a list of changes:
    {"key", "id", "name", "op": add|delete|modify, "group", "to": side to change, "value", "conflict", "apply",
     "choices": {side: value} for conflicts}.
    For a conflict, "to" names the side that changes when "apply" is on, i.e. the other side's value wins."""
    base_items = (base or {}).get("items", {})
    sides = {"blender": blender.get("items", {}), "ue": ue.get("items", {})}
    changes = []
    ids = list(dict.fromkeys(list(base_items) + list(sides["blender"]) + list(sides["ue"])))
    for iid in ids:
        b0 = base_items.get(iid)
        cur = {s: sides[s].get(iid) for s in SIDES}
        name = (cur["blender"] or cur["ue"] or b0 or {}).get("name", iid)
        if b0 is None:
            present = [s for s in SIDES if cur[s] is not None]
            if len(present) == 1:
                src = present[0]
                changes.append({"key": f"{iid}:add", "id": iid, "name": name, "op": "add", "group": "",
                                "to": other(src), "value": copy.deepcopy(cur[src]), "conflict": False,
                                "apply": True})
                continue
            # Both sides have it but there is no base (first sync after a lost base): compare directly.
            for g in GROUPS:
                va, vb = group_value(cur["blender"], g), group_value(cur["ue"], g)
                if not group_eq(g, va, vb):
                    changes.append(_conflict(iid, name, g, va, vb, prefer))
            continue
        if cur["blender"] is None and cur["ue"] is None:
            continue
        if cur["blender"] is None or cur["ue"] is None:
            gone = "blender" if cur["blender"] is None else "ue"
            keep = other(gone)
            changed = any(not group_eq(g, group_value(b0, g), group_value(cur[keep], g)) for g in GROUPS)
            changes.append({"key": f"{iid}:delete", "id": iid, "name": name, "op": "delete", "group": "",
                            "to": keep, "value": None, "conflict": changed, "apply": delete_default and not changed,
                            "deleted_in": gone})
            continue
        for g in GROUPS:
            v0 = group_value(b0, g)
            va, vb = group_value(cur["blender"], g), group_value(cur["ue"], g)
            ca, cb = not group_eq(g, v0, va), not group_eq(g, v0, vb)
            if not ca and not cb:
                continue
            if ca and cb:
                if group_eq(g, va, vb):
                    changes.append({"key": f"{iid}:{g}", "id": iid, "name": name, "op": "same", "group": g,
                                    "to": "", "value": copy.deepcopy(va), "conflict": False, "apply": True,
                                    "silent": True})
                else:
                    changes.append(_conflict(iid, name, g, va, vb, prefer))
                continue
            src = "blender" if ca else "ue"
            changes.append({"key": f"{iid}:{g}", "id": iid, "name": name, "op": "modify", "group": g,
                            "to": other(src), "value": copy.deepcopy(va if ca else vb), "conflict": False,
                            "apply": True})
    return changes


def _conflict(iid, name, g, va, vb, prefer):
    win = prefer
    return {"key": f"{iid}:{g}", "id": iid, "name": name, "op": "modify", "group": g, "to": other(win),
            "value": copy.deepcopy(va if win == "blender" else vb), "conflict": True, "apply": True,
            "choices": {"blender": copy.deepcopy(va), "ue": copy.deepcopy(vb)}}


def choose(change, winner):
    """Pick the winning side of a conflict."""
    if change.get("choices"):
        change["to"] = other(winner)
        change["value"] = copy.deepcopy(change["choices"][winner])
    return change


def plan(changes, blender, ue):
    """Split the applied changes into per-side operations.
    Returns {"blender": [op...], "ue": [op...]} with op = {"op": add|delete|modify, "id", "item" or "group"+"value"}.
    """
    out = {"blender": [], "ue": []}
    sides = {"blender": blender.get("items", {}), "ue": ue.get("items", {})}
    for c in changes:
        if not c.get("apply") or c["op"] == "same":
            continue
        to = c["to"]
        if c["op"] == "add":
            out[to].append({"op": "add", "id": c["id"], "item": c["value"]})
        elif c["op"] == "delete":
            out[to].append({"op": "delete", "id": c["id"]})
        else:
            if c["id"] not in sides[to]:
                continue
            out[to].append({"op": "modify", "id": c["id"], "group": c["group"], "value": c["value"]})
    # Parents first, so attachments find their parent.
    for side in out:
        out[side].sort(key=lambda o: (0 if o["op"] == "add" else 1 if o["op"] == "modify" else 2,
                                      0 if o.get("group") != "parent" else 1))
    return out


def new_base(base, changes, blender, ue):
    """The synced state after the applied changes. A skipped change stays pending (base keeps its old value)."""
    items = copy.deepcopy((base or {}).get("items", {}))
    sides = {"blender": blender.get("items", {}), "ue": ue.get("items", {})}
    touched = {}
    for c in changes:
        touched.setdefault(c["id"], []).append(c)
    # Ids nobody changed but both sides have and base lacks are not possible (they produce changes).
    for iid, cs in touched.items():
        for c in cs:
            if not c.get("apply"):
                continue
            if c["op"] == "add":
                items[iid] = copy.deepcopy(c["value"])
            elif c["op"] == "delete":
                items.pop(iid, None)
            else:
                if iid not in items:
                    src = sides["blender"].get(iid) or sides["ue"].get(iid)
                    items[iid] = copy.deepcopy(src)
                set_group(items[iid], c["group"], c["value"])
    return {"version": SYNC_VERSION, "items": items}


def summary(change):
    op, g = change["op"], change.get("group", "")
    to = "Unreal" if change["to"] == "ue" else "Blender"
    if op == "add":
        return f"Add to {to}"
    if op == "delete":
        where = "Blender" if change.get("deleted_in") == "blender" else "Unreal"
        return f"Deleted in {where}: delete in {to} too"
    if change.get("conflict"):
        return f"{GROUP_LABEL.get(g, g)} changed in both (conflict)"
    return f"{GROUP_LABEL.get(g, g)} -> {to}"


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def sync_path(env_dir, task=""):
    """<Env>/.pipeline/level_sync[_<TASK>].json: the last synced state of one step file <-> its sublevel."""
    name = SYNC_FILE if not task else SYNC_FILE.replace(".json", f"_{task}.json")
    return os.path.join(env_dir, ".pipeline", name)


def load_base(env_dir, task=""):
    try:
        with open(sync_path(env_dir, task), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {"items": {}}
    except (OSError, ValueError):
        return {"items": {}}


def save_base(env_dir, base, level="", blend="", task=""):
    path = sync_path(env_dir, task)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = dict(base)
    data["level"] = level
    data["blend"] = os.path.basename(blend) if blend else ""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def tag_for(iid):
    return TAG_PREFIX + iid


def id_from_tags(tags):
    for t in tags:
        t = str(t)
        if t.startswith(TAG_PREFIX):
            return t[len(TAG_PREFIX):]
    return ""
