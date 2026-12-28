import io
import csv
from datetime import datetime, timezone
from flask import (
    Blueprint, render_template, request, redirect, 
    url_for, flash, session, Response, abort
)
from flask_login import current_user
from pymongo import ASCENDING, DESCENDING
from database import get_db, to_object_id, get_academic_sessions
from auth import super_admin_required, hash_password
from services.pagination_service import parse_pagination_params, paginate_cursor, paginate_sequence
from services.security_utils import escape_regex
from services.validation import (
    validate_name, validate_email, validate_phone,
    validate_username, validate_code, validate_password,
    validate_designation, validate_hod_eligibility,
    validate_academic_session, FACULTY_DESIGNATIONS
)
from services.account_service import (
    create_hod_account, update_hod_account,
    appoint_existing_faculty_as_hod, replace_department_hod,
    toggle_user_active_status, reset_user_password,
    is_username_taken, is_email_taken, utc_now
)
from services.student_import import generate_sample_csv

super_admin_bp = Blueprint("super_admin", __name__, url_prefix="/super-admin")

# ==============================================================================
# DASHBOARD
# ==============================================================================
@super_admin_bp.route("/dashboard")
@super_admin_required
def dashboard():
    """University-wide overview with real MongoDB statistics."""
    db = get_db()
    
    # University Statistics
    total_departments = db.departments.count_documents({})
    total_hods = db.users.count_documents({"role": "hod"})
    total_faculty = db.users.count_documents({"role": "faculty"})
    total_staff = db.users.count_documents({"role": "staff"})
    total_students = db.users.count_documents({"role": "student"})
    total_active_users = db.users.count_documents({"is_active": True})
    total_inactive_users = db.users.count_documents({"is_active": False})
    
    # Applications Statistics
    total_applications = db.applications.count_documents({})
    pending_applications = db.applications.count_documents({"status": "pending_hod_approval"})
    processing_applications = db.applications.count_documents({"status": {"$in": ["submitted", "under_processing", "returned", "forwarded"]}})
    completed_applications = db.applications.count_documents({
        "$or": [
            {"status": {"$in": ["completed", "approved"]}},
            {"status": "closed", "final_decision": "approved"}
        ]
    })
    rejected_applications = db.applications.count_documents({
        "$or": [
            {"status": "rejected"},
            {"status": "closed", "final_decision": "rejected"}
        ]
    })

    from services.official_notification_service import get_dashboard_official_comms
    comms = get_dashboard_official_comms(current_user, db=db)

    # Recent Activities (sorted by created_at desc)
    recent_departments = list(db.departments.find().sort("created_at", -1).limit(5))
    recent_students = list(db.students.find().sort("created_at", -1).limit(5))
    recent_faculty = list(db.faculty.find().sort("created_at", -1).limit(5))
    recent_applications = list(db.applications.find().sort("created_at", -1).limit(6))
    
    # Map department IDs to names for recent students and faculty
    dept_map = {d["_id"]: d.get("name", "N/A") for d in db.departments.find()}
    for s in recent_students:
        s["department_name"] = dept_map.get(s.get("department_id"), "N/A")
    for f in recent_faculty:
        f["department_name"] = dept_map.get(f.get("department_id"), "N/A")

    stats = {
        "departments": total_departments,
        "hods": total_hods,
        "faculty": total_faculty,
        "staff": total_staff,
        "students": total_students,
        "total_members": total_faculty + total_staff + total_students,
        "active_users": total_active_users,
        "inactive_users": total_inactive_users,
        "total_applications": total_applications,
        "pending_applications": pending_applications,
        "processing_applications": processing_applications,
        "completed_applications": completed_applications,
        "rejected_applications": rejected_applications,
        "official_notif_count": comms["official_notif_count"],
        "official_news_count": comms["official_news_count"]
    }

    return render_template(
        "super_admin/dashboard.html",
        stats=stats,
        recent_departments=recent_departments,
        recent_students=recent_students,
        recent_faculty=recent_faculty,
        recent_applications=recent_applications,
        recent_official_notifs=comms["recent_official_notifs"]
    )

# ==============================================================================
# DEPARTMENT MANAGEMENT
# ==============================================================================
@super_admin_bp.route("/departments")
@super_admin_required
def departments():
    """Lists paginated university departments with search and status filtering."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "")
    
    query = {}
    if search:
        esc = escape_regex(search)
        if esc:
            query["$or"] = [
                {"name": {"$regex": esc, "$options": "i"}},
                {"code": {"$regex": esc, "$options": "i"}}
            ]
    if status_filter == "active":
        query["is_active"] = True
    elif status_filter == "inactive":
        query["is_active"] = False

    depts, pagination_meta = paginate_cursor(
        db.departments, query, sort_spec=[("name", ASCENDING)], page=page, page_size=page_size
    )
    
    # Enrich paginated page items cleanly
    for d in depts:
        hod_doc = None
        if d.get("hod_user_id"):
            hod_doc = db.users.find_one({"_id": d["hod_user_id"]})
        d["hod"] = hod_doc
        d["faculty_count"] = db.faculty.count_documents({"department_id": d["_id"]})
        d["staff_count"] = db.staff.count_documents({"department_id": d["_id"]})
        d["student_count"] = db.students.count_documents({"department_id": d["_id"]})

    return render_template(
        "super_admin/departments.html",
        departments=depts,
        pagination=pagination_meta,
        search=search,
        status_filter=status_filter
    )

@super_admin_bp.route("/departments/add", methods=["GET", "POST"])
@super_admin_required
def add_department():
    """Creates a new department with validation and optional HOD assignment."""
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        code = request.form.get("code", "").strip().upper()
        description = request.form.get("description", "").strip()
        is_active = request.form.get("is_active") == "on"
        hod_user_id = request.form.get("hod_user_id", "").strip()
        
        # Validation
        v_name_ok, clean_name, name_err = validate_name(name)
        if not v_name_ok:
            flash(f"Department Name Error: {name_err}", "danger")
            return render_template("super_admin/department_form.html", form_data=request.form, hods=get_unassigned_hods())
            
        v_code_ok, clean_code, code_err = validate_code(code, "Department Code")
        if not v_code_ok:
            flash(f"Department Code Error: {code_err}", "danger")
            return render_template("super_admin/department_form.html", form_data=request.form, hods=get_unassigned_hods())
            
        # Prevent duplicate department code
        if db.departments.find_one({"code": clean_code}):
            flash(f"Department code '{clean_code}' already exists! Department codes must be unique.", "danger")
            return render_template("super_admin/department_form.html", form_data=request.form, hods=get_unassigned_hods())

        now = utc_now()
        dept_doc = {
            "name": clean_name,
            "code": clean_code,
            "description": description,
            "hod_user_id": to_object_id(hod_user_id) if hod_user_id else None,
            "is_active": is_active,
            "created_at": now,
            "updated_at": now
        }
        res = db.departments.insert_one(dept_doc)
        new_dept_id = res.inserted_id
        
        # If an HOD was selected, update their department_id
        if hod_user_id:
            db.users.update_one(
                {"_id": to_object_id(hod_user_id)},
                {"$set": {"department_id": new_dept_id, "updated_at": now}}
            )

        flash(f"Department '{clean_name}' ({clean_code}) was created successfully!", "success")
        return redirect(url_for("super_admin.departments"))

    return render_template("super_admin/department_form.html", is_edit=False, hods=get_unassigned_hods())

@super_admin_bp.route("/departments/edit/<enc_dept:dept_id>", methods=["GET", "POST"])
@super_admin_required
def edit_department(dept_id):
    """Edits an existing department and manages its HOD assignment."""
    db = get_db()
    doid = to_object_id(dept_id)
    dept = db.departments.find_one({"_id": doid})
    if not dept:
        flash("Department not found.", "danger")
        return redirect(url_for("super_admin.departments"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        code = request.form.get("code", "").strip().upper()
        description = request.form.get("description", "").strip()
        is_active = request.form.get("is_active") == "on"
        hod_user_id = request.form.get("hod_user_id", "").strip()

        v_name_ok, clean_name, name_err = validate_name(name)
        if not v_name_ok:
            flash(f"Department Name Error: {name_err}", "danger")
            return render_template("super_admin/department_form.html", is_edit=True, department=dept, hods=get_eligible_hods(dept["_id"]))

        v_code_ok, clean_code, code_err = validate_code(code, "Department Code")
        if not v_code_ok:
            flash(f"Department Code Error: {code_err}", "danger")
            return render_template("super_admin/department_form.html", is_edit=True, department=dept, hods=get_eligible_hods(dept["_id"]))

        # Check duplicate code
        dup = db.departments.find_one({"code": clean_code, "_id": {"$ne": doid}})
        if dup:
            flash(f"Department code '{clean_code}' is already used by another department.", "danger")
            return render_template("super_admin/department_form.html", is_edit=True, department=dept, hods=get_eligible_hods(dept["_id"]))

        now = utc_now()
        new_hod_oid = to_object_id(hod_user_id) if hod_user_id else None
        old_hod_oid = dept.get("hod_user_id")

        # If HOD changed
        if new_hod_oid != old_hod_oid:
            if old_hod_oid:
                # Clear department from old HOD
                db.users.update_one({"_id": old_hod_oid}, {"$set": {"department_id": None, "updated_at": now}})
            if new_hod_oid:
                # Assign to new HOD
                db.users.update_one({"_id": new_hod_oid}, {"$set": {"department_id": doid, "updated_at": now}})

        db.departments.update_one(
            {"_id": doid},
            {"$set": {
                "name": clean_name,
                "code": clean_code,
                "description": description,
                "hod_user_id": new_hod_oid,
                "is_active": is_active,
                "updated_at": now
            }}
        )

        flash(f"Department '{clean_name}' has been updated successfully.", "success")
        return redirect(url_for("super_admin.departments"))

    return render_template(
        "super_admin/department_form.html",
        is_edit=True,
        department=dept,
        hods=get_eligible_hods(dept["_id"])
    )

@super_admin_bp.route("/departments/view/<enc_dept:dept_id>")
@super_admin_required
def view_department(dept_id):
    """View details of a specific department with enrolled faculty, staff, students, and HOD history."""
    db = get_db()
    doid = to_object_id(dept_id)
    dept = db.departments.find_one({"_id": doid})
    if not dept:
        flash("Department not found.", "danger")
        return redirect(url_for("super_admin.departments"))

    hod = db.users.find_one({"_id": dept.get("hod_user_id")}) if dept.get("hod_user_id") else None
    faculty_list = list(db.faculty.find({"department_id": doid}).sort("faculty_id", 1))
    staff_list = list(db.staff.find({"department_id": doid}).sort("employee_id", 1))
    students_list = list(db.students.find({"department_id": doid}).sort("registration_number", 1))
    hod_history_list = list(db.hod_history.find({"department_id": doid}).sort("created_at", -1))
    
    total_students = db.students.count_documents({"department_id": doid})
    total_faculty = len(faculty_list)
    total_staff = len(staff_list)

    return render_template(
        "super_admin/department_details.html",
        department=dept,
        hod=hod,
        faculty_list=faculty_list,
        staff_list=staff_list,
        students_list=students_list,
        total_faculty=total_faculty,
        total_staff=total_staff,
        total_students=total_students,
        hod_history=hod_history_list
    )

@super_admin_bp.route("/departments/toggle/<enc_dept:dept_id>", methods=["POST"])
@super_admin_required
def toggle_department(dept_id):
    """Soft activate or deactivate a department."""
    db = get_db()
    doid = to_object_id(dept_id)
    dept = db.departments.find_one({"_id": doid})
    if not dept:
        flash("Department not found.", "danger")
        return redirect(url_for("super_admin.departments"))

    new_status = not dept.get("is_active", True)
    db.departments.update_one(
        {"_id": doid},
        {"$set": {"is_active": new_status, "updated_at": utc_now()}}
    )
    status_str = "activated" if new_status else "deactivated"
    flash(f"Department '{dept.get('name')}' has been {status_str}.", "info")
    return redirect(url_for("super_admin.departments"))

# Helper for HOD listings in department forms
def get_unassigned_hods():
    db = get_db()
    return list(db.users.find({"role": "hod", "department_id": None, "is_active": True}))

def get_eligible_hods(current_dept_id):
    db = get_db()
    return list(db.users.find({
        "role": "hod",
        "$or": [
            {"department_id": None},
            {"department_id": current_dept_id}
        ]
    }))

# ==============================================================================
# HOD MANAGEMENT
# ==============================================================================
@super_admin_bp.route("/hods")
@super_admin_required
def hods():
    """Lists paginated Heads of Department (HODs) with search and filters."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "")

    query = {"role": "hod"}
    if search:
        esc = escape_regex(search)
        if esc:
            query["$or"] = [
                {"full_name": {"$regex": esc, "$options": "i"}},
                {"username": {"$regex": esc, "$options": "i"}},
                {"email": {"$regex": esc, "$options": "i"}}
            ]
    if status_filter == "active":
        query["is_active"] = True
    elif status_filter == "inactive":
        query["is_active"] = False

    hod_list, pagination_meta = paginate_cursor(
        db.users, query, sort_spec=[("created_at", DESCENDING)], page=page, page_size=page_size
    )
    
    # Map department info and linked faculty designation
    dept_map = {d["_id"]: d for d in db.departments.find()}
    fac_map = {f["user_id"]: f for f in db.faculty.find({"user_id": {"$in": [h["_id"] for h in hod_list]}})}
    for h in hod_list:
        h["department"] = dept_map.get(h.get("department_id"))
        linked_fac = fac_map.get(h["_id"])
        h["designation"] = linked_fac.get("designation", "Professor") if linked_fac else "Professor"

    return render_template(
        "super_admin/hods.html",
        hods=hod_list,
        pagination=pagination_meta,
        search=search,
        status_filter=status_filter
    )

@super_admin_bp.route("/hods/add", methods=["GET", "POST"])
@super_admin_required
def add_hod():
    """Creates a new HOD and assigns them to a department, ensuring designation eligibility."""
    from flask_login import current_user
    db = get_db()
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        designation = request.form.get("designation", "Professor").strip()
        qualification = request.form.get("qualification", "").strip()
        department_id = request.form.get("department_id", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        is_active = request.form.get("is_active") == "on"

        # Validations
        v_name_ok, clean_name, name_err = validate_name(full_name)
        if not v_name_ok:
            flash(f"Name Error: {name_err}", "danger")
            return render_template("super_admin/hod_form.html", form_data=request.form, departments=departments)

        v_user_ok, clean_user, user_err = validate_username(username)
        if not v_user_ok:
            flash(f"Username Error: {user_err}", "danger")
            return render_template("super_admin/hod_form.html", form_data=request.form, departments=departments)

        v_email_ok, clean_email, email_err = validate_email(email)
        if not v_email_ok:
            flash(f"Email Error: {email_err}", "danger")
            return render_template("super_admin/hod_form.html", form_data=request.form, departments=departments)

        v_phone_ok, clean_phone, phone_err = validate_phone(phone)
        if not v_phone_ok:
            flash(f"Phone Error: {phone_err}", "danger")
            return render_template("super_admin/hod_form.html", form_data=request.form, departments=departments)

        v_pwd_ok, pwd_err = validate_password(password, confirm_password)
        if not v_pwd_ok:
            flash(f"Password Error: {pwd_err}", "danger")
            return render_template("super_admin/hod_form.html", form_data=request.form, departments=departments)

        if not department_id:
            flash("Please select a department for the HOD.", "danger")
            return render_template("super_admin/hod_form.html", form_data=request.form, departments=departments)

        ok, user_id, err = create_hod_account(
            full_name=clean_name,
            username=clean_user,
            email=clean_email,
            phone=clean_phone,
            password=password,
            department_id=department_id,
            designation=designation,
            qualification=qualification,
            is_active=is_active,
            creator_user=current_user
        )

        if not ok:
            flash(err, "danger")
            return render_template("super_admin/hod_form.html", form_data=request.form, departments=departments)

        flash(f"HOD account for '{clean_name}' created successfully with designation '{designation}'!", "success")
        return redirect(url_for("super_admin.hods"))

    return render_template("super_admin/hod_form.html", is_edit=False, departments=departments)

@super_admin_bp.route("/hods/edit/<enc_user:user_id>", methods=["GET", "POST"])
@super_admin_required
def edit_hod(user_id):
    """Edits HOD details and designation."""
    db = get_db()
    uid = to_object_id(user_id)
    hod = db.users.find_one({"_id": uid, "role": "hod"})
    if not hod:
        flash("HOD account not found.", "danger")
        return redirect(url_for("super_admin.hods"))

    fac = db.faculty.find_one({"user_id": uid})
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        designation = request.form.get("designation", "").strip()
        is_active = request.form.get("is_active") == "on"

        v_name_ok, clean_name, name_err = validate_name(full_name)
        if not v_name_ok:
            flash(f"Name Error: {name_err}", "danger")
            return render_template("super_admin/hod_form.html", is_edit=True, hod=hod, faculty=fac, departments=departments)

        v_email_ok, clean_email, email_err = validate_email(email)
        if not v_email_ok:
            flash(f"Email Error: {email_err}", "danger")
            return render_template("super_admin/hod_form.html", is_edit=True, hod=hod, faculty=fac, departments=departments)

        v_phone_ok, clean_phone, phone_err = validate_phone(phone)
        if not v_phone_ok:
            flash(f"Phone Error: {phone_err}", "danger")
            return render_template("super_admin/hod_form.html", is_edit=True, hod=hod, faculty=fac, departments=departments)

        ok, err = update_hod_account(
            user_id=uid,
            full_name=clean_name,
            email=clean_email,
            phone=clean_phone,
            designation=designation,
            is_active=is_active
        )

        if not ok:
            flash(err, "danger")
            return render_template("super_admin/hod_form.html", is_edit=True, hod=hod, faculty=fac, departments=departments)

        flash(f"HOD account for '{clean_name}' has been updated.", "success")
        return redirect(url_for("super_admin.hods"))

    return render_template("super_admin/hod_form.html", is_edit=True, hod=hod, faculty=fac, departments=departments)

@super_admin_bp.route("/hods/replace/<enc_dept:dept_id>", methods=["GET", "POST"])
@super_admin_required
def replace_hod(dept_id):
    """
    Replaces the current HOD of a department:
    - Allows appointing an eligible faculty member (Professor or Associate Professor if no Professor)
    - Demotes previous HOD back to faculty role (preserving faculty profile)
    - Records replacement in hod_history
    """
    from flask_login import current_user
    db = get_db()
    doid = to_object_id(dept_id)
    dept = db.departments.find_one({"_id": doid})
    if not dept:
        flash("Department not found.", "danger")
        return redirect(url_for("super_admin.departments"))

    current_hod = db.users.find_one({"_id": dept.get("hod_user_id")}) if dept.get("hod_user_id") else None
    
    # Department faculty eligible to become HOD
    all_fac = list(db.faculty.find({"department_id": doid, "is_active": True}).sort("full_name", 1))
    candidates = [f for f in all_fac if not current_hod or f.get("user_id") != current_hod["_id"]]

    if request.method == "POST":
        faculty_id = request.form.get("faculty_id", "").strip()
        if not faculty_id:
            flash("Please select a faculty member to appoint as HOD.", "danger")
            return render_template("super_admin/replace_hod.html", department=dept, current_hod=current_hod, candidates=candidates)

        ok, msg = appoint_existing_faculty_as_hod(faculty_id, dept_id, creator_user=current_user)
        if not ok:
            flash(msg, "danger")
            return render_template("super_admin/replace_hod.html", department=dept, current_hod=current_hod, candidates=candidates)

        flash(msg, "success")
        return redirect(url_for("super_admin.hod_history"))

    return render_template("super_admin/replace_hod.html", department=dept, current_hod=current_hod, candidates=candidates)

@super_admin_bp.route("/hod-history")
@super_admin_required
def hod_history():
    """Paginated chronological history of all HOD appointments and replacements."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    dept_filter = request.args.get("department", "")
    query = {}
    if dept_filter:
        doid = to_object_id(dept_filter)
        if doid:
            query["department_id"] = doid

    history_records, pagination_meta = paginate_cursor(
        db.hod_history, query, sort_spec=[("created_at", DESCENDING)], page=page, page_size=page_size
    )
    departments = list(db.departments.find().sort("name", 1))

    return render_template(
        "super_admin/hod_history.html",
        history=history_records,
        pagination=pagination_meta,
        departments=departments,
        dept_filter=dept_filter
    )

@super_admin_bp.route("/hods/toggle/<enc_user:user_id>", methods=["POST"])
@super_admin_required
def toggle_hod(user_id):
    """Activates or deactivates an HOD account."""
    ok, msg = toggle_user_active_status(user_id)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("super_admin.hods"))

@super_admin_bp.route("/hods/reset-password/<enc_user:user_id>", methods=["POST"])
@super_admin_required
def reset_hod_password(user_id):
    """Resets password for an HOD."""
    new_pwd = request.form.get("new_password", "").strip()
    confirm_pwd = request.form.get("confirm_password", "").strip()
    must_change = request.form.get("must_change") == "on"

    ok_pwd, err_pwd = validate_password(new_pwd, confirm_pwd)
    if not ok_pwd:
        flash(f"Password reset failed: {err_pwd}", "danger")
        return redirect(url_for("super_admin.hods"))

    ok, msg = reset_user_password(user_id, new_pwd, must_change=must_change)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("super_admin.hods"))

# ==============================================================================
# FACULTY MANAGEMENT (READ-ONLY FOR SUPER ADMIN)
# Academic management belongs exclusively to HOD. Super Admin is blocked from modifications.
# ==============================================================================
@super_admin_bp.route("/faculty")
@super_admin_required
def faculty():
    """Lists paginated faculty members across all departments in read-only mode."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    dept_filter = request.args.get("department", "")
    status_filter = request.args.get("status", "")
    sort_by = request.args.get("sort", "newest").strip()

    query = {}
    if search:
        esc = escape_regex(search)
        if esc:
            query["$or"] = [
                {"full_name": {"$regex": esc, "$options": "i"}},
                {"faculty_id": {"$regex": esc, "$options": "i"}},
                {"email": {"$regex": esc, "$options": "i"}},
                {"designation": {"$regex": esc, "$options": "i"}}
            ]
    if dept_filter:
        doid = to_object_id(dept_filter)
        if doid:
            query["department_id"] = doid
    if status_filter == "active":
        query["is_active"] = True
    elif status_filter == "inactive":
        query["is_active"] = False

    sort_spec = [("full_name", ASCENDING)] if sort_by == "name_asc" else (
        [("faculty_id", ASCENDING)] if sort_by == "id_asc" else [("created_at", DESCENDING)]
    )
    faculty_list, pagination_meta = paginate_cursor(
        db.faculty, query, sort_spec=sort_spec, page=page, page_size=page_size
    )
    
    # Enrich paginated records cleanly
    dept_map = {d["_id"]: d.get("name") for d in db.departments.find()}
    user_map = {u["_id"]: u for u in db.users.find({"_id": {"$in": [f.get("user_id") for f in faculty_list if f.get("user_id")]}})}
    for f in faculty_list:
        f["department_name"] = dept_map.get(f.get("department_id"), "Unassigned")
        f["user"] = user_map.get(f.get("user_id"))

    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    return render_template(
        "super_admin/faculty.html",
        faculty_list=faculty_list,
        pagination=pagination_meta,
        departments=departments,
        search=search,
        dept_filter=dept_filter,
        status_filter=status_filter,
        sort_by=sort_by
    )

@super_admin_bp.route("/faculty/add", methods=["GET", "POST"])
@super_admin_required
def add_faculty():
    abort(403, description="Super Admin is restricted from adding Faculty. Members are managed by each department's HOD and Department Admin.")

@super_admin_bp.route("/faculty/edit/<enc_fac:fac_id>", methods=["GET", "POST"])
@super_admin_required
def edit_faculty(fac_id):
    abort(403, description="Super Admin is restricted from editing Faculty. Members are managed by each department's HOD and Department Admin.")

@super_admin_bp.route("/faculty/toggle/<enc_fac:fac_id>", methods=["POST"])
@super_admin_required
def toggle_faculty(fac_id):
    abort(403, description="Super Admin is restricted from modifying regular Faculty accounts.")

@super_admin_bp.route("/faculty/reset-password/<enc_fac:fac_id>", methods=["POST"])
@super_admin_required
def reset_faculty_password(fac_id):
    abort(403, description="Super Admin cannot modify individual Faculty accounts directly.")

@super_admin_bp.route("/members/add", methods=["GET", "POST"])
@super_admin_required
def add_member_blocked():
    abort(403, description="Super Admin is restricted from adding regular department members. Only HOD or Department Admin may add Faculty, Staff, or Students.")

@super_admin_bp.route("/members/edit/<enc_user:user_id>", methods=["GET", "POST"])
@super_admin_required
def edit_member_blocked(user_id):
    abort(403, description="Super Admin cannot edit regular department members.")

@super_admin_bp.route("/members/toggle/<enc_user:user_id>", methods=["POST"])
@super_admin_required
def toggle_member_blocked(user_id):
    abort(403, description="Super Admin cannot modify regular department members.")

@super_admin_bp.route("/members/reset-password/<enc_user:user_id>", methods=["POST"])
@super_admin_required
def reset_member_password_blocked(user_id):
    abort(403, description="Super Admin cannot reset passwords for regular department members.")

@super_admin_bp.route("/appoint-admin", methods=["GET", "POST"])
@super_admin_bp.route("/dept-admin/appoint", methods=["GET", "POST"])
@super_admin_required
def appoint_dept_admin_blocked():
    abort(403, description="Super Admin cannot appoint a Department Admin. Only the department's HOD holds Department Admin appointment authority.")

# ==============================================================================
# STUDENT MANAGEMENT (READ-ONLY FOR SUPER ADMIN)
# Academic management belongs exclusively to HOD. Super Admin is blocked from modifications.
# ==============================================================================
@super_admin_bp.route("/students")
@super_admin_required
def students():
    """Lists paginated students across the university in read-only mode with batch / session filters."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    dept_filter = request.args.get("department", "")
    program_filter = request.args.get("program", "").strip()
    batch_filter = (
        request.args.get("batch", "").strip() or 
        request.args.get("academic_semester", "").strip() or 
        request.args.get("semester", "").strip()
    )
    status_filter = request.args.get("status", "")
    sort_by = request.args.get("sort", "roll_asc").strip()

    query = {}
    if search:
        esc = escape_regex(search)
        if esc:
            query["$or"] = [
                {"full_name": {"$regex": esc, "$options": "i"}},
                {"registration_number": {"$regex": esc, "$options": "i"}},
                {"email": {"$regex": esc, "$options": "i"}}
            ]
    if dept_filter:
        doid = to_object_id(dept_filter)
        if doid:
            query["department_id"] = doid
    if program_filter:
        query["program"] = program_filter.upper()
    if batch_filter:
        query["academic_semester"] = batch_filter
    if status_filter == "active":
        query["is_active"] = True
    elif status_filter == "inactive":
        query["is_active"] = False

    # Sort strictly by Registration Number / Roll Number ascending by default (04072213001 first)
    sort_spec = [("full_name", ASCENDING)] if sort_by == "name_asc" else (
        [("registration_number", DESCENDING)] if sort_by == "roll_desc" else [("registration_number", ASCENDING)]
    )
    student_list, pagination_meta = paginate_cursor(
        db.students, query, sort_spec=sort_spec, page=page, page_size=page_size
    )
    
    # Map department details for current page
    dept_map = {d["_id"]: d.get("name") for d in db.departments.find()}
    user_map = {u["_id"]: u for u in db.users.find({"_id": {"$in": [s.get("user_id") for s in student_list if s.get("user_id")]}})}
    for s in student_list:
        s["department_name"] = dept_map.get(s.get("department_id"), "Unassigned")
        s["user"] = user_map.get(s.get("user_id"))

    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    db_batches = [b for b in db.students.distinct("academic_semester") if b]
    default_sessions = get_academic_sessions()
    all_batches = list(dict.fromkeys(db_batches + default_sessions))

    return render_template(
        "super_admin/students.html",
        students=student_list,
        pagination=pagination_meta,
        departments=departments,
        academic_sessions=all_batches,
        search=search,
        dept_filter=dept_filter,
        program_filter=program_filter,
        session_filter=batch_filter,
        status_filter=status_filter,
        sort_by=sort_by
    )

@super_admin_bp.route("/students/add", methods=["GET", "POST"])
@super_admin_required
def add_student():
    abort(403, description="Super Admin is restricted from adding students. Student registration belongs to the HOD and Department Admin.")

@super_admin_bp.route("/students/edit/<enc_stu:stu_id>", methods=["GET", "POST"])
@super_admin_required
def edit_student(stu_id):
    abort(403, description="Super Admin is restricted from editing students. Student registration belongs to the HOD and Department Admin.")

@super_admin_bp.route("/students/toggle/<enc_stu:stu_id>", methods=["POST"])
@super_admin_required
def toggle_student(stu_id):
    abort(403, description="Super Admin is restricted from toggling individual student accounts.")

@super_admin_bp.route("/students/reset-password/<enc_stu:stu_id>", methods=["POST"])
@super_admin_required
def reset_student_password(stu_id):
    abort(403, description="Super Admin cannot modify individual student accounts directly.")

@super_admin_bp.route("/students/import-csv", methods=["GET", "POST"])
@super_admin_required
def import_students_csv():
    abort(403, description="Super Admin is restricted from importing students. Student batch import belongs to the HOD and Department Admin.")

@super_admin_bp.route("/students/sample-csv")
@super_admin_required
def download_sample_csv():
    sample_content = generate_sample_csv()
    return Response(
        sample_content,
        mimetype="text/csv",
        headers={"Content-disposition": "attachment; filename=sample_students.csv"}
    )

# ==============================================================================
# DEPARTMENT MEMBERS MANAGEMENT (READ-ONLY FOR SUPER ADMIN)
# Super Admin can view all department members across categories.
# Modifications belong strictly to Department Admin (HOD).
# ==============================================================================
@super_admin_bp.route("/members")
@super_admin_required
def members():
    """Lists paginated department members across the university with category, department, and role filters."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    dept_filter = request.args.get("department", "")
    category_filter = request.args.get("category", "").strip()
    role_filter = request.args.get("role", "").strip()
    status_filter = request.args.get("status", "")
    sort_by = request.args.get("sort", "code_asc").strip()

    query = {"role": {"$ne": "super_admin"}}
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            stu_hits = [s["user_id"] for s in db.students.find({"registration_number": regex}, {"user_id": 1}) if s.get("user_id")]
            or_clauses = [
                {"full_name": regex},
                {"username": regex},
                {"email": regex},
                {"designation": regex}
            ]
            if stu_hits:
                or_clauses.append({"_id": {"$in": stu_hits}})
            query["$or"] = or_clauses
    if dept_filter:
        doid = to_object_id(dept_filter)
        if doid:
            query["department_id"] = doid
    if category_filter:
        query["member_category"] = category_filter
    if role_filter and role_filter != "super_admin":
        query["role"] = role_filter
    if status_filter == "active":
        query["is_active"] = True
    elif status_filter == "inactive":
        query["is_active"] = False

    members_list = list(db.users.find(query))
    
    student_map = {s["user_id"]: s for s in db.students.find()}
    faculty_map = {f["user_id"]: f for f in db.faculty.find()}
    staff_map = {st["user_id"]: st for st in db.staff.find()}
    dept_map = {d["_id"]: d.get("name") for d in db.departments.find()}

    for m in members_list:
        uid = m["_id"]
        cat = m.get("member_category")
        m["department_name"] = dept_map.get(m.get("department_id"), "N/A")
        if cat == "Student" or m.get("role") == "student":
            stu = student_map.get(uid)
            m["identifier_code"] = stu.get("registration_number") if stu else "N/A"
            m["batch"] = stu.get("academic_semester", "") if stu else ""
        elif cat == "Academic Staff" or m.get("role") in ["faculty", "hod"]:
            fac = faculty_map.get(uid)
            m["identifier_code"] = fac.get("faculty_id") if fac else "N/A"
            m["batch"] = ""
        else:
            stf = staff_map.get(uid)
            m["identifier_code"] = stf.get("employee_id") if stf else "N/A"
            m["batch"] = ""

    if sort_by == "name_asc":
        members_list.sort(key=lambda x: (x.get("full_name", "").lower(), str(x.get("identifier_code", "")).lower()))
    elif sort_by == "newest":
        members_list.sort(key=lambda x: x.get("created_at") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    else:
        # Sort line-wise by Roll Number / Identifier Code ascending (04072213001 first)
        members_list.sort(key=lambda x: (
            0 if x.get("identifier_code") and x.get("identifier_code") != "N/A" else 1,
            str(x.get("identifier_code", "")).lower(),
            x.get("full_name", "").lower()
        ))

    paged_members, pagination_meta = paginate_sequence(members_list, page=page, page_size=page_size)
    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    return render_template(
        "super_admin/members.html",
        members=paged_members,
        pagination=pagination_meta,
        departments=departments,
        search=search,
        dept_filter=dept_filter,
        category_filter=category_filter,
        role_filter=role_filter,
        status_filter=status_filter,
        sort_by=sort_by
    )

# ==============================================================================
# READ-ONLY APPLICATION MONITORING (SUPER ADMIN)
# ==============================================================================
@super_admin_bp.route("/applications")
@super_admin_required
def applications():
    """
    University-wide paginated read-only application monitoring for Super Admin.
    Lists applications across all departments with search, department, status, and date filters.
    """
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    search = request.args.get("search", "").strip()
    dept_filter = request.args.get("department", "").strip()
    status_filter = request.args.get("status", "").strip()
    date_filter = request.args.get("date", "").strip()
    sort_by = request.args.get("sort", "newest").strip()

    and_conditions = []

    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            and_conditions.append({
                "$or": [
                    {"application_id": regex},
                    {"subject": regex},
                    {"sender_name": regex},
                    {"sender_identifier": regex},
                    {"current_assigned_to_name": regex},
                    {"remarks": regex}
                ]
            })

    if dept_filter:
        doid = to_object_id(dept_filter)
        if doid:
            and_conditions.append({
                "$or": [
                    {"origin_department_id": doid},
                    {"destination_department_id": doid},
                    {"current_department_id": doid}
                ]
            })

    if status_filter:
        and_conditions.append({"status": status_filter})

    if date_filter:
        try:
            target_date = datetime.strptime(date_filter, "%Y-%m-%d").date()
            start_dt = datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0, tzinfo=timezone.utc)
            end_dt = datetime(target_date.year, target_date.month, target_date.day, 23, 59, 59, tzinfo=timezone.utc)
            and_conditions.append({"created_at": {"$gte": start_dt, "$lte": end_dt}})
        except ValueError:
            pass

    query = {"$and": and_conditions} if and_conditions else {}
    sort_spec = [("created_at", ASCENDING)] if sort_by == "oldest" else [("created_at", DESCENDING)]
    app_list, pagination_meta = paginate_cursor(
        db.applications, query, sort_spec=sort_spec, page=page, page_size=page_size
    )

    departments = list(db.departments.find({"is_active": True}).sort("name", 1))

    total_count = db.applications.count_documents({})
    pending_count = db.applications.count_documents({"status": "pending_hod_approval"})
    processing_count = db.applications.count_documents({"status": "under_processing"})
    completed_count = db.applications.count_documents({"status": {"$in": ["completed", "closed"]}})

    return render_template(
        "super_admin/applications.html",
        applications=app_list,
        pagination=pagination_meta,
        departments=departments,
        search=search,
        dept_filter=dept_filter,
        status_filter=status_filter,
        date_filter=date_filter,
        sort_by=sort_by,
        total_count=total_count,
        pending_count=pending_count,
        processing_count=processing_count,
        completed_count=completed_count
    )

# ==============================================================================
# IMMUTABLE AUDIT LOGS VIEWER (SUPER ADMIN)
# ==============================================================================
@super_admin_bp.route("/audit-logs")
@super_admin_required
def audit_logs():
    """Read-only, paginated audit trail across authentication, users, applications, news, and security events."""
    db = get_db()
    page, page_size = parse_pagination_params(request.args, default_page_size=20)
    search = request.args.get("search", "").strip()
    action_filter = request.args.get("action", "").strip()
    resource_filter = request.args.get("resource_type", "").strip()
    role_filter = request.args.get("role", "").strip()

    and_conditions = []
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            and_conditions.append({
                "$or": [
                    {"user_name": regex},
                    {"action": regex},
                    {"resource_id": regex},
                    {"remarks": regex},
                    {"department_name": regex}
                ]
            })
    if action_filter:
        and_conditions.append({"action": action_filter})
    if resource_filter:
        and_conditions.append({"resource_type": resource_filter})
    if role_filter:
        and_conditions.append({"system_role": role_filter})

    query = {"$and": and_conditions} if and_conditions else {}
    logs, pagination_meta = paginate_cursor(
        db.audit_logs, query, sort_spec=[("timestamp", DESCENDING)], page=page, page_size=page_size
    )

    distinct_actions = sorted([a for a in db.audit_logs.distinct("action") if a])
    distinct_resources = sorted([r for r in db.audit_logs.distinct("resource_type") if r])

    return render_template(
        "super_admin/audit_logs.html",
        logs=logs,
        pagination=pagination_meta,
        search=search,
        action_filter=action_filter,
        resource_filter=resource_filter,
        role_filter=role_filter,
        actions=distinct_actions,
        resources=distinct_resources
    )
