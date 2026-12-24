"""The desktop half of the iPad file-rule tests (see run.sh).

make <dir>    write <dir>/tables.json (tasks, categories, statuses...) and <dir>/python/Golden Test, a project made
              with gms_core at a fixed time. The Swift tests then make <dir>/swift/Golden Test the same way.
check <dir>   compare the two projects file by file, and read the concept art project the Swift tests made
              (<dir>/art) with GM's Screen's own Store."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))
from gms_core import concept, layout, model, project, util                        # noqa: E402
from gmscreen.core import store as store_mod, tracker              # noqa: E402

TIME = "2026-12-24T13:20:25-05:00"
TEXT = 'A "quoted" \\ line\nand tab\t, Fünf Kisten 🎨 \x01'


def make(out):
    tables = {
        "assetTasks": model.ASSET_TASKS, "envTasks": model.ENV_ALL_TASKS,
        "taskLabels": {t: model.env_task(t)[1] if t in model.ENV_TASK_IDS else model.TASK_LABELS[t]
                       for t in model.TASK_ORDER},
        "categories": [[c[0], c[1], c[2], c[3], c[4]] for c in model.CATEGORIES],
        "statuses": [[s[0], s[1], s[3]] for s in model.STATUSES],
        "images": sorted(e.lstrip(".") for e in model.IMAGE_EXT),
        "paintings": [e.lstrip(".") for e in concept.PAINT_EXTS],
        "layout": {k: layout.DEFAULTS[k] for k in ("characters", "props", "materials", "environments", "ref", "export",
                                                   "animations", "concept_file")},
        "reserved": sorted(layout.DEFAULT.reserved()),
        "text": TEXT,
        "rollup": [],
    }
    ids = model.STATUS_IDS
    combos = [[]] + [[a] for a in ids] + [[a, b] for a in ids for b in ids] + \
        [[a, b, c] for a in ids for b in ids for c in ids]
    tables["rollup"] = [[c, model.rollup_status(c)] for c in combos]
    with open(os.path.join(out, "tables.json"), "w", encoding="utf-8") as f:
        json.dump(tables, f, ensure_ascii=False)

    concept.write_blank_psd(os.path.join(out, "blank.psd"))
    for mod in (model, project, util, store_mod, tracker):
        mod.now_iso = lambda: TIME
    root = os.path.join(out, "python", "Golden Test")
    project.create(root, "Golden Test")
    st = store_mod.Store(root)
    st.user_id = st.add_user("Zoë Ana Lopez")
    st.add_user("Bo")
    st.create_asset("Hero", "Character", "SKELETAL")
    st.create_asset("Crate", "Prop", "STATIC", description=TEXT)
    st.create_asset("Brick", "Material", "STATIC")
    st.create_asset("Sun", "Lighting", "STATIC")
    st.create_env("Harbor", description="Docks")
    st.create_asset("Lamp", "Prop", "STATIC", env="Harbor")
    st.set_task_status("Characters/Hero", "CONCEPT", "wip")
    st.set_task_status("Environments/Harbor", "CONCEPT", "review")


def tree(root):
    out = {}
    for d, dirs, files in os.walk(root):
        for n in dirs:
            out[os.path.relpath(os.path.join(d, n), root)] = None
        for n in files:
            with open(os.path.join(d, n), "rb") as f:
                out[os.path.relpath(os.path.join(d, n), root)] = f.read()
    return out


def check(out):
    a, b = (tree(os.path.join(out, side, "Golden Test")) for side in ("python", "swift"))
    assert a.keys() == b.keys(), f"different files: {sorted(a.keys() ^ b.keys())}"
    for k in a:
        assert a[k] == b[k], f"{k} differs\n--- desktop\n{a[k].decode()}\n--- iPad\n{b[k].decode()}"
    print(f"{len(a)} files and folders are the same")

    st = store_mod.Store(os.path.join(out, "art", "Art"))
    st.scan()
    hero = st.assets["Characters/Hero"]
    assert hero.task("CONCEPT")["status"] == "review"
    states = [concept.painting_state(hero.dir, p, hero.data) for p in concept.paintings(hero.dir)]
    assert states == ["current", "none", "none", "changed"], states
    assert os.path.basename(concept.image_path(hero.dir, concept.paintings(hero.dir)[0])) == "Hero_Concept.png"
    assert any(e["action"] == "publish" and e.get("to") == "Ref folder" for e in st.activity())
    print("GM's Screen reads the iPad's concept art")


if __name__ == "__main__":
    {"make": make, "check": check}[sys.argv[1]](sys.argv[2])
