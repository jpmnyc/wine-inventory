import pytest

from wine import create_app
from wine.db import get_session
from wine.migrate import upgrade


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "DATA_DIR": tmp_path})
    yield app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def migrated_app(app):
    """App whose database has been built by running the real migrations."""
    upgrade(app)
    return app


@pytest.fixture
def session(migrated_app):
    with migrated_app.app_context():
        yield get_session()
