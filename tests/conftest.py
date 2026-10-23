import pytest
from werkzeug.security import generate_password_hash

from wine import create_app
from wine.migrate import upgrade
from wine.security import limiter

TEST_PASSWORD = "correct-horse-battery"
# Hashed once per run; cheap pbkdf2 settings keep tests fast (production uses scrypt).
TEST_PASSWORD_HASH = generate_password_hash(TEST_PASSWORD, method="pbkdf2:sha256:1000")


@pytest.fixture
def app(tmp_path):
    app = create_app(
        {"TESTING": True, "DATA_DIR": tmp_path, "APP_PASSWORD_HASH": TEST_PASSWORD_HASH}
    )
    with app.app_context():
        limiter.reset()  # the limiter's memory storage is shared across test apps
    yield app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def password():
    """The plain-text password matching the app's configured hash."""
    return TEST_PASSWORD


@pytest.fixture
def auth_client(client):
    """A client that is already logged in."""
    resp = client.post("/api/v1/auth/login", json={"password": TEST_PASSWORD})
    assert resp.status_code == 200, resp.get_json()
    return client


@pytest.fixture
def migrated_app(app):
    """App whose database has been built by running the real migrations."""
    upgrade(app)
    return app


@pytest.fixture
def session(migrated_app):
    """A standalone session for arranging/inspecting data directly.

    Deliberately not tied to an app context: if the test held one open, the
    test client would reuse it for every request, so requests would share this
    session and per-request teardown would never run — hiding real bugs.
    """
    s = migrated_app.extensions["db_sessionmaker"]()
    yield s
    s.close()


@pytest.fixture
def api(migrated_app, auth_client):
    """Logged-in client against a fully migrated database."""
    return auth_client
