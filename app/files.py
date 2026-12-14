"""Job photos and documents, stored as files next to the database (instance/uploads).

Photos are resized to at most 2000px on the long side (phone photos go from ~4 MB
to ~400 KB) and get a 480px thumbnail. Documents are stored as uploaded.
"""
import io
import os
import uuid

from flask import current_app

MAX_PHOTO_PX = 2000
THUMB_PX = 480
DOC_TYPES = {
    "application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp", "image/heic", "image/heif",
    "application/msword", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/plain", "text/csv", "application/zip", "application/octet-stream",
}
BLOCKED_EXT = {".exe", ".bat", ".cmd", ".com", ".js", ".vbs", ".ps1", ".msi", ".scr", ".html", ".htm", ".svg"}


class UploadError(Exception):
    pass


def upload_root():
    root = current_app.config.get("UPLOAD_FOLDER") or os.path.join(current_app.instance_path, "uploads")
    os.makedirs(root, exist_ok=True)
    return root


def abs_path(rel):
    root = os.path.realpath(upload_root())
    path = os.path.realpath(os.path.join(root, rel))
    if not path.startswith(root + os.sep):
        raise UploadError("Bad file path")
    return path


def _job_dir(job_id):
    rel = f"job-{job_id}"
    os.makedirs(os.path.join(upload_root(), rel), exist_ok=True)
    return rel


def _ext(filename):
    return os.path.splitext(filename or "")[1].lower()


def _try_image(data):
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        return ImageOps.exif_transpose(im)
    except Exception:
        return None


def _save_jpeg(im, path, max_px, quality):
    from PIL import Image

    im = im.copy()
    if im.mode not in ("RGB", "L"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        if im.mode in ("RGBA", "LA") or "transparency" in im.info:
            bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
    im.thumbnail((max_px, max_px))
    im.save(path, "JPEG", quality=quality, optimize=True)


def save_upload(storage, job_id, kind):
    """storage: werkzeug FileStorage. Returns dict of JobFile fields."""
    name = os.path.basename(storage.filename or "file")
    ext = _ext(name)
    if ext in BLOCKED_EXT:
        raise UploadError(f"{name}: that type of file can't be uploaded.")
    data = storage.read()
    if not data:
        raise UploadError(f"{name} is empty.")
    rel_dir = _job_dir(job_id)
    key = uuid.uuid4().hex
    out = {"original_name": name, "size": len(data), "mime": storage.mimetype or "application/octet-stream"}

    im = _try_image(data) if (kind == "photo" or (storage.mimetype or "").startswith("image/")) else None
    if kind == "photo":
        if im is None:
            raise UploadError(f"{name} isn't a photo this app can read. Use JPG or PNG "
                              "(iPhone: Settings → Camera → Formats → Most Compatible).")
        stored = f"{rel_dir}/{key}.jpg"
        _save_jpeg(im, abs_path(stored), MAX_PHOTO_PX, 85)
        out.update(stored_name=stored, mime="image/jpeg", size=os.path.getsize(abs_path(stored)))
    else:
        if storage.mimetype not in DOC_TYPES and ext not in (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".jpg",
                                                              ".jpeg", ".png", ".txt", ".csv", ".zip", ".esx"):
            raise UploadError(f"{name}: that type of file can't be uploaded.")
        stored = f"{rel_dir}/{key}{ext or '.bin'}"
        with open(abs_path(stored), "wb") as f:
            f.write(data)
        out["stored_name"] = stored
    if im is not None:
        thumb = f"{rel_dir}/{key}_t.jpg"
        _save_jpeg(im, abs_path(thumb), THUMB_PX, 78)
        out["thumb_name"] = thumb
    return out


def delete_stored(jobfile):
    for rel in (jobfile.stored_name, jobfile.thumb_name):
        if not rel:
            continue
        try:
            os.remove(abs_path(rel))
        except (OSError, UploadError):
            pass


def read_bytes(rel):
    with open(abs_path(rel), "rb") as f:
        return f.read()
