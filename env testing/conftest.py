"""Import-path setup for the C1 test suite.

C1 imports its own modules as top-level packages (``core``, ``stressors``,
``orchestrator``...). ``vision_oracle/`` also ships a top-level ``core``
package and pytest.ini puts it on ``sys.path``, so a plain "add if missing"
check is not enough: when pytest runs from inside ``env testing/`` the
directory is already on the path but behind ``vision_oracle``, and
``core.adb_client`` fails to import. Force C1's directory to the front and
drop any ``core`` package that was resolved from somewhere else.
"""
import os
import sys
import tempfile

import pytest

ENV_TESTING_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(ENV_TESTING_DIR)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path or os.curdir))


def _move_to_front(path: str) -> None:
    sys.path[:] = [p for p in sys.path if _norm(p) != _norm(path)]
    sys.path.insert(0, path)


_move_to_front(ROOT_DIR)
_move_to_front(ENV_TESTING_DIR)

_core = sys.modules.get("core")
_core_file = getattr(_core, "__file__", None) or ""
if _core is not None and not _norm(_core_file).startswith(_norm(ENV_TESTING_DIR)):
    for _name in [m for m in sys.modules if m == "core" or m.startswith("core.")]:
        del sys.modules[_name]

# server.py creates its orchestrator at import time: keep its log and reports out of the repository.
os.environ["HEART_C1_DATA_DIR"] = tempfile.mkdtemp(prefix="heart_c1_tests_")


@pytest.fixture(autouse=True)
def _run_in_temp_dir(tmp_path, monkeypatch):
    """Relative output paths (event logs, attribution reports) land in the test's own directory."""
    monkeypatch.chdir(tmp_path)
