import pytest

from wine import create_app


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "DATA_DIR": tmp_path})
    yield app


@pytest.fixture
def client(app):
    return app.test_client()
