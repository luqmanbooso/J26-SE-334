"""Keep tests away from C3's real results folder and from any attached phone."""

from __future__ import annotations

import io
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

LAYOUT = (
    '<hierarchy rotation="0"><node class="android.widget.Button" '
    'resource-id="com.example:id/btn" text="Buy" bounds="[40,100][320,180]" clickable="true"/></hierarchy>'
)


@contextmanager
def temporary_results(results: Path):
    """Point C3's database, screenshots, verdicts and C4 hand-over files at `results`."""
    import pytest

    import vision_oracle.persistence.db as db
    import vision_oracle.persistence.repository as repository
    import vision_oracle.services.oracle_service as oracle_service

    (results / "verdicts").mkdir(parents=True, exist_ok=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(db, "DB_FILE_PATH", results / "oracle_store.db")
        patch.setattr(db, "_DB_MANAGER", None)
        # c4_inbox and c4_traces are created next to the artifacts folder.
        patch.setattr(repository, "ARTIFACTS_DIR", results / "artifacts")
        patch.setattr(repository, "_REPO_INSTANCE", None)
        patch.setattr(oracle_service, "VERDICTS_DIR", results / "verdicts")
        patch.setattr(oracle_service, "_ORACLE_SERVICE", None)
        yield results


def attach_fake_phone(monkeypatch, serial: str = "fake-phone") -> str:
    """One attached device with a plain screen and a one-button layout. No adb needed."""
    from common.adb import AdbDevice

    png = io.BytesIO()
    Image.new("RGB", (360, 640), (240, 240, 240)).save(png, format="PNG")
    monkeypatch.setattr(AdbDevice, "list_devices", staticmethod(lambda adb="adb": [serial]))
    monkeypatch.setattr(AdbDevice, "run", lambda *a, **k: SimpleNamespace(stdout="", stderr="", returncode=0))
    monkeypatch.setattr(AdbDevice, "run_bytes", lambda *a, **k: png.getvalue())
    monkeypatch.setattr(AdbDevice, "dump_hierarchy", lambda *a, **k: LAYOUT)
    return serial
