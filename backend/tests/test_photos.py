"""A photo only Safari shows (a phone's HEIC / HEIF, a TIFF) is opened, in
every browser, as its JPEG copy - kept beside the original, which stays as it
was uploaded (app/services/photos.py)."""
import io
import os

import pytest
from PIL import Image

os.environ["TESTING"] = "1"

from app import create_app  # noqa: E402
from app.config import TestConfig  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models.organisation import Organisation  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import photos, storage  # noqa: E402
from tests.conftest import reset_schema  # noqa: E402


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        reset_schema()
        yield app
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def stored(app, monkeypatch):
    """Storage as a dict: key -> (bytes, content type). Links name the key."""
    files = {}

    class Links:
        def generate_presigned_url(self, op, Params, ExpiresIn):
            return f"https://storage.test/{Params['Key']}"

    monkeypatch.setattr(storage, "_client", lambda: Links())
    monkeypatch.setattr(storage, "read", lambda key: files[key][0])
    monkeypatch.setattr(storage, "write", lambda key, data, ctype: files.__setitem__(key, (data, ctype)))
    monkeypatch.setattr(storage, "exists", lambda key: key in files)
    photos._ready.clear()
    return files


def _photo(fmt, size=(3000, 2000), mode="RGB", color=(30, 120, 200)):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, fmt)
    return out.getvalue()


def test_a_heic_is_opened_as_its_jpeg_copy(stored):
    stored["uploads/a/IMG_0042.HEIC"] = (_photo("HEIF"), "image/heic")
    link = storage.presign_download("uploads/a/IMG_0042.HEIC")
    assert link == "https://storage.test/uploads/a/IMG_0042.HEIC.jpg"
    data, ctype = stored["uploads/a/IMG_0042.HEIC.jpg"]
    with Image.open(io.BytesIO(data)) as copy:
        # a JPEG, shrunk as the browser shrinks the others: 1600 on its long side
        assert (copy.format, ctype, copy.size) == ("JPEG", "image/jpeg", (1600, 1067))
    assert stored["uploads/a/IMG_0042.HEIC"][1] == "image/heic"   # the original, as it was


def test_the_copy_is_made_once(stored, monkeypatch):
    stored["uploads/a/p.heic"] = (_photo("HEIF", (400, 300)), "image/heic")
    storage.presign_download("uploads/a/p.heic")
    monkeypatch.setattr(photos, "to_jpeg", lambda data: pytest.fail("converted twice"))
    assert storage.presign_download("uploads/a/p.heic").endswith("p.heic.jpg")


def test_a_see_through_tiff_gets_a_white_background(stored):
    stored["uploads/b/scan.tiff"] = (_photo("TIFF", (40, 30), "RGBA", (0, 0, 0, 0)), "image/tiff")
    storage.presign_download("uploads/b/scan.tiff")
    with Image.open(io.BytesIO(stored["uploads/b/scan.tiff.jpg"][0])) as copy:
        assert copy.getpixel((5, 5)) == (255, 255, 255)


@pytest.mark.parametrize("key", ["uploads/c/photo.jpg", "uploads/c/photo.PNG", "uploads/c/report.pdf"])
def test_files_every_browser_shows_are_linked_as_they_are(stored, key):
    assert storage.presign_download(key) == f"https://storage.test/{key}"
    assert stored == {}


def test_a_photo_that_cant_be_read_is_linked_as_it_is(stored):
    stored["uploads/d/broken.heic"] = (b"not a photo", "image/heic")
    assert storage.presign_download("uploads/d/broken.heic") == "https://storage.test/uploads/d/broken.heic"


def test_the_copy_is_made_right_after_the_upload(client, stored):
    user = User(full_name="SA", email="sa@x.com", role="SA")
    user.set_password("Password@123")
    db.session.add(user)
    db.session.commit()
    token = client.post("/api/auth/login", json={"email": "sa@x.com", "password": "Password@123"}).get_json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    stored["uploads/e/483924.heic"] = (_photo("HEIF", (800, 600)), "image/heic")

    r = client.post("/api/uploads/viewable", headers=h, json={"path": "uploads/e/483924.heic"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["view_src"] == "https://storage.test/uploads/e/483924.heic.jpg"
    assert "uploads/e/483924.heic.jpg" in stored
    # a JPEG needs nothing; and only uploads are looked at
    assert client.post("/api/uploads/viewable", headers=h, json={"path": "uploads/e/x.jpg"}).get_json()["view_src"] is None
    assert client.post("/api/uploads/viewable", headers=h, json={"path": "secrets/x.heic"}).status_code == 400
    from flask import g
    g.pop("current_user", None)   # (the test's app context outlives a request: forget who was logged in)
    assert client.post("/api/uploads/viewable", json={"path": "uploads/e/483924.heic"}).status_code == 401


def test_convert_photos_makes_the_missing_copies(app, stored):
    db.session.add_all([Organisation(name="A", org_code="A", logo_url="uploads/f/logo.HEIC"),
                        Organisation(name="B", org_code="B", logo_url="uploads/f/logo.png"),
                        Organisation(name="C", org_code="C", logo_url="https://elsewhere/logo.heic")])
    db.session.commit()
    stored["uploads/f/logo.HEIC"] = (_photo("HEIF", (200, 200)), "image/heic")
    said = []

    assert photos.stored_photos() == ["uploads/f/logo.HEIC"]
    assert photos.convert_all(said.append, dry_run=True) == 0
    assert "uploads/f/logo.HEIC.jpg" not in stored                    # a dry run makes nothing
    assert photos.convert_all(said.append) == 0
    assert "uploads/f/logo.HEIC.jpg" in stored
    photos._ready.clear()
    photos.convert_all(said.append)                                    # safe to rerun
    assert said[-1].startswith("Made 0 JPEG copies; 1 already had one")
    assert db.session.get(Organisation, db.session.query(Organisation.id).filter_by(org_code="A").scalar()).logo_url \
        == "uploads/f/logo.HEIC"                                       # the record is left as it was
