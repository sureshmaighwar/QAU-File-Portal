from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import current_user
from database import get_db, to_object_id
from auth import student_required
from services.validation import validate_phone
from services.account_service import utc_now

student_bp = Blueprint("student", __name__, url_prefix="/student")

def get_current_student_record():
    """Fetches the student document linked to the current logged-in student user."""
    db = get_db()
    uid = to_object_id(current_user.id)
    stu = db.students.find_one({"user_id": uid})
    if not stu and current_user.linked_record_id:
        stu = db.students.find_one({"_id": to_object_id(current_user.linked_record_id)})
    return stu

@student_bp.route("/dashboard")
@student_required
def dashboard():
    """Student dashboard displaying academic profile and applications."""
    stu = get_current_student_record()
    if not stu:
        flash("Student profile record could not be loaded.", "warning")
        return redirect(url_for("auth.logout"))

    db = get_db()
    dept = db.departments.find_one({"_id": stu.get("department_id")})
    current_session = stu.get("academic_semester") or "Fall 2026"
    uid = to_object_id(current_user.id)

    # My submitted applications
    my_requests = list(db.applications.find({"sender_id": uid}).sort("created_at", -1).limit(5))
    my_requests_count = db.applications.count_documents({"sender_id": uid})

    from services.official_notification_service import get_dashboard_official_comms
    comms = get_dashboard_official_comms(current_user, db=db)

    stats = {
        "program": stu.get("program", "N/A"),
        "academic_semester": current_session,
        "registration_number": stu.get("registration_number", "N/A"),
        "designation": stu.get("designation", current_user.designation or "BS Student"),
        "member_category": "Student",
        "system_role": "Student",
        "department_name": dept.get("name") if dept else "N/A",
        "my_requests_count": my_requests_count,
        "official_notif_count": comms["official_notif_count"],
        "official_news_count": comms["official_news_count"]
    }

    return render_template(
        "student/dashboard.html",
        student=stu,
        department=dept,
        stats=stats,
        my_requests=my_requests,
        recent_official_notifs=comms["recent_official_notifs"]
    )

@student_bp.route("/profile", methods=["GET", "POST"])
@student_required
def profile():
    """Student profile view and contact information updates."""
    stu = get_current_student_record()
    if not stu:
        flash("Student profile could not be found.", "danger")
        return redirect(url_for("student.dashboard"))

    db = get_db()
    dept = db.departments.find_one({"_id": stu.get("department_id")})

    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        v_phone_ok, clean_phone, phone_err = validate_phone(phone)
        if not v_phone_ok:
            flash(f"Phone Error: {phone_err}", "danger")
            return render_template("student/profile.html", student=stu, department=dept)

        now = utc_now()
        db.students.update_one({"_id": stu["_id"]}, {"$set": {"phone": clean_phone, "updated_at": now}})
        db.users.update_one({"_id": to_object_id(current_user.id)}, {"$set": {"phone": clean_phone, "updated_at": now}})
        
        flash("Your contact phone number has been updated.", "success")
        return redirect(url_for("student.profile"))

    return render_template("student/profile.html", student=stu, department=dept)
