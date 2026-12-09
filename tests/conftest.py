"""Make the app package and the shared modules importable without installing anything."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "gm_screen")
CORE = os.path.join(APP, "gmscreen", "core")
for p in (APP, CORE):
    if p not in sys.path:
        sys.path.insert(0, p)
