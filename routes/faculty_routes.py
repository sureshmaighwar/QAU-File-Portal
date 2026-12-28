from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import current_user
from database import get_db, to_object_id
from auth import faculty_required
from services.validation import validate_phone
from services.account_service import utc_now

faculty_bp = Blueprint("faculty", __name__, url_prefix="/faculty")

def get_current_faculty_record():
    """Fetches the faculty document linked to the current logged-in faculty user."""
    db = get_db()
    uid = to_object_id(current_user.id)
    fac = db.faculty.find_one({"user_id": uid})
    if not fac and current_user.linked_record_id:
        fac = db.faculty.find_one({"_id": to_object_id(current_user.linked_record_id)})
    return fac

@faculty_bp.route("/dashboard")
@faculty_required
def dashboard():
    """Faculty dashboard showing academic profile, assigned tasks, and my requests."""
    fac = get_current_faculty_record()
    if not fac:
        flash("Faculty profile record could not be loaded.", "warning")
        return redirect(url_for("auth.logout"))

    db = get_db()
    dept = db.departments.find_one({"_id": fac.get("department_id")})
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
        "designation": fac.get("designation", current_user.designation or "Faculty Member"),
        "faculty_id": fac.get("faculty_id", "N/A"),
        "department_name": dept.get("name") if dept else "N/A",
        "member_category": "Academic Staff",
        "system_role": "Faculty",
        "assigned_count": assigned_count,
        "my_requests_count": my_requests_count,
        "official_notif_count": comms["official_notif_count"],
        "official_news_count": comms["official_news_count"]
    }

    return render_template(
        "faculty/dashboard.html",
        faculty=fac,
        department=dept,
        stats=stats,
        assigned_tasks=assigned_tasks,
        my_requests=my_requests,
        recent_official_notifs=comms["recent_official_notifs"]
    )

@faculty_bp.route("/profile", methods=["GET", "POST"])
@faculty_required
def profile():
    """Faculty profile view and editing of permitted contact details."""
    fac = get_current_faculty_record()
    if not fac:
        flash("Faculty record not found.", "danger")
        return redirect(url_for("faculty.dashboard"))

    db = get_db()
    dept = db.departments.find_one({"_id": fac.get("department_id")})

    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        v_phone_ok, clean_phone, phone_err = validate_phone(phone)
        if not v_phone_ok:
            flash(f"Phone Error: {phone_err}", "danger")
            return render_template("faculty/profile.html", faculty=fac, department=dept)

        now = utc_now()
        db.faculty.update_one({"_id": fac["_id"]}, {"$set": {"phone": clean_phone, "updated_at": now}})
        db.users.update_one({"_id": to_object_id(current_user.id)}, {"$set": {"phone": clean_phone, "updated_at": now}})
        
        flash("Your contact details have been updated successfully.", "success")
        return redirect(url_for("faculty.profile"))

    return render_template("faculty/profile.html", faculty=fac, department=dept)
