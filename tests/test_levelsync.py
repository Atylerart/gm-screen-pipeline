"""Blender <-> Unreal transform conversion and the three-way merge used by Sync Level (levelsync.py)."""
import math
import random

import levelsync as ls


def _close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _same_rotation(q1, q2, tol=1e-6):
    # q and -q are the same rotation
    d = abs(sum(a * b for a, b in zip(q1, q2)))
    return abs(d - 1.0) <= tol


def test_position_axes_and_units():
    xf = ls.b2u_xf((1, 2, 3), (1, 0, 0, 0), (1, 1, 1))
    assert _close(xf["t"], (100.0, -200.0, 300.0))     # metres -> cm, Y flipped (right -> left handed)


def test_round_trip_random():
    rnd = random.Random(1)
    for kind in ("mesh", "light", "camera"):
        for _ in range(100):
            loc = tuple(rnd.uniform(-50, 50) for _ in range(3))
            q = [rnd.gauss(0, 1) for _ in range(4)]
            n = math.sqrt(sum(c * c for c in q))
            q = tuple(c / n for c in q)
            s = tuple(rnd.uniform(0.1, 3) for _ in range(3))
            loc2, q2, s2 = ls.u2b_xf(ls.b2u_xf(loc, q, s, kind), kind)
            assert _close(loc, loc2, 1e-6) and _close(s, s2, 1e-6) and _same_rotation(q, q2, 1e-6)


def test_merge_add_goes_to_other_side():
    changes = ls.merge({"items": {}}, {"items": {"a": {"name": "Rock"}}}, {"items": {}})
    assert len(changes) == 1
    c = changes[0]
    assert c["op"] == "add" and c["to"] == "ue" and not c["conflict"]
