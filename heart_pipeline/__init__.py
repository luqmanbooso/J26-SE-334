"""HEART's four components as one run: C1 faults, C2 touches, C3 judges, C1 explains, C4 writes the test.

    python -m heart_pipeline --package com.example.app

`loop` drives a run, `handover` turns what it found into C4's traces, and `finish` does everything
after the last touch. The desktop app has its own loop and shares the other two.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The components are folders with their own import roots, two of which hold a package named `core`.
# C1's has to win, as in heart_desktop_app.py; C3 imports its own by its full name.
for _folder in ("vision_oracle", os.path.join("component4", "src"), "env testing", "biometry"):
    _path = os.path.join(ROOT, _folder)
    if _path not in sys.path:
        sys.path.insert(0, _path)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
