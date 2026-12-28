import os
from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, abort, send_from_directory, current_app
)
from flask_login import login_required, current_user
from pymongo import ASCENDING
from config import Config
from database import get_db
from services.pagination_service import parse_pagination_params
from services.security_utils import safe_redirect_target
from services.file_storage import save_uploaded_file, delete_uploaded_file, serve_uploaded_file
from services.audit_service import log_audit_event
from services.official_notification_service import (
    can_user_create_official_notification,
    can_user_manage_official_notification,
    can_user_view_official_notification,
    create_official_notification,
    edit_official_notification,
    archive_official_notification,
    list_official_notifications_paginated
)

official_notifications_bp = Blueprint(
    "official_notifications",
    __name__,
    url_prefix="/official-notifications"
)


def _get_official_notifications_upload_dir():
    base_upload_dir = current_app.config.get("UPLOAD_BASE_DIR") or os.path.join(current_app.root_path, "static", "uploads")
    return os.path.join(base_upload_dir, "official_notifications")


@official_notifications_bp.route("/")
@login_required
def list_notifications():
    """
    Lists Official Notifications authorized for the current user,
    supporting search, scope, department (for Super Admin), date range,
    published/archived view, and server-side pagination.
    """
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    view_mode = request.args.get("view", "active").strip().lower()
    search = request.args.get("search", "").strip()
    scope_filter = request.args.get("scope", "").strip().lower()
    department_filter = request.args.get("department_id", "").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()

    can_create, create_reason = can_user_create_official_notification(current_user, db=db)

    # Only authorized managers can view archived official notifications
    can_view_archived = current_user.role in ("super_admin", "hod") or can_create
    if view_mode == "archived" and not can_view_archived:
        view_mode = "active"

    # Non-super-admin cannot filter across arbitrary departments
    if current_user.role != "super_admin":
        department_filter = ""

    items, pagination_meta = list_official_notifications_paginated(
        user=current_user,
        view_mode=view_mode,
        search=search,
        scope_filter=scope_filter,
        department_filter=department_filter,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size
    )

    manage_map = {}
    for item in items:
        manage_map[item["notification_id"]] = can_user_manage_official_notification(current_user, item, db=db)

    departments = []
    if current_user.role == "super_admin":
        departments = list(db.departments.find({"is_active": True}).sort("name", ASCENDING))

    return render_template(
        "official_notifications/list.html",
        notifications=items,
        pagination=pagination_meta,
        manage_map=manage_map,
        can_create=can_create,
        create_reason=create_reason,
        can_view_archived=can_view_archived,
        departments=departments,
        view_mode=view_mode,
        search=search,
        scope_filter=scope_filter,
        department_filter=department_filter,
        date_from=date_from,
        date_to=date_to
    )


@official_notifications_bp.route("/create", methods=["GET", "POST"])
@login_required
def create():
    """
    Create & directly publish an Official Notification (PDF).
    - Super Admin: university-wide or selected departments
    - HOD: own department
    - Dept Admin: own department ONLY if prior HOD permission is granted
    - Faculty / Staff / Student: blocked (403)
    """
    db = get_db()
    can_create, reason = can_user_create_official_notification(current_user, db=db)
    if not can_create:
        log_audit_event(
            action="unauthorized_official_notification_create",
            resource_type="official_notification",
            resource_id="new",
            user=current_user,
            new_state="blocked",
            remarks=reason or "Unauthorized attempt to create Official Notification."
        )
        abort(403, description=reason or "You are not authorized to create Official Notifications.")

    departments = list(db.departments.find({"is_active": True}).sort("name", ASCENDING))
    own_dept = current_user.get_department() if current_user.role != "super_admin" else None

    if request.method == "POST":
        subject = request.form.get("subject", "").strip()
        if current_user.role == "super_admin":
            requested_scope = request.form.get("scope", "university").strip()
            target_dept_ids = request.form.getlist("target_department_ids")
        else:
            requested_scope = "department"
            target_dept_ids = []

        pdf_storage = request.files.get("pdf_file")
        if not pdf_storage or not pdf_storage.filename or not pdf_storage.filename.strip():
            flash("Please upload a valid PDF notification document.", "danger")
            return render_template(
                "official_notifications/create.html",
                departments=departments,
                own_dept=own_dept,
                form_data=request.form,
                max_mb=int(Config.MAX_OFFICIAL_NOTIFICATION_SIZE / (1024 * 1024))
            )

        ok_file, pdf_meta, file_err = save_uploaded_file(
            file_storage=pdf_storage,
            upload_dir=_get_official_notifications_upload_dir(),
            allowed_extensions={"pdf"},
            max_size_bytes=Config.MAX_OFFICIAL_NOTIFICATION_SIZE,
            uploader_id=current_user.id,
            uploader_name=current_user.full_name,
            category="official_notification"
        )
        if not ok_file:
            flash(file_err or "Invalid PDF file.", "danger")
            return render_template(
                "official_notifications/create.html",
                departments=departments,
                own_dept=own_dept,
                form_data=request.form,
                max_mb=int(Config.MAX_OFFICIAL_NOTIFICATION_SIZE / (1024 * 1024))
            )

        ok, doc, err = create_official_notification(
            publisher_user=current_user,
            subject=subject,
            pdf_meta=pdf_meta,
            requested_scope=requested_scope,
            target_department_ids=target_dept_ids
        )
        if not ok:
            # Clean up uploaded orphan file if DB creation validation failed
            delete_uploaded_file(pdf_meta, _get_official_notifications_upload_dir())
            flash(err or "Failed to publish Official Notification.", "danger")
            return render_template(
                "official_notifications/create.html",
                departments=departments,
                own_dept=own_dept,
                form_data=request.form,
                max_mb=int(Config.MAX_OFFICIAL_NOTIFICATION_SIZE / (1024 * 1024))
            )

        flash(f"Official Notification {doc['notification_id']} published successfully.", "success")
        return redirect(url_for("official_notifications.view", notification_id=doc["notification_id"]))

    return render_template(
        "official_notifications/create.html",
        departments=departments,
        own_dept=own_dept,
        form_data={},
        max_mb=int(Config.MAX_OFFICIAL_NOTIFICATION_SIZE / (1024 * 1024))
    )


@official_notifications_bp.route("/view/<enc_off_notif:notification_id>")
@login_required
def view(notification_id):
    """Dedicated Official Notification detail & embedded original PDF viewer page."""
    db = get_db()
    clean_id = (notification_id or "").strip().upper()
    notif = db.official_notifications.find_one({"notification_id": clean_id})
    if not notif:
        abort(404)

    if not can_user_view_official_notification(current_user, notif, db=db):
        log_audit_event(
            action="unauthorized_official_notification_access",
            resource_type="official_notification",
            resource_id=clean_id,
            user=current_user,
            new_state="blocked",
            remarks="Unauthorized attempt to view Official Notification."
        )
        abort(403, description="You do not have permission to view this Official Notification.")

    can_manage = can_user_manage_official_notification(current_user, notif, db=db)
    return render_template(
        "official_notifications/view.html",
        notif=notif,
        can_manage=can_manage
    )


@official_notifications_bp.route("/file/<enc_off_notif:notification_id>")
@login_required
def view_pdf_inline(notification_id):
    """Streams the original uploaded PDF inline inside the browser viewer."""
    db = get_db()
    clean_id = (notification_id or "").strip().upper()
    notif = db.official_notifications.find_one({"notification_id": clean_id})
    if not notif:
        abort(404)

    if not can_user_view_official_notification(current_user, notif, db=db):
        log_audit_event(
            action="unauthorized_official_notification_stream",
            resource_type="official_notification",
            resource_id=clean_id,
            user=current_user,
            new_state="blocked",
            remarks="Unauthorized attempt to stream Official Notification PDF."
        )
        abort(403)

    pdf_meta = notif.get("pdf_file") or {}
    upload_dir = _get_official_notifications_upload_dir()
    return serve_uploaded_file(pdf_meta, upload_dir, as_attachment=False, mimetype="application/pdf")


@official_notifications_bp.route("/download/<enc_off_notif:notification_id>")
@login_required
def download(notification_id):
    """Downloads the original uploaded PDF file after backend authorization checks."""
    db = get_db()
    clean_id = (notification_id or "").strip().upper()
    notif = db.official_notifications.find_one({"notification_id": clean_id})
    if not notif:
        abort(404)

    if not can_user_view_official_notification(current_user, notif, db=db):
        log_audit_event(
            action="unauthorized_official_notification_download",
            resource_type="official_notification",
            resource_id=clean_id,
            user=current_user,
            new_state="blocked",
            remarks="Unauthorized attempt to download Official Notification PDF."
        )
        abort(403, description="You do not have permission to download this Official Notification.")

    pdf_meta = notif.get("pdf_file") or {}
    upload_dir = _get_official_notifications_upload_dir()
    log_audit_event(
        action="official_notification_downloaded",
        resource_type="official_notification",
        resource_id=clean_id,
        user=current_user,
        department_id=notif.get("department_id"),
        department_name=notif.get("department_name"),
        remarks=f"Downloaded Official Notification PDF: {pdf_meta.get('original_name') or clean_id}"
    )

    download_name = pdf_meta.get("original_name") or f"{clean_id}.pdf"
    return serve_uploaded_file(pdf_meta, upload_dir, as_attachment=True, download_name=download_name, mimetype="application/pdf")


@official_notifications_bp.route("/edit/<enc_off_notif:notification_id>", methods=["GET", "POST"])
@login_required
def edit(notification_id):
    """Edit metadata (and optionally replace PDF while preserving existing PDF if omitted)."""
    db = get_db()
    clean_id = (notification_id or "").strip().upper()
    notif = db.official_notifications.find_one({"notification_id": clean_id})
    if not notif:
        abort(404)

    if not can_user_manage_official_notification(current_user, notif, db=db):
        abort(403, description="You are not authorized to edit this Official Notification.")

    departments = list(db.departments.find({"is_active": True}).sort("name", ASCENDING))

    if request.method == "POST":
        subject = request.form.get("subject", "").strip()
        requested_scope = request.form.get("scope", "").strip() if current_user.role == "super_admin" else None
        target_dept_ids = request.form.getlist("target_department_ids") if current_user.role == "super_admin" else None

        new_pdf_meta = None
        pdf_storage = request.files.get("pdf_file")
        if pdf_storage and pdf_storage.filename and pdf_storage.filename.strip():
            ok_file, new_pdf_meta, file_err = save_uploaded_file(
                file_storage=pdf_storage,
                upload_dir=_get_official_notifications_upload_dir(),
                allowed_extensions={"pdf"},
                max_size_bytes=Config.MAX_OFFICIAL_NOTIFICATION_SIZE,
                uploader_id=current_user.id,
                uploader_name=current_user.full_name,
                category="official_notification"
            )
            if not ok_file:
                flash(file_err or "Invalid replacement PDF file.", "danger")
                return render_template(
                    "official_notifications/edit.html",
                    notif=notif,
                    departments=departments,
                    max_mb=int(Config.MAX_OFFICIAL_NOTIFICATION_SIZE / (1024 * 1024))
                )

        ok, updated, err = edit_official_notification(
            notif_id=clean_id,
            actor_user=current_user,
            subject=subject,
            requested_scope=requested_scope,
            target_department_ids=target_dept_ids,
            new_pdf_meta=new_pdf_meta
        )
        if not ok:
            if new_pdf_meta:
                delete_uploaded_file(new_pdf_meta, _get_official_notifications_upload_dir())
            flash(err or "Failed to update Official Notification.", "danger")
            return render_template(
                "official_notifications/edit.html",
                notif=notif,
                departments=departments,
                max_mb=int(Config.MAX_OFFICIAL_NOTIFICATION_SIZE / (1024 * 1024))
            )

        flash(f"Official Notification {clean_id} updated successfully.", "success")
        return redirect(url_for("official_notifications.view", notification_id=clean_id))

    return render_template(
        "official_notifications/edit.html",
        notif=notif,
        departments=departments,
        max_mb=int(Config.MAX_OFFICIAL_NOTIFICATION_SIZE / (1024 * 1024))
    )


@official_notifications_bp.route("/archive/<enc_off_notif:notification_id>", methods=["POST"])
@login_required
def toggle_archive(notification_id):
    """Archives or restores an Official Notification via CSRF-protected POST."""
    target_status = request.form.get("target_status", "archived").strip().lower()
    ok, msg = archive_official_notification(notification_id, current_user, target_status=target_status)
    flash(msg, "success" if ok else "danger")
    return redirect(safe_redirect_target(request.referrer, url_for("official_notifications.list_notifications"), request.host_url))
