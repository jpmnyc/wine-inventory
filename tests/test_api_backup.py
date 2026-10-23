import io
import sqlite3
import zipfile

from wine import backup as backup_mod
from wine.api import backup as backup_api
from wine.models import Varietal

URL = "/api/v1/backup/download"
PHOTO = "d" * 32 + ".jpg"


def download(api):
    resp = api.get(URL)
    data = resp.data
    resp.close()
    return resp, data


def test_download_contains_db_photos_and_manifest(api, session, tmp_path):
    session.add(Varietal(name="Syrah"))
    session.commit()
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / PHOTO).write_bytes(b"jpeg-bytes")
    (tmp_path / "uploads" / "junk.txt").write_text("not ours")
    backup_mod.run_backup(tmp_path)

    resp, data = download(api)
    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"
    assert resp.headers["Cache-Control"] == "no-store"
    disposition = resp.headers["Content-Disposition"]
    assert disposition.startswith("attachment;") and "wine-backup-" in disposition

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert sorted(zf.namelist()) == ["backups/manifest.json", "uploads/" + PHOTO, "wine.db"]
        assert zf.read("uploads/" + PHOTO) == b"jpeg-bytes"
        db_bytes = zf.read("wine.db")
    copy = tmp_path / "downloaded.db"
    copy.write_bytes(db_bytes)
    assert backup_mod.integrity_check(copy) == "ok"
    with sqlite3.connect(copy) as conn:
        assert conn.execute("SELECT name FROM varietals").fetchall() == [("Syrah",)]


def test_download_is_fresh_not_last_hourly_backup(api, session, tmp_path):
    session.add(Varietal(name="Syrah"))
    session.commit()
    backup_mod.run_backup(tmp_path)
    session.add(Varietal(name="Merlot"))  # after the last scheduled backup
    session.commit()
    _, data = download(api)
    copy = tmp_path / "downloaded.db"
    copy.write_bytes(zipfile.ZipFile(io.BytesIO(data)).read("wine.db"))
    with sqlite3.connect(copy) as conn:
        assert {r[0] for r in conn.execute("SELECT name FROM varietals")} == {"Syrah", "Merlot"}


def test_works_without_manifest_or_photos(api):
    resp, data = download(api)
    assert resp.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(data)).namelist() == ["wine.db"]


def test_failed_integrity_check_is_503(api, monkeypatch):
    monkeypatch.setattr(backup_api, "integrity_check", lambda path: "page 7 corrupt")
    resp = api.get(URL)
    assert resp.status_code == 503
    assert resp.get_json()["error"]["details"] == {"check": "page 7 corrupt"}


def test_requires_login(client, migrated_app):
    assert client.get(URL).status_code == 401
