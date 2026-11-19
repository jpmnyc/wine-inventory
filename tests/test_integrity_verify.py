import subprocess
import sys
from datetime import datetime, timedelta

from wine import backup, integrity
from wine.models import TastingEvent, Varietal, Wine

T0 = datetime(2026, 3, 1, 12, 0, 0)
PHOTO = "b" * 32 + ".jpg"


def setup_cellar(session, tmp_path, *, with_photo=True):
    session.add(Varietal(name="Syrah"))
    if with_photo:
        (tmp_path / "uploads").mkdir(exist_ok=True)
        (tmp_path / "uploads" / PHOTO).write_bytes(b"jpeg")
        w = Wine(
            country="France", producer="Ridge", wine_type="red", label_photo_path=f"uploads/{PHOTO}"
        )
        session.add(w)
    session.commit()
    backup.run_backup(tmp_path, now=T0)
    session.add(Varietal(name="Merlot"))
    session.commit()
    backup.run_backup(tmp_path, now=T0 + timedelta(hours=1))


def test_clean_report(session, tmp_path):
    setup_cellar(session, tmp_path)
    report = integrity.run_verify(tmp_path)
    assert report.ok, report.to_text()
    assert (report.backups_checked, report.photos_checked) == (2, 1)
    assert report.to_text().startswith("Integrity check: OK")


def test_flipped_byte_in_backup_flagged(session, tmp_path):
    setup_cellar(session, tmp_path)
    old = backup.backups_dir(tmp_path) / "wine-20260301-120000.db"
    data = bytearray(old.read_bytes())
    data[5000] ^= 0xFF
    old.write_bytes(bytes(data))
    report = integrity.run_verify(tmp_path)
    assert not report.ok
    assert report.problems == ["backup wine-20260301-120000.db has changed on disk (bit rot?)"]


def test_missing_backup_and_stray_file(session, tmp_path):
    setup_cellar(session, tmp_path)
    folder = backup.backups_dir(tmp_path)
    (folder / "wine-20260301-120000.db").rename(folder / "wine-20250101-000000.db")
    report = integrity.run_verify(tmp_path)
    assert "backup wine-20260301-120000.db is missing" in report.problems
    assert report.warnings == ["backup wine-20250101-000000.db is not in the manifest"]


def test_changed_and_missing_photos(session, tmp_path):
    setup_cellar(session, tmp_path)
    (tmp_path / "uploads" / PHOTO).write_bytes(b"different")
    assert any("changed on disk" in p for p in integrity.run_verify(tmp_path).problems)
    (tmp_path / "uploads" / PHOTO).unlink()
    problems = integrity.run_verify(tmp_path).problems
    assert f"photo {PHOTO} is missing" in problems
    assert f"photo {PHOTO} is referenced by the database but missing" in problems


def test_db_reference_to_never_backed_up_photo(session, tmp_path):
    setup_cellar(session, tmp_path, with_photo=False)
    session.add(
        TastingEvent(
            wine=Wine(country="France", producer="X", wine_type="red"),
            photo_path="uploads/" + "c" * 32 + ".jpg",
        )
    )
    session.commit()
    assert any("referenced by the database" in p for p in integrity.run_verify(tmp_path).problems)


def test_no_backups_is_a_warning(session, tmp_path):
    session.add(Varietal(name="Syrah"))
    session.commit()
    report = integrity.run_verify(tmp_path)
    assert report.ok
    assert report.warnings == ["no backups recorded yet"]


def test_cli(session, tmp_path):
    setup_cellar(session, tmp_path)
    env = {"DATA_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}
    run = lambda: subprocess.run(  # noqa: E731
        [sys.executable, "-m", "wine.integrity", "verify"], env=env, capture_output=True, text=True
    )
    ok = run()
    assert ok.returncode == 0 and "OK" in ok.stdout
    (tmp_path / "uploads" / PHOTO).unlink()
    bad = run()
    assert bad.returncode == 1 and "PROBLEM" in bad.stdout
