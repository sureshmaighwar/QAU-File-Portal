from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import current_user
from database import get_db, to_object_id
from auth import staff_required
from services.validation import validate_phone
from services.account_service import utc_now

staff_bp = Blueprint("staff", __name__, url_prefix="/staff")

def get_current_staff_record():
    """Fetches the staff document linked to the current logged-in staff user."""
    db = get_db()
    uid = to_object_id(current_user.id)
    staff_doc = db.staff.find_one({"user_id": uid})
    if not staff_doc and current_user.linked_record_id:
        staff_doc = db.staff.find_one({"_id": to_object_id(current_user.linked_record_id)})
    return staff_doc

@staff_bp.route("/dashboard")
@staff_required
def dashboard():
    """Staff dashboard showing profile information, assigned tasks, and my requests."""
    staff_doc = get_current_staff_record()
    db = get_db()
    dept = current_user.get_department()
    uid = to_object_id(current_user.id)

    # Assigned tasks
    assigned_tasks = list(db.applications.find({"current_assigned_to_id": uid}).sort("updated_at", -1).limit(5))
    assigned_count = db.applications.count_documents({"current_assigned_to_id": uid})

    # My submitted applications
    my_requests = list(db.applications.find({"sender_id": uid}).sort("created_at", -1).limit(5))
    my_requests_count = db.applications.count_documents({"sender_id": uid})

    from services.official_notification_service import get_dashboard_official_comms
    comms = get_dashboard_official_comms(current_user, db=db)

    stats = {
        "member_category": current_user.member_category or (staff_doc.get("member_category") if staff_doc else "Administrative Staff"),
        "designation": current_user.designation or (staff_doc.get("designation") if staff_doc else "Department Staff"),
        "employee_id": staff_doc.get("employee_id") if staff_doc else "N/A",
        "department_name": dept.get("name") if dept else "N/A",
        "system_role": "Administrative Staff",
        "assigned_count": assigned_count,
        "my_requests_count": my_requests_count,
        "official_notif_count": comms["official_notif_count"],
        "official_news_count": comms["official_news_count"]
    }

    return render_template(
        "staff/dashboard.html",
        staff=staff_doc,
        department=dept,
        stats=stats,
        assigned_tasks=assigned_tasks,
        my_requests=my_requests,
        recent_official_notifs=comms["recent_official_notifs"]
    )

@staff_bp.route("/profile", methods=["GET", "POST"])
@staff_required
def profile():
    """Staff profile view and permitted contact number editing."""
    staff_doc = get_current_staff_record()
    db = get_db()
    dept = current_user.get_department()

    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        v_phone_ok, clean_phone, phone_err = validate_phone(phone)
        if not v_phone_ok:
            flash(f"Phone Error: {phone_err}", "danger")
            return render_template("staff/profile.html", staff=staff_doc, department=dept)

        now = utc_now()
        uid = to_object_id(current_user.id)
        db.users.update_one({"_id": uid}, {"$set": {"phone": clean_phone, "updated_at": now}})
        if staff_doc:
            db.staff.update_one({"_id": staff_doc["_id"]}, {"$set": {"phone": clean_phone, "updated_at": now}})

        flash("Your contact phone number has been updated successfully.", "success")
        return redirect(url_for("staff.profile"))

    return render_template("staff/profile.html", staff=staff_doc, department=dept)

