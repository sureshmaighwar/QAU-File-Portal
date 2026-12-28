"""
Resilient File Storage Helper (Local Disk + MongoDB GridFS Fallback).
Fixes HTTP 500 errors on serverless / read-only filesystems (e.g. Vercel) where writing to
`static/uploads/` raises OSError [Errno 30] Read-only file system, while keeping local
development unchanged when disk is writable.

Behavior:
- If `STORAGE_BACKEND=gridfs` env var is set, OR local disk is read-only / Vercel env (`VERCEL=1`),
  files are validated with the exact same extension, size, and magic-byte rules and persisted
  in MongoDB GridFS (`fs.files` / `fs.chunks`) so uploads survive restarts and redeploys.
- On download/stream, checks GridFS metadata first (if `storage == 'gridfs'` or `gridfs_id`),
  otherwise falls back to local disk with `safe_resolve_upload_path`.
"""

import io
import os
import uuid
from datetime import datetime, timezone
from flask import Response, send_from_directory, abort
from werkzeug.utils import secure_filename
import gridfs
from database import get_db, to_object_id
from services.security_utils import validate_magic_bytes, safe_resolve_upload_path


MIME_MAP = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "txt": "text/plain; charset=utf-8",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _should_use_gridfs():
    mode = (os.getenv("STORAGE_BACKEND") or "").strip().lower()
    if mode == "gridfs":
        return True
    if mode == "local":
        return False
    # Auto-detect Vercel serverless environment (read-only filesystem)
    if os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
        return True
    return False


def _save_to_gridfs(content, unique_name, safe_orig, ext, file_size, uploader_id, uploader_name, category):
    db = get_db()
    fs = gridfs.GridFS(db)
    content_type = MIME_MAP.get(ext, "application/octet-stream")
    file_id = fs.put(
        content,
        filename=unique_name,
        content_type=content_type,
        metadata={
            "original_name": safe_orig,
            "file_type": ext,
            "category": category,
            "uploader_id": str(uploader_id) if uploader_id else None,
        },
    )
    return {
        "filename": unique_name,
        "original_name": safe_orig,
        "file_type": ext,
        "file_size": file_size,
        "storage": "gridfs",
        "gridfs_id": str(file_id),
        "uploader_id": uploader_id,
        "uploader_name": uploader_name or "",
        "uploaded_at": datetime.now(timezone.utc),
    }


def save_uploaded_file(
    file_storage,
    upload_dir,
    allowed_extensions,
    max_size_bytes,
    uploader_id=None,
    uploader_name=None,
    category="general",
):
    """
    Validates and saves an uploaded file either to local disk or MongoDB GridFS
    (automatic fallback on Vercel / read-only filesystems).
    Returns: (success: bool, metadata_dict or None, error_message or None)
    """
    if not file_storage or not file_storage.filename or not file_storage.filename.strip():
        return False, None, "Empty filename."

    raw_name = file_storage.filename.strip()
    if "." not in raw_name:
        return False, None, f"File '{raw_name}' is missing a valid extension."

    ext = raw_name.rsplit(".", 1)[1].lower()
    if ext not in allowed_extensions:
        return False, None, f"File '{raw_name}' has an unsupported extension (.{ext})."

    safe_orig = secure_filename(raw_name) or f"file.{ext}"

    stream = file_storage.stream
    try:
        stream.seek(0)
    except Exception:
        pass
    content = stream.read(max_size_bytes + 1)
    file_size = len(content)

    if file_size == 0:
        return False, None, f"File '{safe_orig}' is empty (0 bytes)."
    if file_size > max_size_bytes:
        max_mb = round(max_size_bytes / (1024 * 1024), 1)
        return False, None, f"File '{safe_orig}' exceeds the maximum allowed size of {max_mb} MB."

    if not validate_magic_bytes(content[:64], ext):
        return False, None, f"File '{safe_orig}' failed content signature verification for .{ext} format."

    unique_name = f"{uuid.uuid4().hex[:12]}_{safe_orig}"

    if _should_use_gridfs():
        try:
            meta = _save_to_gridfs(content, unique_name, safe_orig, ext, file_size, uploader_id, uploader_name, category)
            return True, meta, None
        except Exception as e:
            return False, None, f"Could not store file in database storage: {e}"

    # Try local disk first; gracefully fall back to GridFS if filesystem is read-only
    try:
        os.makedirs(upload_dir, exist_ok=True)
        real_dir = os.path.realpath(upload_dir)
        save_path = os.path.realpath(os.path.join(real_dir, unique_name))
        if not save_path.startswith(real_dir + os.sep):
            return False, None, "Invalid file storage path."
        with open(save_path, "wb") as fp:
            fp.write(content)
        return True, {
            "filename": unique_name,
            "original_name": safe_orig,
            "file_type": ext,
            "file_size": file_size,
            "storage": "local",
            "uploader_id": uploader_id,
            "uploader_name": uploader_name or "",
            "uploaded_at": datetime.now(timezone.utc),
        }, None
    except OSError:
        try:
            meta = _save_to_gridfs(content, unique_name, safe_orig, ext, file_size, uploader_id, uploader_name, category)
            return True, meta, None
        except Exception as e:
            return False, None, f"Filesystem is read-only and GridFS fallback failed: {e}"


def delete_uploaded_file(file_meta, upload_dir):
    """Safely removes a previously saved file during error cleanup."""
    if not file_meta:
        return
    if file_meta.get("storage") == "gridfs" and file_meta.get("gridfs_id"):
        try:
            db = get_db()
            fs = gridfs.GridFS(db)
            oid = to_object_id(file_meta["gridfs_id"])
            if oid and fs.exists(oid):
                fs.delete(oid)
        except Exception:
            pass
        return
    filename = file_meta.get("filename")
    if filename:
        safe_name = safe_resolve_upload_path(upload_dir, filename)
        if safe_name:
            try:
                os.remove(os.path.join(upload_dir, safe_name))
            except OSError:
                pass


def serve_uploaded_file(file_meta, upload_dir, as_attachment=True, download_name=None, mimetype=None):
    """
    Serves a stored file from MongoDB GridFS (if stored there) or from local disk.
    Always applies X-Content-Type-Options: nosniff.
    """
    if not file_meta or not file_meta.get("filename"):
        abort(404)

    filename = file_meta["filename"]
    out_name = secure_filename(download_name or file_meta.get("original_name") or filename) or filename
    ext = (file_meta.get("file_type") or (filename.rsplit(".", 1)[-1] if "." in filename else "")).lower()
    mime = mimetype or MIME_MAP.get(ext, "application/octet-stream")

    if file_meta.get("storage") == "gridfs" or file_meta.get("gridfs_id"):
        oid = to_object_id(file_meta.get("gridfs_id"))
        db = get_db()
        fs = gridfs.GridFS(db)
        grid_out = None
        if oid and fs.exists(oid):
            grid_out = fs.get(oid)
        else:
            grid_out = fs.find_one({"filename": filename})
        if not grid_out:
            abort(404)
        data = grid_out.read()
        disposition = "attachment" if as_attachment else "inline"
        resp = Response(io.BytesIO(data), mimetype=mime, direct_passthrough=False)
        resp.headers["Content-Disposition"] = f'{disposition}; filename="{out_name}"'
        resp.headers["Content-Length"] = str(len(data))
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    safe_name = safe_resolve_upload_path(upload_dir, filename)
    if not safe_name:
        # Check GridFS as fallback if record was migrated or served from another instance
        db = get_db()
        fs = gridfs.GridFS(db)
        grid_out = fs.find_one({"filename": filename})
        if grid_out:
            data = grid_out.read()
            disposition = "attachment" if as_attachment else "inline"
            resp = Response(io.BytesIO(data), mimetype=mime, direct_passthrough=False)
            resp.headers["Content-Disposition"] = f'{disposition}; filename="{out_name}"'
            resp.headers["Content-Length"] = str(len(data))
            resp.headers["X-Content-Type-Options"] = "nosniff"
            return resp
        abort(404)

    resp = send_from_directory(
        upload_dir,
        safe_name,
        as_attachment=as_attachment,
        download_name=out_name if as_attachment else None,
        mimetype=mime,
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
