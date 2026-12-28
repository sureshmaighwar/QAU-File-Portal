import os
from datetime import datetime, timezone
from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, abort, send_from_directory, current_app, jsonify
)
from flask_login import login_required, current_user
from config import Config
from database import get_db, to_object_id
from services.designation_service import DEFAULT_DESIGNATIONS
from services.pagination_service import parse_pagination_params
from services.security_utils import (
    ALLOWED_NEWS_IMAGE_EXTENSIONS,
    ALLOWED_NEWS_DOC_EXTENSIONS,
)
from services.file_storage import save_uploaded_file, delete_uploaded_file, serve_uploaded_file
from services.audit_service import log_audit_event
from services.news_service import (
    NEWS_CATEGORIES,
    NEWS_PRIORITIES,
    NEWS_AUDIENCE_OPTIONS,
    NEWS_STATUSES,
    create_news,
    edit_news,
    submit_news_for_approval,
    hod_review_news,
    toggle_news_pin,
    change_news_status,
    list_news_paginated,
    get_news_history,
    can_user_view_news,
    can_user_edit_news,
    _dept_admin_cross_dept_allowed
)

news_bp = Blueprint("news", __name__, url_prefix="/news")


def _parse_dt(val):
    if not val or not val.strip():
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(val.strip(), fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _get_news_upload_dir():
    base_upload_dir = current_app.config.get("UPLOAD_BASE_DIR") or os.path.join(current_app.root_path, "static", "uploads")
    return os.path.join(base_upload_dir, "news")


def _all_designation_choices(dept_id=None):
    all_desigs = []
    for cat, items in DEFAULT_DESIGNATIONS.items():
        for d in items:
            if d not in all_desigs:
                all_desigs.append(d)
    if dept_id:
        db = get_db()
        doid = to_object_id(dept_id)
        if doid:
            for item in db.custom_designations.find({"department_id": doid}):
                dn = item.get("designation_name")
                if dn and dn not in all_desigs:
                    all_desigs.append(dn)
    return all_desigs


def _is_expired(news_doc):
    exp = news_doc.get("expiry_date")
    if not exp:
        return False
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp <= datetime.now(timezone.utc)


@news_bp.route("/")
@login_required
def feed():
    """Official News & Announcements feed strictly filtered to user's department & audience."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    category_filter = request.args.get("category", "").strip()
    news_type_filter = request.args.get("news_type", "").strip()
    dept_filter = request.args.get("department", "").strip()
    audience_filter = request.args.get("audience", "").strip()

    items, meta = list_news_paginated(
        user=current_user,
        view_mode="active",
        category_filter=category_filter,
        dept_filter=dept_filter,
        audience_filter=audience_filter,
        search=search,
        news_type_filter=news_type_filter,
        page=page,
        page_size=page_size
    )

    departments = list(db.departments.find({"is_active": True}).sort("name", 1))
    pending_count = 0
    if current_user.role == "hod" and current_user.department_id:
        pending_count = db.news.count_documents({
            "department_id": to_object_id(current_user.department_id),
            "status": "pending_approval"
        })
    elif current_user.role == "super_admin":
        pending_count = db.news.count_documents({"status": "pending_approval"})

    return render_template(
        "news/feed.html",
        news_items=items,
        pagination=meta,
        categories=NEWS_CATEGORIES,
        audiences=NEWS_AUDIENCE_OPTIONS,
        departments=departments,
        search=search,
        category_filter=category_filter,
        news_type_filter=news_type_filter,
        dept_filter=dept_filter,
        audience_filter=audience_filter,
        view_mode="active",
        pending_count=pending_count
    )


@news_bp.route("/archive")
@login_required
def archive():
    """Archived and expired Official News announcements."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    category_filter = request.args.get("category", "").strip()
    news_type_filter = request.args.get("news_type", "").strip()
    dept_filter = request.args.get("department", "").strip()

    items, meta = list_news_paginated(
        user=current_user,
        view_mode="archive",
        category_filter=category_filter,
        dept_filter=dept_filter,
        search=search,
        news_type_filter=news_type_filter,
        page=page,
        page_size=page_size
    )
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    return render_template(
        "news/feed.html",
        news_items=items,
        pagination=meta,
        categories=NEWS_CATEGORIES,
        audiences=NEWS_AUDIENCE_OPTIONS,
        departments=departments,
        search=search,
        category_filter=category_filter,
        news_type_filter=news_type_filter,
        dept_filter=dept_filter,
        audience_filter="",
        view_mode="archive",
        pending_count=0
    )


@news_bp.route("/my-submissions")
@login_required
def my_submissions():
    """List of Official News drafts and submissions authored by the current user."""
    if current_user.role == "student":
        abort(403, description="Students cannot author Official News announcements.")
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "").strip()
    category_filter = request.args.get("category", "").strip()

    items, meta = list_news_paginated(
        user=current_user,
        view_mode="my_submissions",
        category_filter=category_filter,
        status_filter=status_filter,
        search=search,
        page=page,
        page_size=page_size
    )
    return render_template(
        "news/manage.html",
        news_items=items,
        pagination=meta,
        categories=NEWS_CATEGORIES,
        statuses=NEWS_STATUSES,
        search=search,
        category_filter=category_filter,
        status_filter=status_filter,
        page_mode="my_submissions",
        is_expired_fn=_is_expired
    )


@news_bp.route("/approvals")
@login_required
def approvals():
    """HOD queue for reviewing pending Faculty/Staff news submissions."""
    if current_user.role not in ("hod", "super_admin"):
        abort(403, description="Only Head of Department or Super Admin can access News Approval Queue.")
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    category_filter = request.args.get("category", "").strip()

    items, meta = list_news_paginated(
        user=current_user,
        view_mode="pending_approvals",
        category_filter=category_filter,
        search=search,
        page=page,
        page_size=page_size
    )
    return render_template(
        "news/manage.html",
        news_items=items,
        pagination=meta,
        categories=NEWS_CATEGORIES,
        statuses=NEWS_STATUSES,
        search=search,
        category_filter=category_filter,
        status_filter="pending_approval",
        page_mode="approvals",
        is_expired_fn=_is_expired
    )


@news_bp.route("/manage")
@login_required
def manage():
    """News Management console for Super Admin, HOD, and Department Admin."""
    if current_user.role not in ("super_admin", "hod", "department_admin"):
        abort(403, description="You do not have permission to manage Official News.")
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    category_filter = request.args.get("category", "").strip()
    status_filter = request.args.get("status", "").strip()
    dept_filter = request.args.get("department", "").strip()

    items, meta = list_news_paginated(
        user=current_user,
        view_mode="manage",
        category_filter=category_filter,
        dept_filter=dept_filter,
        status_filter=status_filter,
        search=search,
        page=page,
        page_size=page_size
    )
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))
    return render_template(
        "news/manage.html",
        news_items=items,
        pagination=meta,
        categories=NEWS_CATEGORIES,
        statuses=NEWS_STATUSES,
        departments=departments,
        search=search,
        category_filter=category_filter,
        status_filter=status_filter,
        dept_filter=dept_filter,
        page_mode="manage",
        is_expired_fn=_is_expired
    )


@news_bp.route("/create", methods=["GET", "POST"])
@login_required
def create():
    """Create or publish an Official News announcement."""
    if current_user.role == "student":
        abort(403, description="Students are only permitted to view Official News.")

    db = get_db()
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))
    designations = _all_designation_choices(current_user.department_id)
    can_direct_publish = current_user.role in ("super_admin", "hod", "department_admin")
    cross_dept_allowed = (
        current_user.role in ("super_admin", "hod", "faculty", "staff")
        or _dept_admin_cross_dept_allowed(current_user, db)
    )

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "").strip()
        summary = request.form.get("summary", "").strip()
        description = request.form.get("description", "").strip()
        news_type = request.form.get("news_type", "department").strip()
        target_scope = request.form.get("target_scope", "own_department").strip()
        target_dept_ids = request.form.getlist("target_department_ids")
        target_audiences = request.form.getlist("target_audiences")
        target_designations = request.form.getlist("target_designations")
        priority = request.form.get("priority", "Normal").strip()
        is_pinned = request.form.get("is_pinned") == "on"
        publish_date = _parse_dt(request.form.get("publish_date", ""))
        expiry_date = _parse_dt(request.form.get("expiry_date", ""))
        submit_action = request.form.get("submit_action", "publish" if can_direct_publish else "submit").strip()

        upload_dir = _get_news_upload_dir()
        uid_oid = to_object_id(current_user.id)

        # Optional Featured Image
        featured_image = None
        img_file = request.files.get("featured_image")
        if img_file and img_file.filename and img_file.filename.strip():
            ok_img, img_meta, img_err = save_uploaded_file(
                img_file, upload_dir, ALLOWED_NEWS_IMAGE_EXTENSIONS,
                Config.MAX_NEWS_IMAGE_SIZE, uid_oid, current_user.full_name, category="news_image"
            )
            if not ok_img:
                flash(f"Featured Image Error: {img_err}", "danger")
                return render_template(
                    "news/form.html", is_edit=False, categories=NEWS_CATEGORIES,
                    priorities=NEWS_PRIORITIES, audiences=NEWS_AUDIENCE_OPTIONS,
                    designations=designations, departments=departments,
                    can_direct_publish=can_direct_publish, cross_dept_allowed=cross_dept_allowed,
                    form_data=request.form
                )
            featured_image = img_meta

        # Optional Attachments
        attachments = []
        for f in request.files.getlist("attachments"):
            if f and f.filename and f.filename.strip():
                ok_f, f_meta, f_err = save_uploaded_file(
                    f, upload_dir, ALLOWED_NEWS_DOC_EXTENSIONS,
                    Config.MAX_NEWS_ATTACHMENT_SIZE, uid_oid, current_user.full_name, category="news_attachment"
                )
                if not ok_f:
                    for saved in attachments:
                        delete_uploaded_file(saved, upload_dir)
                    if featured_image:
                        delete_uploaded_file(featured_image, upload_dir)
                    flash(f"Attachment Error: {f_err}", "danger")
                    return render_template(
                        "news/form.html", is_edit=False, categories=NEWS_CATEGORIES,
                        priorities=NEWS_PRIORITIES, audiences=NEWS_AUDIENCE_OPTIONS,
                        designations=designations, departments=departments,
                        can_direct_publish=can_direct_publish, cross_dept_allowed=cross_dept_allowed,
                        form_data=request.form
                    )
                attachments.append(f_meta)

        ok, doc, err = create_news(
            publisher_user=current_user,
            title=title,
            category=category,
            description=description,
            summary=summary,
            news_type=news_type,
            target_scope=target_scope,
            target_department_ids=target_dept_ids,
            target_audiences=target_audiences,
            target_designations=target_designations,
            priority=priority,
            is_pinned=is_pinned,
            publish_date=publish_date,
            expiry_date=expiry_date,
            featured_image=featured_image,
            attachments=attachments,
            submit_action=submit_action
        )

        if not ok:
            flash(err, "danger")
            return render_template(
                "news/form.html", is_edit=False, categories=NEWS_CATEGORIES,
                priorities=NEWS_PRIORITIES, audiences=NEWS_AUDIENCE_OPTIONS,
                designations=designations, departments=departments,
                can_direct_publish=can_direct_publish, cross_dept_allowed=cross_dept_allowed,
                form_data=request.form
            )

        status_msg = {
            "published": f"Official News '{doc['title']}' published successfully!",
            "pending_approval": f"News '{doc['title']}' submitted to HOD for approval!",
            "draft": f"News draft '{doc['title']}' saved."
        }.get(doc["status"], "News saved.")
        flash(status_msg, "success")
        return redirect(url_for("news.view", news_id=doc["news_id"]))

    return render_template(
        "news/form.html",
        is_edit=False,
        categories=NEWS_CATEGORIES,
        priorities=NEWS_PRIORITIES,
        audiences=NEWS_AUDIENCE_OPTIONS,
        designations=designations,
        departments=departments,
        can_direct_publish=can_direct_publish,
        cross_dept_allowed=cross_dept_allowed,
        form_data={}
    )


@news_bp.route("/view/<enc_news:news_id>")
@login_required
def view(news_id):
    """Detailed Official News view enforcing backend object-level audience & department authorization."""
    db = get_db()
    clean_id = news_id.strip().upper()
    news_doc = db.news.find_one({"news_id": clean_id})
    if not news_doc:
        flash("News announcement not found.", "danger")
        return redirect(url_for("news.feed"))

    if not can_user_view_news(news_doc, current_user):
        log_audit_event(
            action="unauthorized_access_attempt",
            resource_type="news",
            resource_id=clean_id,
            user=current_user,
            remarks="Blocked unauthorized view attempt on Official News."
        )
        abort(403, description="You are not authorized to view this announcement.")

    history = get_news_history(clean_id)
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))
    designations = _all_designation_choices(news_doc.get("department_id"))

    can_edit = can_user_edit_news(news_doc, current_user)
    can_review = (
        news_doc.get("status") == "pending_approval"
        and (
            current_user.role == "super_admin"
            or (current_user.role == "hod" and str(current_user.department_id) == str(news_doc.get("department_id")))
        )
        and not (str(news_doc.get("publisher_id")) == str(current_user.id) and current_user.role in ("faculty", "staff"))
    )
    can_manage_status = (
        current_user.role == "super_admin"
        or (current_user.role in ("hod", "department_admin") and str(current_user.department_id) == str(news_doc.get("department_id")))
    )

    return render_template(
        "news/view.html",
        news=news_doc,
        history=history,
        departments=departments,
        audiences=NEWS_AUDIENCE_OPTIONS,
        designations=designations,
        can_edit=can_edit,
        can_review=can_review,
        can_manage_status=can_manage_status,
        is_expired=_is_expired(news_doc)
    )


@news_bp.route("/edit/<enc_news:news_id>", methods=["GET", "POST"])
@login_required
def edit(news_id):
    """Edits an existing Official News item within backend authorization."""
    db = get_db()
    clean_id = news_id.strip().upper()
    news_doc = db.news.find_one({"news_id": clean_id})
    if not news_doc:
        flash("News announcement not found.", "danger")
        return redirect(url_for("news.feed"))

    if not can_user_edit_news(news_doc, current_user):
        abort(403, description="You do not have permission to edit this announcement.")

    departments = list(db.departments.find({"is_active": True}).sort("name", 1))
    designations = _all_designation_choices(news_doc.get("department_id") or current_user.department_id)
    can_direct_publish = current_user.role in ("super_admin", "hod", "department_admin")
    cross_dept_allowed = (
        current_user.role in ("super_admin", "hod", "faculty", "staff")
        or _dept_admin_cross_dept_allowed(current_user, db)
    )

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "").strip()
        summary = request.form.get("summary", "").strip()
        description = request.form.get("description", "").strip()
        target_scope = request.form.get("target_scope", news_doc.get("target_scope", "own_department")).strip()
        target_dept_ids = request.form.getlist("target_department_ids")
        target_audiences = request.form.getlist("target_audiences")
        target_designations = request.form.getlist("target_designations")
        priority = request.form.get("priority", "Normal").strip()
        is_pinned = request.form.get("is_pinned") == "on"
        publish_date = _parse_dt(request.form.get("publish_date", ""))
        expiry_date = _parse_dt(request.form.get("expiry_date", ""))
        submit_action = request.form.get("submit_action", "save").strip()

        upload_dir = _get_news_upload_dir()
        uid_oid = to_object_id(current_user.id)

        new_featured_image = None
        img_file = request.files.get("featured_image")
        if img_file and img_file.filename and img_file.filename.strip():
            ok_img, img_meta, img_err = save_uploaded_file(
                img_file, upload_dir, ALLOWED_NEWS_IMAGE_EXTENSIONS,
                Config.MAX_NEWS_IMAGE_SIZE, uid_oid, current_user.full_name, category="news_image"
            )
            if not ok_img:
                flash(f"Featured Image Error: {img_err}", "danger")
                return redirect(url_for("news.edit", news_id=clean_id))
            new_featured_image = img_meta

        new_attachments = []
        for f in request.files.getlist("attachments"):
            if f and f.filename and f.filename.strip():
                ok_f, f_meta, f_err = save_uploaded_file(
                    f, upload_dir, ALLOWED_NEWS_DOC_EXTENSIONS,
                    Config.MAX_NEWS_ATTACHMENT_SIZE, uid_oid, current_user.full_name, category="news_attachment"
                )
                if not ok_f:
                    for saved in new_attachments:
                        delete_uploaded_file(saved, upload_dir)
                    flash(f"Attachment Error: {f_err}", "danger")
                    return redirect(url_for("news.edit", news_id=clean_id))
                new_attachments.append(f_meta)

        ok, msg = edit_news(
            news_id=clean_id,
            editor_user=current_user,
            title=title,
            category=category,
            description=description,
            summary=summary,
            target_scope=target_scope,
            target_department_ids=target_dept_ids,
            target_audiences=target_audiences,
            target_designations=target_designations,
            priority=priority,
            is_pinned=is_pinned,
            publish_date=publish_date,
            expiry_date=expiry_date,
            new_featured_image=new_featured_image,
            new_attachments=new_attachments,
            submit_action=submit_action
        )
        flash(msg, "success" if ok else "danger")
        if ok:
            return redirect(url_for("news.view", news_id=clean_id))

    return render_template(
        "news/form.html",
        is_edit=True,
        news=news_doc,
        categories=NEWS_CATEGORIES,
        priorities=NEWS_PRIORITIES,
        audiences=NEWS_AUDIENCE_OPTIONS,
        designations=designations,
        departments=departments,
        can_direct_publish=can_direct_publish,
        cross_dept_allowed=cross_dept_allowed,
        form_data={}
    )


@news_bp.route("/submit/<enc_news:news_id>", methods=["POST"])
@login_required
def submit(news_id):
    ok, msg = submit_news_for_approval(news_id.strip().upper(), current_user)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("news.view", news_id=news_id.strip().upper()))


@news_bp.route("/review/<enc_news:news_id>", methods=["POST"])
@login_required
def review(news_id):
    """HOD approves/rejects/requests changes for a pending submission."""
    clean_id = news_id.strip().upper()
    decision = request.form.get("decision", "").strip().lower()
    remarks = request.form.get("remarks", "").strip()
    adj_scope = request.form.get("target_scope")
    adj_depts = request.form.getlist("target_department_ids") if "target_department_ids" in request.form else None
    adj_auds = request.form.getlist("target_audiences") if "target_audiences" in request.form else None
    adj_desigs = request.form.getlist("target_designations") if "target_designations" in request.form else None

    ok, msg = hod_review_news(
        news_id=clean_id,
        hod_user=current_user,
        decision=decision,
        remarks=remarks,
        adjusted_scope=adj_scope,
        adjusted_dept_ids=adj_depts,
        adjusted_audiences=adj_auds,
        adjusted_designations=adj_desigs
    )
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("news.view", news_id=clean_id))


@news_bp.route("/pin/<enc_news:news_id>", methods=["POST"])
@login_required
def pin(news_id):
    ok, msg = toggle_news_pin(news_id.strip().upper(), current_user)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("news.view", news_id=news_id.strip().upper()))


@news_bp.route("/status/<enc_news:news_id>", methods=["POST"])
@login_required
def update_status(news_id):
    target_status = request.form.get("target_status", "").strip().lower()
    ok, msg = change_news_status(news_id.strip().upper(), current_user, target_status)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("news.view", news_id=news_id.strip().upper()))


@news_bp.route("/download/<enc_news:news_id>/<filename>")
@login_required
def download_attachment(news_id, filename):
    """Authorized attachment / image download endpoint verifying audience access & ownership."""
    db = get_db()
    clean_id = news_id.strip().upper()
    news_doc = db.news.find_one({"news_id": clean_id})
    if not news_doc:
        abort(404)
    if not can_user_view_news(news_doc, current_user):
        log_audit_event(
            action="unauthorized_access_attempt",
            resource_type="news_attachment",
            resource_id=f"{clean_id}/{filename}",
            user=current_user,
            remarks="Blocked unauthorized attachment download on Official News."
        )
        abort(403, description="You are not authorized to access attachments for this announcement.")

    file_meta = next((a for a in (news_doc.get("attachments") or []) if a.get("filename") == filename), None)
    if not file_meta and news_doc.get("featured_image") and news_doc["featured_image"].get("filename") == filename:
        file_meta = news_doc["featured_image"]

    if not file_meta:
        abort(404)

    upload_dir = _get_news_upload_dir()
    as_attach = request.args.get("inline", "0") != "1"
    return serve_uploaded_file(file_meta, upload_dir, as_attachment=as_attach, download_name=file_meta.get("original_name") or filename)


@news_bp.route("/api/feed")
@login_required
def api_feed():
    """JSON endpoint returning paginated authorized Official News."""
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    category = request.args.get("category", "").strip()
    view_mode = request.args.get("mode", "active").strip()
    if view_mode not in ("active", "archive"):
        view_mode = "active"

    items, meta = list_news_paginated(
        user=current_user,
        view_mode=view_mode,
        category_filter=category,
        search=search,
        page=page,
        page_size=page_size
    )
    payload = []
    for n in items:
        payload.append({
            "news_id": n.get("news_id"),
            "title": n.get("title"),
            "category": n.get("category"),
            "summary": n.get("summary"),
            "news_type": n.get("news_type"),
            "priority": n.get("priority"),
            "is_pinned": n.get("is_pinned", False),
            "publisher_name": n.get("publisher_name"),
            "department_name": n.get("department_name"),
            "target_scope": n.get("target_scope"),
            "target_department_names": n.get("target_department_names", []),
            "target_audiences": n.get("target_audiences", []),
            "status": n.get("status"),
            "publish_date": n["publish_date"].isoformat() if n.get("publish_date") else None
        })
    return jsonify({"items": payload, "pagination": meta})
