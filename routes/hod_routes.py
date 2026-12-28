from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import current_user
from pymongo import ASCENDING, DESCENDING
from database import get_db, to_object_id
from auth import hod_required
from services.pagination_service import parse_pagination_params, paginate_cursor
from services.security_utils import escape_regex
from services.account_service import (
    appoint_department_admin, revoke_department_admin,
    set_dept_admin_official_notification_permission
)
from services.audit_service import log_audit_event
from services.application_service import (
    hod_decision, reopen_application,
    hod_return_for_revision, hod_forward_to_next_department
)

hod_bp = Blueprint("hod", __name__, url_prefix="/hod")

def get_hod_department():
    """Returns the department belonging to the logged-in HOD."""
    if not current_user.department_id:
        abort(403, description="No department is assigned to your HOD account.")
    dept_oid = to_object_id(current_user.department_id)
    db = get_db()
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        abort(403, description="Assigned department was not found.")
    return dept

@hod_bp.route("/dashboard")
@hod_required
def dashboard():
    """HOD Executive Dashboard: Pending approvals, department overview, and admin status."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()

    # Approvals waiting for HOD
    pending_approvals = list(db.applications.find({
        "current_department_id": dept_id,
        "status": "pending_hod_approval"
    }).sort("updated_at", -1))
    pending_count = len(pending_approvals)

    # All applications involving this department
    total_apps_count = db.applications.count_documents({
        "$or": [
            {"origin_department_id": dept_id},
            {"destination_department_id": dept_id},
            {"current_department_id": dept_id}
        ]
    })
    approved_apps_count = db.applications.count_documents({
        "origin_department_id": dept_id,
        "origin_hod_approval.approved": True
    })

    # Department members breakdown
    academic_count = db.users.count_documents({"department_id": dept_id, "member_category": "Academic Staff"})
    admin_staff_count = db.users.count_documents({"department_id": dept_id, "member_category": "Administrative Staff"})
    students_count = db.users.count_documents({"department_id": dept_id, "member_category": "Student"})

    # Current Department Admin
    admin_user = None
    if dept.get("admin_user_id"):
        admin_user = db.users.find_one({"_id": dept["admin_user_id"]})

    # Recent applications (limit 5)
    recent_apps = list(db.applications.find({
        "$or": [
            {"origin_department_id": dept_id},
            {"destination_department_id": dept_id},
            {"current_department_id": dept_id}
        ]
    }).sort("updated_at", -1).limit(5))

    from services.official_notification_service import get_dashboard_official_comms
    comms = get_dashboard_official_comms(current_user, db=db)

    stats = {
        "pending_count": pending_count,
        "total_apps": total_apps_count,
        "approved_apps": approved_apps_count,
        "academic_staff": academic_count,
        "admin_staff": admin_staff_count,
        "students": students_count,
        "official_notif_count": comms["official_notif_count"],
        "official_news_count": comms["official_news_count"]
    }

    return render_template(
        "hod/dashboard.html",
        department=dept,
        stats=stats,
        pending_approvals=pending_approvals[:5],
        recent_apps=recent_apps,
        admin_user=admin_user,
        recent_official_notifs=comms["recent_official_notifs"]
    )

@hod_bp.route("/pending-approvals")
@hod_required
def pending_approvals():
    """Paginated list of all applications waiting for HOD formal decision."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()

    query = {
        "current_department_id": dept_id,
        "status": "pending_hod_approval"
    }
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            query["$or"] = [
                {"application_id": regex},
                {"subject": regex},
                {"sender_name": regex}
            ]

    approvals, pagination_meta = paginate_cursor(
        db.applications, query, sort_spec=[("updated_at", DESCENDING)], page=page, page_size=page_size
    )

    return render_template(
        "hod/pending_approvals.html",
        department=dept,
        approvals=approvals,
        pagination=pagination_meta,
        search=search
    )

@hod_bp.route("/decision/<enc_app:app_id>", methods=["POST"])
@hod_required
def submit_decision(app_id):
    """Processes HOD decision: approve, reject, or return with optional confidential notes."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()

    app_doc = db.applications.find_one({"application_id": app_id.strip().upper()})
    if not app_doc:
        flash("Application record not found.", "danger")
        return redirect(url_for("hod.pending_approvals"))

    if str(app_doc.get("current_department_id")) != str(dept_id):
        flash("This application is not currently under your department's jurisdiction.", "danger")
        return redirect(url_for("hod.pending_approvals"))

    decision = request.form.get("decision", "").strip().lower()
    remarks = request.form.get("remarks", "").strip()
    confidential_notes = request.form.get("confidential_notes", "").strip()

    if decision not in ["approve", "reject", "return", "forward_next"]:
        flash("Invalid decision selected.", "danger")
        return redirect(url_for("applications.view", app_id=app_id))

    clean_id = app_id.strip().upper()

    if decision == "forward_next":
        next_department_id = request.form.get("next_department_id")
        if not next_department_id:
            flash("Please select the next department to forward the application to.", "warning")
            return redirect(url_for("applications.view", app_id=app_id))
        success, msg = hod_forward_to_next_department(
            app_id=clean_id,
            next_department_id=next_department_id,
            hod_user=current_user,
            remarks=remarks,
            confidential_notes=confidential_notes
        )
    elif decision == "return":
        return_to_user_id = request.form.get("return_to_user_id")
        if not return_to_user_id:
            # Fallback to current responsible person or applicant
            return_to_user_id = app_doc.get("current_responsible_user_id") or app_doc.get("sender_id")
        if not return_to_user_id:
            flash("Please select a member to return this application to.", "warning")
            return redirect(url_for("applications.view", app_id=app_id))
        success, msg = hod_return_for_revision(
            app_id=clean_id,
            return_to_user_id=return_to_user_id,
            hod_user=current_user,
            instructions=remarks,
            confidential_notes=confidential_notes
        )
    else:
        # approve or reject
        success, msg = hod_decision(
            app_id=clean_id,
            hod_user=current_user,
            decision=decision,
            remarks=remarks,
            confidential_notes=confidential_notes
        )

    if success:
        flash(msg, "success")
    else:
        flash(msg, "danger")

    return redirect(url_for("applications.view", app_id=app_id))

@hod_bp.route("/reopen/<enc_app:app_id>", methods=["POST"])
@hod_required
def reopen_app(app_id):
    """
    HOD reopens a closed application with a mandatory justification reason.
    Requirement 3: Only an authorized HOD can reopen.
    """
    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("A mandatory reason is required to reopen a closed application.", "warning")
        return redirect(url_for("applications.view", app_id=app_id))

    success, msg = reopen_application(app_id.strip().upper(), current_user, reason)
    if success:
        flash(msg, "success")
    else:
        flash(msg, "danger")

    return redirect(url_for("applications.view", app_id=app_id))

@hod_bp.route("/appoint-admin", methods=["GET", "POST"])
@hod_required
def appoint_admin():
    """Allows HOD to appoint or replace the Department Admin from eligible Faculty or Administrative Staff."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()

    if request.method == "POST":
        admin_user_id = request.form.get("admin_user_id", "").strip()
        if not admin_user_id:
            flash("Please select an eligible Faculty or Administrative Staff member to appoint.", "warning")
            return redirect(url_for("hod.appoint_admin"))

        success, msg = appoint_department_admin(dept_id, admin_user_id, current_user)
        if success:
            flash(msg, "success")
        else:
            log_audit_event(
                action="blocked_dept_admin_appointment",
                resource_type="department",
                resource_id=str(dept_id),
                user=current_user,
                department_id=dept_id,
                department_name=dept.get("name"),
                new_state="blocked",
                remarks=msg
            )
            flash(msg, "danger")
        return redirect(url_for("hod.appoint_admin"))

    # Eligible Faculty (Academic Staff) and Administrative Staff from HOD's own department
    admin_candidates = list(db.users.find({
        "department_id": dept_id,
        "member_category": {"$in": ["Academic Staff", "Administrative Staff"]},
        "role": {"$in": ["faculty", "staff", "department_admin"]},
        "is_active": True
    }).sort([("member_category", 1), ("full_name", 1)]))

    # Current Department Admin
    current_admin = None
    if dept.get("admin_user_id"):
        current_admin = db.users.find_one({"_id": dept["admin_user_id"]})

    # Appointment History
    admin_history = list(db.dept_admin_history.find({
        "department_id": dept_id
    }).sort("appointment_date", -1))

    return render_template(
        "hod/appoint_admin.html",
        department=dept,
        candidates=admin_candidates,
        current_admin=current_admin,
        admin_history=admin_history
    )


@hod_bp.route("/revoke-admin", methods=["POST"])
@hod_required
def revoke_admin():
    """Allows HOD to revoke the current Department Admin appointment."""
    dept = get_hod_department()
    success, msg = revoke_department_admin(dept["_id"], current_user)
    flash(msg, "success" if success else "danger")
    return redirect(url_for("hod.appoint_admin"))


@hod_bp.route("/official-notification-permission", methods=["POST"])
@hod_required
def toggle_admin_official_notification_permission():
    """HOD grants or revokes Department Admin's direct publishing permission for Official Notifications."""
    dept = get_hod_department()
    action = request.form.get("permission_action", "").strip().lower()
    allowed = action == "grant"
    success, msg = set_dept_admin_official_notification_permission(dept["_id"], allowed, current_user)
    flash(msg, "success" if success else "danger")
    return redirect(url_for("hod.appoint_admin"))

@hod_bp.route("/applications")
@hod_required
def applications():
    """All paginated applications related to the HOD's department."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()

    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    status_filter = request.args.get("status", "").strip().lower()
    search = request.args.get("search", "").strip()
    sort_by = request.args.get("sort", "newest").strip().lower()

    and_conds = [{
        "$or": [
            {"origin_department_id": dept_id},
            {"destination_department_id": dept_id},
            {"current_department_id": dept_id}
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
                    {"sender_name": regex},
                    {"sender_identifier": regex}
                ]
            })

    query = {"$and": and_conds} if len(and_conds) > 1 else and_conds[0]
    sort_spec = [("created_at", ASCENDING)] if sort_by == "oldest" else [("updated_at", DESCENDING)]
    apps, pagination_meta = paginate_cursor(
        db.applications, query, sort_spec=sort_spec, page=page, page_size=page_size
    )

    return render_template(
        "hod/applications.html",
        department=dept,
        applications=apps,
        pagination=pagination_meta,
        status_filter=status_filter,
        search=search,
        sort_by=sort_by
    )

@hod_bp.route("/members")
@hod_required
def members():
    """Paginated read-only view of department roster for HOD."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()

    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    category_filter = request.args.get("category", "").strip()
    search = request.args.get("search", "").strip()
    query = {"department_id": dept_id}
    if category_filter:
        query["member_category"] = category_filter
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            query["$or"] = [
                {"full_name": regex},
                {"username": regex},
                {"email": regex},
                {"designation": regex}
            ]

    members_list, pagination_meta = paginate_cursor(
        db.users, query, sort_spec=[("member_category", ASCENDING), ("full_name", ASCENDING)],
        page=page, page_size=page_size
    )

    return render_template(
        "hod/members.html",
        department=dept,
        members=members_list,
        pagination=pagination_meta,
        category_filter=category_filter,
        search=search
    )
