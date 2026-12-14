"""Full backups that work across databases (SQLite on the PC, Postgres online).

A backup is one .zip:
    crm-backup.json   every table's rows (dates as ISO text, binary data as base64)
    uploads/...       job photos and documents
Restoring is only allowed into an empty CRM (the first-run setup page), so nothing gets overwritten.
"""
import base64
import io
import json
import os
import zipfile
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, LargeBinary, select, text

from . import db

FORMAT = "rbn-crm-backup"
VERSION = 1


class BackupError(Exception):
    pass


def _encode(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$b64": base64.b64encode(bytes(value)).decode()}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _decode(value, coltype):
    if value is None:
        return None
    if isinstance(value, dict) and "$b64" in value:
        return base64.b64decode(value["$b64"])
    if isinstance(coltype, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(coltype, Date):
        return date.fromisoformat(value)
    if isinstance(coltype, Boolean):
        return bool(value)
    if isinstance(coltype, Integer):
        return int(value)
    if isinstance(coltype, Float):
        return float(value)
    if isinstance(coltype, LargeBinary) and isinstance(value, str):
        return base64.b64decode(value)
    return value


def export_zip(upload_root):
    data = {"format": FORMAT, "version": VERSION, "created": datetime.utcnow().isoformat(), "tables": {}}
    for table in db.metadata.sorted_tables:
        rows = db.session.execute(select(table)).mappings().all()
        data["tables"][table.name] = [{k: _encode(v) for k, v in r.items()} for r in rows]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("crm-backup.json", json.dumps(data))
        if upload_root and os.path.isdir(upload_root):
            for folder, _, files in os.walk(upload_root):
                for name in files:
                    full = os.path.join(folder, name)
                    rel = os.path.relpath(full, upload_root).replace(os.sep, "/")
                    z.write(full, f"uploads/{rel}", compress_type=zipfile.ZIP_STORED)  # photos are already compressed
    return buf.getvalue()


def is_empty():
    from .models import User

    return User.query.count() == 0


def import_zip(fileobj, upload_root):
    """Load a backup into an empty database. Returns a summary dict."""
    if not is_empty():
        raise BackupError("This CRM already has data, so a backup can't be restored into it.")
    try:
        z = zipfile.ZipFile(fileobj)
    except zipfile.BadZipFile:
        raise BackupError("That file isn't a CRM backup (.zip).")
    with z:
        try:
            data = json.loads(z.read("crm-backup.json"))
        except KeyError:
            raise BackupError("That zip doesn't contain a CRM backup.")
        if data.get("format") != FORMAT:
            raise BackupError("That zip doesn't contain a CRM backup.")

        # clear anything created automatically before restoring (e.g. default stages on an empty install)
        for table in reversed(db.metadata.sorted_tables):
            db.session.execute(table.delete())

        counts = {}
        for table in db.metadata.sorted_tables:
            rows = data["tables"].get(table.name, [])
            if not rows:
                continue
            cols = {c.name: c.type for c in table.columns}
            clean = [{k: _decode(v, cols[k]) for k, v in r.items() if k in cols} for r in rows]
            for i in range(0, len(clean), 500):
                db.session.execute(table.insert(), clean[i:i + 500])
            counts[table.name] = len(clean)
        db.session.flush()

        if db.engine.dialect.name == "postgresql":
            for table in db.metadata.sorted_tables:
                if "id" in table.columns and counts.get(table.name):
                    db.session.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('\"{table.name}\"', 'id'), "
                        f"(SELECT MAX(id) FROM \"{table.name}\"))"))
        db.session.commit()

        files = 0
        root = os.path.realpath(upload_root)
        for name in z.namelist():
            if not name.startswith("uploads/") or name.endswith("/"):
                continue
            dest = os.path.realpath(os.path.join(root, name[len("uploads/"):]))
            if not dest.startswith(root + os.sep):
                continue  # ignore anything trying to escape the uploads folder
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(name) as src, open(dest, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
            files += 1
    return {"tables": counts, "files": files}
