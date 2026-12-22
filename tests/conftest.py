import shutil

import pytest
from streamlit.testing.v1 import AppTest

from insightops.config import PROJECT_ROOT, Settings
from insightops.pipeline import Coordinator


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data", lock_timeout=5)


@pytest.fixture(scope="session")
def confirmed_store(tmp_path_factory):
    """The clean sales example with a confirmed mapping and its first run, built once."""
    from .test_runs import confirm

    folder = tmp_path_factory.mktemp("confirmed") / "data"
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("INSIGHTOPS_MODEL_PROVIDER", "none")
        coordinator = Coordinator(Settings(data_dir=folder, lock_timeout=5))
        snapshot = confirm(coordinator).snapshot_id
        coordinator.evaluate(snapshot)
    return folder, snapshot


@pytest.fixture
def clean_sales(confirmed_store, settings):
    """A private copy of that store for one test, and the ID of its snapshot."""
    folder, snapshot = confirmed_store
    shutil.copytree(folder, settings.data_dir, dirs_exist_ok=True)
    return snapshot


@pytest.fixture
def coordinator(settings):
    return Coordinator(settings)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("INSIGHTOPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("INSIGHTOPS_MODEL_PROVIDER", "none")
    return AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30).run()
