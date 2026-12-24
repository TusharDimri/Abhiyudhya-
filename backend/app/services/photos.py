"""Photos every browser can show.

Phones save photos as HEIC / HEIF (every iPhone, many Android phones), and
Chrome, Edge and Firefox can't display those - only Safari can; TIFF is the
same. Such a photo gets a JPEG copy, stored beside it as `<its key>.jpg`, and
every link to the photo (storage.presign_download) opens the copy. The
original is kept as it was uploaded: never changed, never removed, still the
one the record names.

The copy is made right after the upload (POST /uploads/viewable). A photo
from before then gets one the first time it is opened, or ahead of time with
`flask convert-photos`.
"""
import io
import logging

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from app.services import storage

register_heif_opener()   # Pillow reads HEIC / HEIF too
log = logging.getLogger(__name__)

# the endings of photos only Safari shows
NEEDS_COPY = (".heic", ".heif", ".hif", ".tif", ".tiff")
# the copy: as the browser shrinks a photo before uploading it (frontend lib/upload.js)
MAX_SIDE = 1600
QUALITY = 82

_ready = set()   # copies this process already knows are stored


def needs_copy(key):
    return isinstance(key, str) and key.lower().endswith(NEEDS_COPY)


def copy_key(key):
    return f"{key}.jpg"


def to_jpeg(data):
    """A photo's bytes, any format Pillow reads, as a JPEG: the right way up,
    at most MAX_SIDE across, its EXIF (when it was taken, the camera) kept."""
    with Image.open(io.BytesIO(data)) as src:
        img = ImageOps.exif_transpose(src)
        exif = img.getexif()
        if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
            img = img.convert("RGBA")
            flat = Image.new("RGB", img.size, "white")   # see-through parts would turn black
            flat.paste(img, mask=img.getchannel("A"))
            img = flat
        elif img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        try:
            img.save(out, "JPEG", quality=QUALITY, optimize=True, exif=exif)
        except ValueError:   # EXIF too big for a JPEG's header: the picture without it
            out = io.BytesIO()
            img.save(out, "JPEG", quality=QUALITY, optimize=True)
        return out.getvalue()


def make_copy(key):
    """The JPEG copy of a photo that needs one, made now unless it is already
    stored. Returns the copy's key; raises if the photo can't be read."""
    target = copy_key(key)
    if target in _ready:
        return target
    if not storage.exists(target):
        storage.write(target, to_jpeg(storage.read(key)), "image/jpeg")
    _ready.add(target)
    return target


def stored_photos():
    """Every stored photo that needs a copy: the keys in any `..._url` column."""
    from sqlalchemy import String, func, or_, select
    from app.extensions import db
    keys = set()
    for table in db.metadata.sorted_tables:
        for col in table.columns:
            if not (col.name.endswith("_url") and isinstance(col.type, String)):
                continue
            low = func.lower(col)
            rows = db.session.execute(select(col).where(or_(*[low.like(f"%{end}") for end in NEEDS_COPY])))
            keys.update(v for (v,) in rows if v and not v.startswith("http"))   # (a pasted link isn't ours)
    return sorted(keys)


def convert_all(echo, dry_run=False):
    """`flask convert-photos`: a copy of each stored photo that needs one and
    hasn't got it. Returns how many couldn't be converted."""
    keys = stored_photos()
    echo(f"{len(keys)} stored photo(s) in a format only Safari shows.")
    made = had = failed = 0
    for key in keys:
        if storage.exists(copy_key(key)):
            had += 1
            continue
        if dry_run:
            echo(f"  needs a copy: {key}")
            continue
        try:
            make_copy(key)
            made += 1
        except Exception as exc:
            failed += 1
            echo(f"  couldn't convert {key}: {exc}")
    if dry_run:
        echo(f"{had} already have their JPEG copy; {len(keys) - had} would get one. (Dry run: nothing made.)")
    else:
        echo(f"Made {made} JPEG cop{'y' if made == 1 else 'ies'}; {had} already had one; {failed} couldn't be converted.")
    return failed


def viewable_key(key):
    """What a browser should be sent for this file: a photo's JPEG copy where
    it needs one, otherwise the key itself. Never raises - a photo that can't
    be converted is sent as it is (Safari still shows it)."""
    if not needs_copy(key):
        return key
    try:
        return make_copy(key)
    except Exception:  # unreadable, or storage unreachable: no worse than before
        log.warning("No JPEG copy of %s", key, exc_info=True)
        return key
