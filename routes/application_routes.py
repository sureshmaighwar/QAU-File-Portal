import os
from datetime import datetime, timezone
from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, abort, send_from_directory, current_app, jsonify
)
from flask_login import login_required, current_user
from pymongo import ASCENDING, DESCENDING
from config import Config
from database import get_db, to_object_id
from services.pagination_service import parse_pagination_params, paginate_cursor
from services.security_utils import (
    ALLOWED_APP_DOC_EXTENSIONS, escape_regex, is_safe_redirect_url
)
from services.file_storage import save_uploaded_file, delete_uploaded_file, serve_uploaded_file
from services.url_crypto import encrypt_url_id
from services.audit_service import log_audit_event
from services.notification_service import (
    get_user_notifications, get_user_notifications_paginated,
    get_unread_notification_count, mark_notification_as_read,
    mark_notification_as_unread, mark_all_notifications_as_read
)
from services.application_service import (
    create_application, assign_application, forward_to_member, add_processing_remarks,
    submit_to_hod_for_approval, hod_decision, hod_return_for_revision,
    hod_forward_to_next_department, forward_application,
    complete_application, add_comment, get_visible_comments,
    get_application_timeline, utc_now
)

application_bp = Blueprint("applications", __name__, url_prefix="/applications")

ALLOWED_EXTENSIONS = ALLOWED_APP_DOC_EXTENSIONS
MAX_FILE_SIZE = Config.MAX_APPLICATION_FILE_SIZE  # 10 MB per file

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

def can_access_application(app_doc, user):
    """
    Determines if user is permitted to view the application:
    - Super Admin: full read-only monitoring access
    - Sender: can view
    - Assigned / Responsible user: can view
    - Member of Origin, Destination, or Current Department: can view
    """
    if user.role == "super_admin":
        return True
    if str(app_doc.get("sender_id")) == str(user.id):
        return True
    if app_doc.get("current_assigned_to_id") and str(app_doc.get("current_assigned_to_id")) == str(user.id):
        return True
    if app_doc.get("current_responsible_user_id") and str(app_doc.get("current_responsible_user_id")) == str(user.id):
        return True
    user_dept = str(user.department_id) if hasattr(user, "department_id") and user.department_id else None
    if user_dept:
        if str(app_doc.get("origin_department_id")) == user_dept:
            return True
        if str(app_doc.get("destination_department_id")) == user_dept:
            return True
        if str(app_doc.get("current_department_id")) == user_dept:
            return True
    return False

@application_bp.route("/create", methods=["GET", "POST"])
@login_required
def create():
    """Form and action for any authenticated user to create a new application."""
    if current_user.role == "super_admin":
        flash("Super Admin has read-only monitoring access and cannot create applications.", "warning")
        return redirect(url_for("super_admin.applications"))
    db = get_db()
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    if request.method == "POST":
        dest_dept_id = request.form.get("destination_department_id")
        subject = request.form.get("subject", "").strip()
        body = request.form.get("body", "").strip()
        remarks = request.form.get("remarks", "").strip()

        if not dest_dept_id:
            flash("Please select the target destination department.", "warning")
            return render_template("applications/create.html", departments=departments, subject=subject, body=body, remarks=remarks)

        if not subject or not body:
            flash("Subject and description/body are required.", "warning")
            return render_template("applications/create.html", departments=departments, subject=subject, body=body, remarks=remarks)

        # File attachments handling (optional multi-file upload with signature & size validation)
        attachments = []
        uploaded_files = request.files.getlist("attachments")
        base_upload_dir = current_app.config.get("UPLOAD_BASE_DIR") or os.path.join(current_app.root_path, "static", "uploads")
        upload_folder = os.path.join(base_upload_dir, "applications")
        os.makedirs(upload_folder, exist_ok=True)
        uid_oid = to_object_id(current_user.id)

        for f in uploaded_files:
            if f and f.filename and f.filename.strip():
                ok_f, f_meta, f_err = save_uploaded_file(
                    f, upload_folder, ALLOWED_EXTENSIONS, MAX_FILE_SIZE, uid_oid, current_user.full_name, category="application"
                )
                if not ok_f:
                    # Clean up any previously saved files from this aborted request
                    for saved in attachments:
                        delete_uploaded_file(saved, upload_folder)
                    flash(f_err, "danger")
                    return render_template("applications/create.html", departments=departments, subject=subject, body=body, remarks=remarks)
                attachments.append(f_meta)

        success, app_doc, err = create_application(
            sender_user=current_user,
            destination_department_id=dest_dept_id,
            subject=subject,
            body=body,
            remarks=remarks,
            attachments=attachments
        )

        if not success:
            flash(err, "danger")
            return render_template("applications/create.html", departments=departments, subject=subject, body=body, remarks=remarks)

        flash(f"Application {app_doc['application_id']} submitted successfully!", "success")
        return redirect(url_for("applications.view", app_id=app_doc["application_id"]))

    return render_template("applications/create.html", departments=departments)

@application_bp.route("/my-requests")
@login_required
def my_requests():
    """Displays paginated applications initiated by the current logged-in user."""
    db = get_db()
    uid = to_object_id(current_user.id)
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    status_filter = request.args.get("status", "").strip().lower()
    search = request.args.get("search", "").strip()
    sort_by = request.args.get("sort", "newest").strip().lower()

    query = {"sender_id": uid}
    if status_filter and status_filter != "all":
        query["status"] = status_filter
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            query["$or"] = [
                {"application_id": regex},
                {"subject": regex},
                {"destination_department_name": regex}
            ]

    sort_spec = [("created_at", ASCENDING)] if sort_by == "oldest" else [("created_at", DESCENDING)]
    user_applications, pagination_meta = paginate_cursor(
        db.applications, query, sort_spec=sort_spec, page=page, page_size=page_size
    )
    
    total_count = db.applications.count_documents({"sender_id": uid})
    pending_count = db.applications.count_documents({
        "sender_id": uid,
        "status": {"$in": ["submitted", "under_processing", "pending_hod_approval", "returned", "forwarded"]}
    })
    approved_count = db.applications.count_documents({
        "sender_id": uid,
        "status": "approved"
    })
    completed_count = db.applications.count_documents({
        "sender_id": uid,
        "status": {"$in": ["completed", "closed"]}
    })

    return render_template(
        "applications/my_requests.html",
        applications=user_applications,
        pagination=pagination_meta,
        status_filter=status_filter,
        search=search,
        sort_by=sort_by,
        total_count=total_count,
        pending_count=pending_count,
        approved_count=approved_count,
        completed_count=completed_count
    )

@application_bp.route("/assigned-to-me")
@login_required
def assigned_to_me():
    """Lists paginated applications currently assigned to the user for review or processing."""
    db = get_db()
    uid = to_object_id(current_user.id)
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "").strip().lower()

    and_conds = [{
        "$or": [
            {"current_assigned_to_id": uid},
            {"current_responsible_user_id": uid}
        ]
    }]
    if status_filter and status_filter != "all":
        and_conds.append({"status": status_filter})
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            and_conds.append({
                "$or": [
                    {"application_id": regex},
                    {"subject": regex},
                    {"sender_name": regex}
                ]
            })

    query = {"$and": and_conds} if len(and_conds) > 1 else and_conds[0]
    assigned_apps, pagination_meta = paginate_cursor(
        db.applications, query, sort_spec=[("updated_at", DESCENDING)], page=page, page_size=page_size
    )

    return render_template(
        "applications/assigned_to_me.html",
        applications=assigned_apps,
        pagination=pagination_meta,
        search=search,
        status_filter=status_filter
    )

@application_bp.route("/view/<enc_app:app_id>")
@login_required
def view(app_id):
    """
    Detailed file tracking overview:
    - Application details, status badges, responsibility indicator
    - Supporting documents with download options
    - Permanent audit timeline
    - Filtered comments with privacy enforcement
    - Contextual action panels for Dept Admin, Assigned Users, and HOD
    """
    db = get_db()
    clean_app_id = app_id.strip().upper()
    app_doc = db.applications.find_one({"application_id": clean_app_id})
    if not app_doc:
        flash("Application record not found.", "danger")
        return redirect(url_for("applications.my_requests"))

    if not can_access_application(app_doc, current_user):
        abort(403, description="You are not authorized to view this application file.")

    timeline = get_application_timeline(clean_app_id)
    visible_comments = get_visible_comments(clean_app_id, current_user)

    curr_dept_id = app_doc.get("current_department_id")
    assignable_users = []
    other_departments = []

    user_dept_str = str(current_user.department_id) if hasattr(current_user, "department_id") and current_user.department_id else None
    curr_dept_str = str(curr_dept_id) if curr_dept_id else None

    is_curr_dept_admin = (
        current_user.role == "department_admin" and 
        user_dept_str == curr_dept_str
    )
    is_curr_hod = (
        current_user.role == "hod" and 
        user_dept_str == curr_dept_str
    )
    is_assigned_user = (
        (app_doc.get("current_assigned_to_id") and str(app_doc.get("current_assigned_to_id")) == str(current_user.id)) or
        (app_doc.get("current_responsible_user_id") and str(app_doc.get("current_responsible_user_id")) == str(current_user.id))
    )

    dept_faculty = []
    dept_staff = []
    assignable_users = []
    other_departments = []
    forwardable_colleagues = []

    if curr_dept_id:
        dept_faculty = list(db.users.find({
            "department_id": curr_dept_id,
            "role": "faculty",
            "is_active": True
        }).sort("full_name", 1))

        dept_staff = list(db.users.find({
            "department_id": curr_dept_id,
            "role": "staff",
            "is_active": True
        }).sort("full_name", 1))

        assignable_users = list(db.users.find({
            "department_id": curr_dept_id,
            "role": {"$in": ["faculty", "staff"]},
            "is_active": True
        }).sort("full_name", 1))

        other_departments = list(db.departments.find({
            "_id": {"$ne": curr_dept_id},
            "is_active": True
        }).sort("name", 1))

        forwardable_colleagues = [u for u in assignable_users if str(u["_id"]) != str(current_user.id)]

    return render_template(
        "applications/view.html",
        app=app_doc,
        timeline=timeline,
        comments=visible_comments,
        assignable_users=assignable_users,
        dept_faculty=dept_faculty,
        dept_staff=dept_staff,
        forwardable_colleagues=forwardable_colleagues,
        other_departments=other_departments,
        is_curr_dept_admin=is_curr_dept_admin,
        is_curr_hod=is_curr_hod,
        is_assigned_user=is_assigned_user
    )

@application_bp.route("/comment/<enc_app:app_id>", methods=["POST"])
@login_required
def post_comment(app_id):
    """Adds a comment to an application after verifying application access."""
    if current_user.role == "super_admin":
        flash("Super Admin has read-only monitoring access and cannot add comments.", "warning")
        return redirect(url_for("applications.view", app_id=app_id))

    db = get_db()
    clean_id = app_id.strip().upper()
    app_doc = db.applications.find_one({"application_id": clean_id})
    if not app_doc:
        abort(404)
    if not can_access_application(app_doc, current_user):
        abort(403, description="You are not authorized to comment on this application.")

    comment_text = request.form.get("comment_text", "").strip()
    visibility = request.form.get("visibility", "public").strip().lower()

    if not comment_text:
        flash("Comment text cannot be empty.", "warning")
        return redirect(url_for("applications.view", app_id=clean_id))

    if visibility == "confidential" and current_user.role != "hod":
        flash("Only HOD is authorized to add confidential comments.", "danger")
        return redirect(url_for("applications.view", app_id=clean_id))

    success, msg = add_comment(clean_id, current_user, comment_text, visibility)
    if success:
        flash("Comment added successfully.", "success")
    else:
        flash(msg, "danger")

    return redirect(url_for("applications.view", app_id=clean_id))

@application_bp.route("/process/<enc_app:app_id>", methods=["POST"])
@login_required
def process_task(app_id):
    """Assigned Faculty or Staff records processing notes."""
    if current_user.role == "super_admin":
        abort(403, description="Super Admin has read-only monitoring access.")
    remarks = request.form.get("remarks", "").strip()
    if not remarks:
        flash("Processing remarks are required.", "warning")
        return redirect(url_for("applications.view", app_id=app_id))

    success, msg = add_processing_remarks(app_id, current_user, remarks)
    if success:
        flash("Remarks recorded successfully.", "success")
    else:
        flash(msg, "danger")

    return redirect(url_for("applications.view", app_id=app_id))

@application_bp.route("/forward-to-member/<enc_app:app_id>", methods=["POST"])
@login_required
def forward_to_colleague(app_id):
    """
    Assigned Faculty or Staff forwards application to another member in the same department.
    Transfers active processing responsibility; previous member transitions to read-only.
    """
    if current_user.role == "super_admin":
        abort(403, description="Super Admin has read-only monitoring access.")
    target_user_id = request.form.get("target_user_id")
    remarks = request.form.get("remarks", "").strip()
    if not target_user_id:
        flash("Please select a colleague to forward the application to.", "warning")
        return redirect(url_for("applications.view", app_id=app_id))
    
    success, msg = forward_to_member(app_id.strip().upper(), target_user_id, current_user, remarks)
    if success:
        flash(msg, "success")
    else:
        flash(msg, "danger")
    return redirect(url_for("applications.view", app_id=app_id))

@application_bp.route("/send-to-hod/<enc_app:app_id>", methods=["POST"])
@login_required
def send_to_hod(app_id):
    """
    Assigned Faculty or Staff sends processed application directly to HOD for approval.
    Requirement 2.A: Directly bypasses Department Admin after processing.
    """
    if current_user.role == "super_admin":
        abort(403, description="Super Admin has read-only monitoring access.")
    remarks = request.form.get("remarks", "").strip()
    success, msg = submit_to_hod_for_approval(app_id.strip().upper(), current_user, remarks)
    if success:
        flash(msg, "success")
    else:
        flash(msg, "danger")
    return redirect(url_for("applications.view", app_id=app_id))

@application_bp.route("/download/<enc_app:app_id>/<filename>")
@login_required
def download_attachment(app_id, filename):
    """
    Secure attachment download endpoint with strict object-level authorization:
    1. Verifies application exists.
    2. Verifies current user can access the application (`can_access_application`).
    3. Verifies requested filename belongs to this application's attachments.
    4. Safely resolves filename inside uploads directory without path traversal.
    """
    db = get_db()
    clean_id = app_id.strip().upper()
    app_doc = db.applications.find_one({"application_id": clean_id})
    if not app_doc:
        abort(404)

    if not can_access_application(app_doc, current_user):
        log_audit_event(
            action="unauthorized_access_attempt",
            resource_type="application_attachment",
            resource_id=f"{clean_id}/{filename}",
            user=current_user,
            remarks="Blocked unauthorized attachment download attempt."
        )
        abort(403, description="You are not authorized to download attachments from this application.")

    file_meta = next((att for att in (app_doc.get("attachments") or []) if att.get("filename") == filename), None)
    if not file_meta:
        abort(404)

    base_upload_dir = current_app.config.get("UPLOAD_BASE_DIR") or os.path.join(current_app.root_path, "static", "uploads")
    upload_folder = os.path.join(base_upload_dir, "applications")
    return serve_uploaded_file(file_meta, upload_folder, as_attachment=True, download_name=file_meta.get("original_name") or filename)

# =============================================================================
# PERSISTENT NOTIFICATION ROUTES (Application & News)
# =============================================================================

@application_bp.route("/api/notifications")
@login_required
def api_notifications():
    """Returns JSON list of recent notifications, category, and exact backend unread count."""
    cat_filter = request.args.get("category", "all").strip().lower()
    if cat_filter not in ("all", "application", "news"):
        cat_filter = "all"
    notifs = get_user_notifications(
        current_user.id,
        category_filter=None if cat_filter == "all" else cat_filter,
        limit=15
    )
    unread_count = get_unread_notification_count(current_user.id)
    items = []
    for n in notifs:
        items.append({
            "id": encrypt_url_id(n["_id"], purpose="notif"),
            "title": n.get("title"),
            "message": n.get("message"),
            "link": url_for("applications.open_notification", notif_id=n["_id"]),
            "category": n.get("category", "application"),
            "priority": n.get("priority", "Normal"),
            "is_read": bool(n.get("is_read", False)),
            "created_at": n.get("created_at").strftime("%d-%b-%Y %I:%M %p") if n.get("created_at") else ""
        })
    return jsonify({
        "notifications": items,
        "unread_count": unread_count
    })

@application_bp.route("/notifications/open/<enc_notif:notif_id>")
@login_required
def open_notification(notif_id):
    """
    Reliable Notification Opening Route:
    1. Verifies notification belongs strictly to `current_user`.
    2. Verifies target resource access (Application OR News) BEFORE marking read and redirecting.
    3. Atomically marks `is_read=True` in MongoDB and audits read-state transition.
    4. Redirects to the authorized destination resource.
    """
    db = get_db()
    nid = to_object_id(notif_id)
    uid = to_object_id(current_user.id)
    if not nid or not uid:
        return redirect(url_for("applications.notifications_page"))

    notif = db.notifications.find_one({"_id": nid, "user_id": uid})
    if not notif:
        log_audit_event(
            action="unauthorized_access_attempt",
            resource_type="notification",
            resource_id=str(notif_id),
            user=current_user,
            remarks="Attempted to open non-existent or another user's notification."
        )
        flash("Notification not found or access denied.", "warning")
        return redirect(url_for("applications.notifications_page"))

    link = notif.get("link") or "#"
    res_type = notif.get("resource_type") or notif.get("category") or ""
    res_id = notif.get("resource_id") or ""

    destination = None
    # Target Resource Authorization Check before revealing / redirecting (always emit encrypted URLs)
    if res_type == "application" or link.startswith("/applications/view/"):
        target_app_id = (res_id or link.split("/applications/view/")[-1]).strip().upper()
        app_doc = db.applications.find_one({"application_id": target_app_id})
        if not app_doc or not can_access_application(app_doc, current_user):
            abort(403, description="You are not authorized to access the linked application.")
        destination = url_for("applications.view", app_id=target_app_id)
    elif res_type == "news" or link.startswith("/news/view/"):
        target_news_id = (res_id or link.split("/news/view/")[-1]).strip().upper()
        news_doc = db.news.find_one({"news_id": target_news_id})
        from services.news_service import can_user_view_news
        if not news_doc or not can_user_view_news(news_doc, current_user):
            abort(403, description="You are not authorized to access the linked announcement.")
        destination = url_for("news.view", news_id=target_news_id)
    elif link.startswith("/official-notifications/view/"):
        target_on_id = (res_id or link.split("/official-notifications/view/")[-1]).strip().upper()
        destination = url_for("official_notifications.view", notification_id=target_on_id)

    mark_notification_as_read(nid, user_id=uid)
    log_audit_event(
        action="notification_marked_read",
        resource_type="notification",
        resource_id=str(nid),
        user=current_user,
        previous_state="unread" if not notif.get("is_read") else "read",
        new_state="read",
        remarks=notif.get("title", "")
    )

    if not destination:
        destination = link if is_safe_redirect_url(link) else url_for("applications.notifications_page")
    return redirect(destination)

@application_bp.route("/api/notifications/read/<enc_notif:notif_id>", methods=["POST"])
@login_required
def api_read_notification(notif_id):
    """Marks a single notification as read (ownership enforced) and returns updated backend unread count."""
    success = mark_notification_as_read(notif_id, user_id=current_user.id)
    if success:
        log_audit_event(
            action="notification_marked_read",
            resource_type="notification",
            resource_id=str(notif_id),
            user=current_user,
            new_state="read"
        )
    unread_count = get_unread_notification_count(current_user.id)
    return jsonify({"success": success, "unread_count": unread_count})

@application_bp.route("/api/notifications/unread/<enc_notif:notif_id>", methods=["POST"])
@login_required
def api_unread_notification(notif_id):
    """Marks a single notification back as unread (ownership enforced) and returns updated backend unread count."""
    success = mark_notification_as_unread(notif_id, user_id=current_user.id)
    if success:
        log_audit_event(
            action="notification_marked_unread",
            resource_type="notification",
            resource_id=str(notif_id),
            user=current_user,
            new_state="unread"
        )
    unread_count = get_unread_notification_count(current_user.id)
    return jsonify({"success": success, "unread_count": unread_count})

@application_bp.route("/api/notifications/read-all", methods=["POST"])
@login_required
def api_read_all_notifications():
    """Marks all notifications as read for current user and returns updated backend unread count."""
    cat_filter = request.args.get("category", "all").strip().lower()
    success = mark_all_notifications_as_read(
        current_user.id,
        category_filter=cat_filter if cat_filter in ("application", "news") else None
    )
    if success:
        log_audit_event(
            action="notifications_marked_all_read",
            resource_type="notification",
            resource_id=str(current_user.id),
            user=current_user,
            new_state="all_read"
        )
    unread_count = get_unread_notification_count(current_user.id)
    return jsonify({"success": success, "unread_count": unread_count})

@application_bp.route("/notifications")
@login_required
def notifications_page():
    """Dedicated server-side paginated notifications page with read/unread and category filters."""
    filter_type = request.args.get("filter", "all").strip().lower()
    if filter_type not in ("all", "unread", "read"):
        filter_type = "all"
    category_filter = request.args.get("category", "all").strip().lower()
    if category_filter not in ("all", "application", "news"):
        category_filter = "all"

    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    notifs, pagination_meta, unread_count = get_user_notifications_paginated(
        user_id=current_user.id,
        read_filter=filter_type,
        category_filter=category_filter,
        page=page,
        page_size=page_size
    )
    return render_template(
        "notifications.html",
        notifications=notifs,
        pagination=pagination_meta,
        unread_count=unread_count,
        filter_type=filter_type,
        category_filter=category_filter
    )

# =============================================================================
# GLOBAL SEARCH BAR ROUTES (Requirement 6)
# =============================================================================

@application_bp.route("/api/search")
@login_required
def api_search():
    """Returns live JSON search suggestions across applications and people."""
    q = request.args.get("q", "").strip()
    from services.search_service import perform_global_search
    results = perform_global_search(q, current_user, limit_per_section=5)
    return jsonify(results)

@application_bp.route("/search")
@login_required
def search_page():
    """Renders the paginated comprehensive search results page across all 6 categories."""
    q = request.args.get("q", "").strip()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    from services.search_service import perform_global_search
    from services.pagination_service import paginate_sequence
    results = perform_global_search(q, current_user, limit_per_section=100)
    combined = []
    for a in results["applications"]:
        combined.append({"kind": "application", "data": a})
    for on in results["official_notifications"]:
        combined.append({"kind": "official_notification", "data": on})
    for nw in results["official_news"]:
        combined.append({"kind": "official_news", "data": nw})
    for s in results["students"]:
        combined.append({"kind": "student", "data": s})
    for f in results["faculty"]:
        combined.append({"kind": "faculty", "data": f})
    for st in results["staff"]:
        combined.append({"kind": "staff", "data": st})

    paged_combined, pagination_meta = paginate_sequence(combined, page=page, page_size=page_size)
    paged_results = {
        "applications": [item["data"] for item in paged_combined if item["kind"] == "application"],
        "official_notifications": [item["data"] for item in paged_combined if item["kind"] == "official_notification"],
        "official_news": [item["data"] for item in paged_combined if item["kind"] == "official_news"],
        "students": [item["data"] for item in paged_combined if item["kind"] == "student"],
        "faculty": [item["data"] for item in paged_combined if item["kind"] == "faculty"],
        "staff": [item["data"] for item in paged_combined if item["kind"] == "staff"],
        "total_count": results["total_count"],
        "query": q
    }
    return render_template(
        "search_results.html",
        results=paged_results,
        paged_items=paged_combined,
        pagination=pagination_meta,
        query=q
    )


@application_bp.route("/member/<enc_user:user_id>")
@login_required
def member_profile(user_id):
    """
    Authorized member directory profile view used when clicking student, faculty,
    or staff results in Global Search or directories.
    Authorization is verified independently on the backend.
    """
    db = get_db()
    target_oid = to_object_id(user_id)
    if not target_oid:
        abort(404)

    target_user = db.users.find_one({"_id": target_oid}, {"password_hash": 0})
    if not target_user:
        abort(404)

    from services.search_service import can_user_view_member_profile
    allowed, show_phone, err_reason = can_user_view_member_profile(current_user, target_user)
    if not allowed:
        log_audit_event(
            action="unauthorized_profile_access",
            resource_type="user",
            resource_id=str(target_oid),
            user=current_user,
            new_state="blocked",
            remarks=err_reason or "Unauthorized attempt to view member profile."
        )
        abort(403, description=err_reason or "You are not authorized to view this member profile.")

    dept = db.departments.find_one({"_id": target_user.get("department_id")}) if target_user.get("department_id") else None

    linked_record = None
    cat = target_user.get("member_category", "")
    if cat == "Student" or target_user.get("role") == "student":
        linked_record = db.students.find_one({"user_id": target_oid})
    elif cat == "Academic Staff" or target_user.get("role") in ("faculty", "hod"):
        linked_record = db.faculty.find_one({"user_id": target_oid})
    elif cat == "Administrative Staff" or target_user.get("role") in ("staff", "department_admin"):
        linked_record = db.staff.find_one({"user_id": target_oid})

    return render_template(
        "member_profile.html",
        member=target_user,
        department=dept,
        linked_record=linked_record,
        show_phone=show_phone
    )
