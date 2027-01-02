"""Fixtures for the C3 tests. Evaluation accounting and loader tests run without optional GPU packages."""

import pytest

from vision_oracle.tests.store_isolation import attach_fake_phone, temporary_results


@pytest.fixture(scope="session", autouse=True)
def c3_temporary_results(tmp_path_factory):
    with temporary_results(tmp_path_factory.mktemp("c3_results")) as results:
        yield results


@pytest.fixture
def fake_phone(monkeypatch):
    return attach_fake_phone(monkeypatch)
