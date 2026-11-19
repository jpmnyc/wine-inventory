import io

import pytest
from PIL import Image

from wine.models import BottleLot, TastingEvent, Wine
from wine.services import photos as svc
from wine.validation import ValidationError

XHR = {"X-Requested-With": "XMLHttpRequest"}
ORIENTATION, GPS_INFO = 0x0112, 0x8825


def image_bytes(fmt="JPEG", size=(400, 300), mode="RGB", color=(120, 20, 40), exif=None):
    img = Image.new(mode, size, color)
    buf = io.BytesIO()
    kwargs = {"exif": exif} if exif is not None else {}
    img.save(buf, fmt, **kwargs)
    return buf.getvalue()


def upload(api, url, data, filename="label.jpg", headers=XHR):
    return api.post(
        url,
        data={"photo": (io.BytesIO(data), filename)},
        content_type="multipart/form-data",
        headers=headers,
    )


def fetch(api, url):
    resp = api.get(url)
    assert resp.status_code == 200
    data = resp.data
    resp.close()  # file-backed response; a real server closes it after sending
    return resp, Image.open(io.BytesIO(data))


def uploads(tmp_path):
    folder = svc.uploads_dir(tmp_path)
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


@pytest.fixture
def ids(session):
    wine = Wine(country="France", producer="Ridge", wine_type="red")
    session.add(wine)
    session.flush()
    lot = BottleLot(wine_id=wine.id, quantity=2)
    session.add(lot)
    session.flush()
    tasting = TastingEvent(wine_id=wine.id)
    session.add(tasting)
    session.commit()
    return {"wine": wine.id, "tasting": tasting.id}


def label_url(ids):
    return f"/api/v1/wines/{ids['wine']}/label-photo"


def tasting_photo_url(ids):
    return f"/api/v1/tastings/{ids['tasting']}/photo"


# --- upload + serve -------------------------------------------------------------


def test_upload_label_photo_and_fetch_it(api, ids, tmp_path):
    resp = upload(api, label_url(ids), image_bytes())
    assert resp.status_code == 200, resp.get_json()
    url = resp.get_json()["label_photo_url"]
    assert url.startswith("/api/v1/photos/") and url.endswith(".jpg")
    assert api.get(f"/api/v1/wines/{ids['wine']}").get_json()["label_photo_url"] == url

    served, img = fetch(api, url)
    assert served.mimetype == "image/jpeg"
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert "immutable" in served.headers["Cache-Control"]
    assert img.format == "JPEG" and img.size == (400, 300)
    assert uploads(tmp_path) == [url.rsplit("/", 1)[1]]


def test_large_png_with_alpha_shrunk_to_rgb_jpeg(api, ids):
    data = image_bytes("PNG", size=(3200, 2000), mode="RGBA", color=(0, 0, 0, 0))
    url = upload(api, label_url(ids), data, "label.png").get_json()["label_photo_url"]
    _, img = fetch(api, url)
    assert img.size == (1600, 1000)
    assert img.mode == "RGB"
    assert img.getpixel((10, 10)) == (255, 255, 255)  # transparency flattened onto white


def test_small_images_not_enlarged(api, ids):
    url = upload(api, label_url(ids), image_bytes(size=(120, 80))).get_json()["label_photo_url"]
    assert fetch(api, url)[1].size == (120, 80)


def test_exif_rotation_applied_then_exif_stripped(api, ids):
    exif = Image.Exif()
    exif[ORIENTATION] = 6  # "rotate 90° clockwise to display", as phones write it
    exif[GPS_INFO] = {1: "N", 2: (40.0, 44.0, 0.0)}
    data = image_bytes(size=(400, 200), exif=exif.tobytes())
    url = upload(api, label_url(ids), data).get_json()["label_photo_url"]
    _, img = fetch(api, url)
    assert img.size == (200, 400)  # stored upright
    assert dict(img.getexif()) == {}  # no orientation, no GPS, nothing


def test_heic_upload_converted(api, ids):
    try:
        data = image_bytes("HEIF")
    except (KeyError, OSError, ValueError):
        pytest.skip("this pillow-heif build can't encode HEIF")
    url = upload(api, label_url(ids), data, "IMG_0001.HEIC").get_json()["label_photo_url"]
    assert fetch(api, url)[1].format == "JPEG"


def test_tasting_photo_shows_in_wine_detail(api, ids):
    resp = upload(api, tasting_photo_url(ids), image_bytes(), "glass.jpg")
    assert resp.status_code == 200
    url = resp.get_json()["photo_url"]
    tastings = api.get(f"/api/v1/wines/{ids['wine']}").get_json()["tastings"]
    assert tastings[0]["photo_url"] == url
    fetch(api, url)


# --- rejection --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "filename", "message"),
    [
        (b"definitely not an image", "label.jpg", "must be a JPEG"),
        (b"%PDF-1.7\n...", "label.pdf", "must be a JPEG"),
        (b"", "label.jpg", "is empty"),
        (image_bytes("GIF"), "label.gif", "must be a JPEG"),
        (image_bytes()[:200], "truncated.jpg", "could not be read"),
    ],
)
def test_bad_uploads_rejected(api, ids, tmp_path, data, filename, message):
    resp = upload(api, label_url(ids), data, filename)
    assert resp.status_code == 400
    assert message in resp.get_json()["error"]["details"]["fields"]["photo"]
    assert uploads(tmp_path) == []


def test_missing_file_field(api, ids):
    resp = api.post(label_url(ids), data={"other": "x"}, headers=XHR)
    assert resp.status_code == 400
    assert "photo" in resp.get_json()["error"]["details"]["fields"]


def test_decompression_bomb_rejected(api, ids):
    data = image_bytes("PNG", size=(8000, 8000), mode="1", color=0)  # 64 MP, tiny file
    resp = upload(api, label_url(ids), data, "bomb.png")
    assert resp.status_code == 400
    assert "too many pixels" in resp.get_json()["error"]["details"]["fields"]["photo"]


def test_oversized_upload_rejected_by_service():
    with pytest.raises(ValidationError, match="15 MB"):
        svc.normalize_image(io.BytesIO(b"\0" * (svc.MAX_UPLOAD_BYTES + 1)))


def test_oversized_request_rejected_with_413(api, app, ids):
    app.config["MAX_CONTENT_LENGTH"] = 10_000
    resp = upload(api, label_url(ids), image_bytes(size=(1500, 1500)) + b"\0" * 20_000)
    assert resp.status_code == 413
    assert resp.get_json()["error"]["code"] == "request_entity_too_large"


def test_upload_without_csrf_header_rejected(api, ids):
    assert upload(api, label_url(ids), image_bytes(), headers={}).status_code == 403


def test_upload_requires_login(client, ids):
    assert upload(client, label_url(ids), image_bytes()).status_code == 401


def test_upload_for_missing_wine_or_tasting(api, ids, tmp_path):
    assert upload(api, "/api/v1/wines/999/label-photo", image_bytes()).status_code == 404
    assert upload(api, "/api/v1/tastings/999/photo", image_bytes()).status_code == 404
    assert uploads(tmp_path) == []


# --- replace / delete clean up files ------------------------------------------


def test_replacing_photo_deletes_old_file(api, ids, tmp_path):
    first = upload(api, label_url(ids), image_bytes()).get_json()["label_photo_url"]
    second = upload(api, label_url(ids), image_bytes(color=(0, 90, 0))).get_json()[
        "label_photo_url"
    ]
    assert first != second
    assert uploads(tmp_path) == [second.rsplit("/", 1)[1]]
    assert api.get(first).status_code == 404


def test_delete_photo_endpoint(api, ids, tmp_path):
    url = upload(api, label_url(ids), image_bytes()).get_json()["label_photo_url"]
    resp = api.delete(label_url(ids), headers=XHR)
    assert resp.status_code == 200
    assert resp.get_json()["label_photo_url"] is None
    assert uploads(tmp_path) == []
    assert api.get(url).status_code == 404


def test_delete_tasting_photo_endpoint(api, ids, tmp_path):
    upload(api, tasting_photo_url(ids), image_bytes())
    assert api.delete(tasting_photo_url(ids), headers=XHR).get_json()["photo_url"] is None
    assert uploads(tmp_path) == []


def test_deleting_tasting_removes_its_photo(api, ids, tmp_path):
    upload(api, tasting_photo_url(ids), image_bytes())
    api.delete(f"/api/v1/tastings/{ids['tasting']}", headers=XHR)
    assert uploads(tmp_path) == []


def test_deleting_wine_removes_its_label_photo(api, session, tmp_path):
    wine = Wine(country="France", producer="No History", wine_type="white")
    session.add(wine)
    session.commit()
    upload(api, f"/api/v1/wines/{wine.id}/label-photo", image_bytes())
    assert len(uploads(tmp_path)) == 1
    assert api.delete(f"/api/v1/wines/{wine.id}", headers=XHR).status_code == 204
    assert uploads(tmp_path) == []


def test_failed_db_commit_removes_new_file(session, ids, tmp_path, monkeypatch):
    def fail():
        raise RuntimeError("disk full")

    monkeypatch.setattr(session, "commit", fail)
    with pytest.raises(RuntimeError):
        svc.set_label_photo(session, tmp_path, ids["wine"], io.BytesIO(image_bytes()))
    assert uploads(tmp_path) == []


# --- serving is locked down -----------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/photos/..%2Fwine.db",
        "/api/v1/photos/../wine.db",
        "/api/v1/photos/wine.db",
        "/api/v1/photos/label.jpg",
        "/api/v1/photos/" + "a" * 32 + ".png",
        "/api/v1/photos/" + "A" * 32 + ".jpg",
        "/api/v1/photos/" + "0" * 32 + ".jpg",  # valid shape, no such file
    ],
)
def test_bad_photo_paths_404(api, ids, path):
    assert api.get(path).status_code == 404


def test_photo_fetch_requires_login(api, client, ids):
    url = upload(api, label_url(ids), image_bytes()).get_json()["label_photo_url"]
    api.post("/api/v1/auth/logout", headers=XHR)
    assert client.get(url).status_code == 401


def test_label_photo_path_not_settable_via_json(api, ids):
    resp = api.patch(f"/api/v1/wines/{ids['wine']}", json={"label_photo_path": "/etc/passwd"})
    assert resp.status_code == 400
