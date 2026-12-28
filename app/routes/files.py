import io
import zipfile
from datetime import datetime

from flask import Blueprint, Response, abort, flash, redirect, request, send_file, url_for
from flask_login import current_user, login_required

from .. import db
from ..files import UploadError, abs_path, delete_stored, read_bytes, save_upload
from ..models import DOC_CATEGORIES, PHOTO_ALBUMS, Job, JobFile
from . import form_str

bp = Blueprint("files", __name__)


def _tab_url(job, kind):
    return url_for("jobs.show", jid=job.id, tab="photos" if kind == "photo" else "documents")


@bp.route("/jobs/<int:jid>/files", methods=["POST"])
@login_required
def upload(jid):
    job = db.session.get(Job, jid) or abort(404)
    kind = "photo" if request.form.get("kind") == "photo" else "doc"
    category = form_str("category") or ("Other" if kind == "doc" else "Before")
    caption = form_str("caption")
    saved, errors = 0, []
    for storage in request.files.getlist("files"):
        if not storage or not storage.filename:
            continue
        try:
            info = save_upload(storage, job.id, kind)
        except UploadError as e:
            errors.append(str(e))
            continue
        job.files.append(JobFile(kind=kind, category=category, caption=caption,
                                 uploaded_by_id=current_user.id, **info))
        saved += 1
    if saved and request.headers.get("X-Requested-With") == "fetch":
        # the camera uploads one shot at a time; log once per album per minute instead of per photo
        recent = [e for e in job.events[:5] if e.kind == "file" and f"to {category}" in (e.text or "")
                  and (datetime.utcnow() - e.created_at).total_seconds() < 120]
        if recent:
            n = int((recent[0].text.split()[1]) if recent[0].text.split()[1].isdigit() else 1) + saved
            recent[0].text = f"Added {n} photos to {category}"
        else:
            job.log("file", f"Added {saved} photo{'s' if saved != 1 else ''} to {category}", current_user)
        db.session.commit()
        return {"ok": True, "saved": saved, "errors": errors}
    if saved:
        what = "photo" if kind == "photo" else "document"
        job.log("file", f"Added {saved} {what}{'' if saved == 1 else 's'} to {category}", current_user)
        db.session.commit()
        flash(f"Uploaded {saved} {what}{'' if saved == 1 else 's'}.", "ok")
    for e in errors:
        flash(e, "error")
    if not saved and not errors:
        flash("Choose at least one file.", "error")
    return redirect(_tab_url(job, kind))


def _get(fid):
    return db.session.get(JobFile, fid) or abort(404)


@bp.route("/files/<int:fid>")
@login_required
def view(fid):
    f = _get(fid)
    try:
        path = abs_path(f.stored_name)
    except UploadError:
        abort(404)
    download = request.args.get("download") == "1"
    return send_file(path, mimetype=f.mime, as_attachment=download, download_name=f.original_name,
                     max_age=3600)


@bp.route("/files/<int:fid>/thumb")
@login_required
def thumb(fid):
    f = _get(fid)
    if not f.thumb_name:
        abort(404)
    return send_file(abs_path(f.thumb_name), mimetype="image/jpeg", max_age=86400)


@bp.route("/files/<int:fid>/edit", methods=["POST"])
@login_required
def edit(fid):
    f = _get(fid)
    f.caption = form_str("caption")
    cat = form_str("category")
    if cat and cat in (PHOTO_ALBUMS if f.kind == "photo" else DOC_CATEGORIES):
        f.category = cat
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return {"ok": True}
    return redirect(_tab_url(f.job, f.kind))


@bp.route("/files/<int:fid>/delete", methods=["POST"])
@login_required
def delete(fid):
    f = _get(fid)
    job, kind = f.job, f.kind
    delete_stored(f)
    job.log("file", f"Deleted {'photo' if kind == 'photo' else 'document'} {f.original_name}", current_user)
    from ..models import Estimate

    Estimate.query.filter_by(scope_file_id=f.id).update({"scope_file_id": None})
    db.session.delete(f)
    db.session.commit()
    flash("Deleted.", "ok")
    return redirect(_tab_url(job, kind))


@bp.route("/jobs/<int:jid>/photos.zip")
@login_required
def photos_zip(jid):
    job = db.session.get(Job, jid) or abort(404)
    album = request.args.get("album")
    photos = [p for p in job.photos if not album or p.category == album]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for i, p in enumerate(reversed(photos), 1):
            try:
                z.writestr(f"{p.category or 'Photos'}/{i:03d}.jpg", read_bytes(p.stored_name))
            except OSError:
                continue
    name = "".join(c for c in f"{job.customer.last_name or 'job'}-{album or 'photos'}" if c.isalnum() or c in "-_")
    return Response(buf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


@bp.route("/jobs/<int:jid>/photo-report")
@login_required
def photo_report(jid):
    """Branded PDF of the job's photos with captions — handy for adjusters and homeowners."""
    from ..pdf import PdfError, data_uri, html_to_pdf, render_photo_report

    job = db.session.get(Job, jid) or abort(404)
    album = request.args.get("album")
    photos = [p for p in reversed(job.photos) if not album or p.category == album]
    if not photos:
        flash("There are no photos to put in a report.", "error")
        return redirect(url_for("jobs.show", jid=job.id, tab="photos"))
    items = []
    for p in photos:
        try:
            items.append((p, data_uri(read_bytes(p.stored_name), "image/jpeg")))
        except OSError:
            continue
    try:
        pdf = html_to_pdf(render_photo_report(job, items, album))
    except PdfError as e:
        flash(str(e), "error")
        return redirect(url_for("jobs.show", jid=job.id, tab="photos"))
    name = "".join(c for c in f"Photo-Report-{job.customer.last_name or job.id}" if c.isalnum() or c in "-_")
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="{name}.pdf"'})


@bp.route("/jobs/<int:jid>/camera")
@login_required
def camera(jid):
    """Full-screen camera: snap photos one after another, tagged to an album, uploaded as you go."""
    from flask import render_template

    job = db.session.get(Job, jid) or abort(404)
    return render_template("jobs/camera.html", job=job, albums=PHOTO_ALBUMS,
                           album=request.args.get("album") if request.args.get("album") in PHOTO_ALBUMS else "Before")
