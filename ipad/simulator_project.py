"""The project simulator_test.sh opens in the iPad app: make <dir>, then check <dir> after the app added a painting."""
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from gms_core import concept, project                    # noqa: E402
from gmscreen.core.store import Store                    # noqa: E402

COLOUR = (200, 60, 20)


def coloured_psd(path, w=640, h=360):
    with open(path, "wb") as f:
        f.write(b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, h, w, 8, 3) + b"\0" * 12 + b"\0\0")
        for c in COLOUR:
            f.write(bytes([c]) * (w * h))


def make(out):
    root = os.path.join(out, "Demo")
    project.create(root, "Demo")
    st = Store(root)
    st.user_id = st.add_user("Ana")
    st.create_asset("Hero", "Character", "SKELETAL", description="A wanderer with a lantern on a crooked staff.")
    st.create_asset("Crate", "Prop", "STATIC")
    st.create_env("Harbor", description="Docks at dusk")
    st.create_asset("Lamp", "Prop", "STATIC", env="Harbor")
    st.set_task_status("Characters/Hero", "MDL", "review")
    coloured_psd(os.path.join(out, "painting.psd"))
    coloured_psd(os.path.join(out, "Hero_Concept.psd"))


def check(out):
    st = Store(os.path.join(out, "Demo"))
    st.scan()
    hero = st.assets["Characters/Hero"]
    assert [os.path.basename(p) for p in concept.paintings(hero.dir)] == ["Hero_Concept.psd"], os.listdir(hero.dir)
    assert concept.state(hero.dir) == "current", hero.data
    assert hero.task("CONCEPT")["status"] == "wip"
    with open(os.path.join(hero.dir, "Ref", "Hero_Concept.png"), "rb") as f:
        png = f.read()
    assert png[:4] == b"\x89PNG" and struct.unpack(">II", png[16:24]) == (640, 360)
    print("The iPad app's painting and publish are right")


if __name__ == "__main__":
    {"make": make, "check": check}[sys.argv[1]](sys.argv[2])
