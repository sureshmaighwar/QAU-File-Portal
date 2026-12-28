import io
import csv
from datetime import datetime, timezone
from flask import (
    Blueprint, render_template, request, redirect, 
    url_for, flash, session, Response, abort, jsonify
)
from flask_login import current_user
from pymongo import ASCENDING, DESCENDING
from database import get_db, to_object_id, get_academic_sessions
from auth import department_admin_required, department_admin_or_hod_required, hod_required
from services.pagination_service import parse_pagination_params, paginate_cursor, paginate_sequence
from services.security_utils import escape_regex
from services.validation import (
    validate_name, validate_email, validate_phone,
    validate_username, validate_code, validate_password,
    validate_academic_session
)
from services.designation_service import (
    MEMBER_CATEGORIES, SYSTEM_ROLES, DEFAULT_DESIGNATIONS,
    get_all_designations_map, get_designations_for_category,
    is_valid_designation_for_category, add_custom_designation,
    delete_custom_designation, get_department_custom_designations,
    get_default_system_role_for_category, get_allowed_system_roles_for_category
)
from services.account_service import (
    create_department_member, update_department_member,
    update_student_semester_only, toggle_user_active_status,
    reset_user_password, utc_now
)
from services.audit_service import log_audit_event
from services.student_import import (
    generate_sample_csv, process_student_csv
)

department_admin_bp = Blueprint("department_admin", __name__, url_prefix="/department-admin")

def get_department_context():
    """
    Retrieves and validates the department belonging to the logged-in Department Admin or HOD.
    Never relies on client-submitted department identifiers.
    """
    if not current_user.department_id:
        abort(403, description="No department is assigned to your account.")
    dept_oid = to_object_id(current_user.department_id)
    db = get_db()
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        abort(403, description="Assigned department was not found.")
    return dept

get_hod_department = get_department_context

# ==============================================================================
# DEPARTMENT ADMIN DASHBOARD
# ==============================================================================
@department_admin_bp.route("/dashboard")
@department_admin_or_hod_required
def dashboard():
    """Department dashboard with statistics strictly scoped to the user's department."""
    dept = get_department_context()
    dept_id = dept["_id"]
    db = get_db()

    total_academic = db.users.count_documents({"department_id": dept_id, "member_category": "Academic Staff"})
    total_admin_staff = db.users.count_documents({"department_id": dept_id, "member_category": "Administrative Staff"})
    total_students = db.users.count_documents({"department_id": dept_id, "member_category": "Student"})
    
    total_members = total_academic + total_admin_staff + total_students
    active_members = db.users.count_documents({"department_id": dept_id, "is_active": True, "role": {"$ne": "super_admin"}})
    total_custom_desigs = db.custom_designations.count_documents({"department_id": dept_id})

    # Application Statistics
    total_apps = db.applications.count_documents({"current_department_id": dept_id})
    pending_processing = db.applications.count_documents({
        "current_department_id": dept_id,
        "status": {"$in": ["submitted", "under_processing"]}
    })
    pending_hod = db.applications.count_documents({
        "current_department_id": dept_id,
        "status": "pending_hod_approval"
    })
    approved_apps = db.applications.count_documents({
        "current_department_id": dept_id,
        "status": "approved"
    })
    completed_apps = db.applications.count_documents({
        "current_department_id": dept_id,
        "$or": [
            {"status": "completed"},
            {"status": "closed", "final_decision": "approved"}
        ]
    })

    from services.official_notification_service import get_dashboard_official_comms
    comms = get_dashboard_official_comms(current_user, db=db)

    # Recent applications
    recent_apps = list(db.applications.find({
        "current_department_id": dept_id
    }).sort("updated_at", -1).limit(5))

    # Recent additions within this department
    recent_members = list(db.users.find({
        "department_id": dept_id,
        "role": {"$ne": "super_admin"}
    }).sort("created_at", -1).limit(6))

    stats = {
        "total_members": total_members,
        "active_members": active_members,
        "academic_staff": total_academic,
        "admin_staff": total_admin_staff,
        "students": total_students,
        "custom_designations": total_custom_desigs,
        "total_apps": total_apps,
        "pending_processing": pending_processing,
        "pending_hod": pending_hod,
        "approved_apps": approved_apps,
        "completed_apps": completed_apps,
        "official_notif_count": comms["official_notif_count"],
        "official_news_count": comms["official_news_count"]
    }

    return render_template(
        "department_admin/dashboard.html",
        department=dept,
        stats=stats,
        recent_members=recent_members,
        recent_apps=recent_apps,
        recent_official_notifs=comms["recent_official_notifs"]
    )

# ==============================================================================
# DEPARTMENT PROFILE
# ==============================================================================
@department_admin_bp.route("/department-profile")
@department_admin_or_hod_required
def department_profile():
    """Views the profile and member overview of the department."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()

    hod_user = db.users.find_one({"_id": dept.get("hod_user_id")}) if dept.get("hod_user_id") else None
    admin_user = db.users.find_one({"_id": dept.get("admin_user_id")}) if dept.get("admin_user_id") else None

    total_academic = db.users.count_documents({"department_id": dept_id, "member_category": "Academic Staff"})
    total_admin_staff = db.users.count_documents({"department_id": dept_id, "member_category": "Administrative Staff"})
    total_students = db.users.count_documents({"department_id": dept_id, "member_category": "Student"})
    total_members = total_academic + total_admin_staff + total_students

    return render_template(
        "department_admin/department_profile.html",
        department=dept,
        hod_user=hod_user,
        admin_user=admin_user,
        total_academic=total_academic,
        total_admin_staff=total_admin_staff,
        total_students=total_students,
        total_members=total_members
    )

# ==============================================================================
# DEPARTMENT MEMBERS HUB (ALL 4 CATEGORIES)
# ==============================================================================
@department_admin_bp.route("/members")
@department_admin_or_hod_required
def members():
    """
    Unified department member management hub.
    Allows filtering by Member Category (Academic, Technical, Office, Student) and Status.
    """
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()

    search = request.args.get("search", "").strip()
    category_filter = request.args.get("category", "").strip()
    status_filter = request.args.get("status", "").strip()
    batch_filter = request.args.get("batch", "").strip() or request.args.get("academic_semester", "").strip()
    sort_by = request.args.get("sort", "code_asc").strip()
    page, page_size = parse_pagination_params(request.args, default_page_size=10)

    query = {
        "department_id": dept_id,
        "role": {"$ne": "super_admin"}
    }

    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            # Also match student registration numbers in db.students cleanly
            stu_hits = [
                s["user_id"] for s in db.students.find(
                    {"department_id": dept_id, "registration_number": regex},
                    {"user_id": 1}
                ) if s.get("user_id")
            ]
            or_clauses = [
                {"full_name": regex},
                {"username": regex},
                {"email": regex},
                {"phone": regex},
                {"designation": regex}
            ]
            if stu_hits:
                or_clauses.append({"_id": {"$in": stu_hits}})
            query["$or"] = or_clauses

    if category_filter and category_filter in MEMBER_CATEGORIES:
        query["member_category"] = category_filter

    if status_filter == "active":
        query["is_active"] = True
    elif status_filter == "inactive":
        query["is_active"] = False

    member_list = list(db.users.find(query))

    # Enrich each member with linked record details
    student_map = {s["user_id"]: s for s in db.students.find({"department_id": dept_id})}
    faculty_map = {f["user_id"]: f for f in db.faculty.find({"department_id": dept_id})}
    staff_map = {st["user_id"]: st for st in db.staff.find({"department_id": dept_id})}

    filtered_members = []
    for m in member_list:
        uid = m["_id"]
        cat = m.get("member_category")
        if cat == "Student" or m.get("role") == "student":
            stu = student_map.get(uid)
            m["identifier_code"] = stu.get("registration_number") if stu else "N/A"
            m["batch"] = stu.get("academic_semester", "") if stu else ""
            m["extra_info"] = f"{stu.get('program', '')} • {stu.get('academic_semester', '')}" if stu else ""
            if batch_filter and m.get("batch") != batch_filter:
                continue
        elif cat == "Academic Staff" or m.get("role") in ["faculty", "hod"]:
            if batch_filter:
                continue
            fac = faculty_map.get(uid)
            m["identifier_code"] = fac.get("faculty_id") if fac else "N/A"
            m["batch"] = ""
            m["extra_info"] = fac.get("qualification", "") if fac else ""
        else:
            if batch_filter:
                continue
            stf = staff_map.get(uid)
            m["identifier_code"] = stf.get("employee_id") if stf else "N/A"
            m["batch"] = ""
            m["extra_info"] = stf.get("qualification", "") if stf else ""
        filtered_members.append(m)

    if sort_by == "name_asc":
        filtered_members.sort(key=lambda x: (x.get("full_name", "").lower(), str(x.get("identifier_code", "")).lower()))
    elif sort_by == "newest":
        filtered_members.sort(key=lambda x: x.get("created_at") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    else:
        # Sort line-wise by Roll Number / ID ascending (e.g. 04072213001 first)
        filtered_members.sort(key=lambda x: (
            0 if x.get("identifier_code") and x.get("identifier_code") != "N/A" else 1,
            str(x.get("identifier_code", "")).lower(),
            x.get("full_name", "").lower()
        ))

    paged_members, pagination_meta = paginate_sequence(filtered_members, page=page, page_size=page_size)

    dept_batches = [b for b in db.students.distinct("academic_semester", {"department_id": dept_id}) if b]
    default_sessions = get_academic_sessions()
    all_batches = list(dict.fromkeys(dept_batches + default_sessions))

    return render_template(
        "department_admin/members.html",
        department=dept,
        members=paged_members,
        pagination=pagination_meta,
        search=search,
        category_filter=category_filter,
        status_filter=status_filter,
        batch_filter=batch_filter,
        sort_by=sort_by,
        batches=all_batches,
        categories=MEMBER_CATEGORIES
    )

# ==============================================================================
# ADD DEPARTMENT MEMBER (DYNAMIC CATEGORY & DESIGNATION)
# ==============================================================================
@department_admin_bp.route("/members/add", methods=["GET", "POST"])
@department_admin_or_hod_required
def add_member():
    """
    Adds a department member belonging to one of the 3 categories:
    1. Academic Staff
    2. Administrative Staff
    3. Student
    Dynamically loads designations including custom ones.
    """
    dept = get_hod_department()
    dept_id = dept["_id"]

    designations_map = get_all_designations_map(dept_id)
    academic_sessions = get_academic_sessions()

    if request.method == "POST":
        # Strict backend permission enforcement: only HOD or Department Admin of their own dept
        if current_user.role not in ("hod", "department_admin"):
            abort(403, description="Only HOD or Department Admin can add department members.")

        # Reject forged cross-department requests
        submitted_dept_id = request.form.get("department_id", "").strip()
        if submitted_dept_id and submitted_dept_id != str(dept_id):
            log_audit_event(
                action="blocked_cross_department_member_creation",
                resource_type="user",
                resource_id=submitted_dept_id,
                user=current_user,
                department_id=dept_id,
                department_name=dept.get("name"),
                new_state="blocked",
                remarks=f"Blocked attempt to add member into department '{submitted_dept_id}'."
            )
            abort(403, description="Cross-department member creation is not permitted. Members belong strictly to your department.")

        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip().lower()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        member_category = request.form.get("member_category", "").strip()
        designation = request.form.get("designation", "").strip()
        system_role = request.form.get("system_role", "").strip().lower()
        identifier_values = [v.strip() for v in request.form.getlist("identifier_code") if v.strip()]
        raw_staff_code = identifier_values[0] if identifier_values else ""
        raw_student_reg = request.form.get("registration_number", "").strip() or raw_staff_code
        identifier_code = (raw_student_reg if member_category == "Student" else raw_staff_code).upper()
        program = request.form.get("program", "").strip().upper()
        academic_semester = request.form.get("academic_semester", "").strip()
        qualification = request.form.get("qualification", "").strip()
        is_active = request.form.get("is_active") == "on"

        form_data = {
            "full_name": full_name,
            "username": username,
            "email": email,
            "phone": phone,
            "member_category": member_category,
            "designation": designation,
            "system_role": system_role,
            "identifier_code": identifier_code,
            "registration_number": raw_student_reg.upper(),
            "program": program,
            "academic_semester": academic_semester,
            "qualification": qualification,
            "is_active": is_active
        }

        # 1. Validate Category
        if member_category not in MEMBER_CATEGORIES:
            flash(f"Invalid Member Category. Must be one of: {', '.join(MEMBER_CATEGORIES)}.", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        # 2. Validate System Access Role strictly (never allow HOD, Super Admin, or Dept Admin via member creation)
        allowed_roles = get_allowed_system_roles_for_category(member_category)
        if system_role and system_role not in allowed_roles:
            log_audit_event(
                action="blocked_unauthorized_role_assignment",
                resource_type="user",
                resource_id=username or email,
                user=current_user,
                department_id=dept_id,
                department_name=dept.get("name"),
                new_state="blocked",
                remarks=f"Blocked attempt to assign unauthorized role '{system_role}' during member creation."
            )
            abort(403, description=f"Unauthorized system role '{system_role}'. You cannot assign privileged roles during member creation.")
        if not system_role:
            system_role = get_default_system_role_for_category(member_category)

        # 3. Validate Designation for this category and department
        if not is_valid_designation_for_category(member_category, designation, dept_id):
            flash(f"Invalid designation '{designation}' for category '{member_category}'.", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        # 4. Validate Basic Fields
        v_name_ok, clean_name, name_err = validate_name(full_name)
        if not v_name_ok:
            flash(f"Name Error: {name_err}", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        v_user_ok, clean_user, user_err = validate_username(username)
        if not v_user_ok:
            flash(f"Username Error: {user_err}", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        v_email_ok, clean_email, email_err = validate_email(email)
        if not v_email_ok:
            flash(f"Email Error: {email_err}", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        v_phone_ok, clean_phone, phone_err = validate_phone(phone)
        if not v_phone_ok:
            flash(f"Phone Error: {phone_err}", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        # 5. Validate Password
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        v_pwd_ok, pwd_err = validate_password(password)
        if not v_pwd_ok:
            flash(f"Password Error: {pwd_err}", "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        # 6. Validate Category-Specific Fields
        if member_category == "Student":
            v_code_ok, clean_code, code_err = validate_code(identifier_code, "Registration Number")
            if not v_code_ok:
                flash(f"Registration Number Error: {code_err}", "danger")
                return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

            if not program or len(program) < 2 or len(program) > 30:
                flash("Degree program is required (e.g., BSCS, BSIT, BS English).", "danger")
                return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

            v_sem_ok, clean_sem, sem_err = validate_academic_session(academic_semester)
            if not v_sem_ok:
                flash(f"Academic Session Error: {sem_err}", "danger")
                return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)
        else:
            v_code_ok, clean_code, code_err = validate_code(identifier_code, "Employee/Faculty ID")
            if not v_code_ok:
                flash(f"Employee ID Error: {code_err}", "danger")
                return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)
            clean_sem = None

        # 7. Create Member Account
        ok, member_id, err_msg = create_department_member(
            full_name=clean_name,
            identifier_code=clean_code,
            email=clean_email,
            phone=clean_phone,
            member_category=member_category,
            designation=designation,
            system_role=system_role,
            department_id=dept_id,
            username=clean_user,
            password=password,
            program=program if member_category == "Student" else None,
            academic_semester=clean_sem if member_category == "Student" else None,
            qualification=qualification,
            is_active=is_active
        )

        if not ok:
            flash(err_msg, "danger")
            return render_template("department_admin/member_form.html", department=dept, designations_map=designations_map, academic_sessions=academic_sessions, form_data=form_data, is_edit=False)

        flash(f"Department member '{clean_name}' ({designation}) added successfully!", "success")
        return redirect(url_for("department_admin.members"))

    # Initial GET form data
    preset_category = request.args.get("category", "Academic Staff")
    if preset_category not in MEMBER_CATEGORIES:
        preset_category = "Academic Staff"

    initial_form_data = {
        "member_category": preset_category,
        "system_role": get_default_system_role_for_category(preset_category),
        "is_active": True
    }

    return render_template(
        "department_admin/member_form.html",
        department=dept,
        designations_map=designations_map,
        academic_sessions=academic_sessions,
        form_data=initial_form_data,
        is_edit=False
    )

# ==============================================================================
# EDIT DEPARTMENT MEMBER
# ==============================================================================
@department_admin_bp.route("/members/edit/<enc_user:user_id>", methods=["GET", "POST"])
@department_admin_or_hod_required
def edit_member(user_id):
    """Edits an existing department member's profile and credentials."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()
    uid = to_object_id(user_id)

    user_doc = db.users.find_one({"_id": uid, "department_id": dept_id})
    if not user_doc:
        flash("Member account not found in your department.", "danger")
        return redirect(url_for("department_admin.members"))

    if user_doc.get("role") == "super_admin":
        abort(403, description="Super Admin accounts cannot be modified here.")
    if current_user.role == "department_admin" and user_doc.get("role") == "hod":
        abort(403, description="Department Admin cannot modify the Head of Department account.")

    # Fetch linked record
    cat = user_doc.get("member_category")
    role = user_doc.get("role")
    linked_rec = None
    if cat == "Student" or role == "student":
        linked_rec = db.students.find_one({"user_id": uid})
    elif cat == "Academic Staff" or role in ["faculty", "hod"]:
        linked_rec = db.faculty.find_one({"user_id": uid})
    else:
        linked_rec = db.staff.find_one({"user_id": uid})

    designations_map = get_all_designations_map(dept_id)
    academic_sessions = get_academic_sessions()

    if request.method == "POST":
        # Reject forged departmentId or system role tampering
        submitted_dept = request.form.get("department_id", "").strip()
        if submitted_dept and submitted_dept != str(dept_id):
            abort(403, description="Cross-department member modification is prohibited.")
        submitted_role = request.form.get("system_role", "").strip().lower()
        if submitted_role and submitted_role != (user_doc.get("role") or "").lower():
            abort(403, description="System access roles cannot be changed through member editing.")
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        designation = request.form.get("designation", "").strip()
        program = request.form.get("program", "").strip().upper()
        academic_semester = request.form.get("academic_semester", "").strip()
        qualification = request.form.get("qualification", "").strip()
        is_active = request.form.get("is_active") == "on"

        v_name_ok, clean_name, name_err = validate_name(full_name)
        if not v_name_ok:
            flash(f"Name Error: {name_err}", "danger")
            return redirect(url_for("department_admin.edit_member", user_id=user_id))

        v_email_ok, clean_email, email_err = validate_email(email)
        if not v_email_ok:
            flash(f"Email Error: {email_err}", "danger")
            return redirect(url_for("department_admin.edit_member", user_id=user_id))

        v_phone_ok, clean_phone, phone_err = validate_phone(phone)
        if not v_phone_ok:
            flash(f"Phone Error: {phone_err}", "danger")
            return redirect(url_for("department_admin.edit_member", user_id=user_id))

        # Validate designation
        if designation and not is_valid_designation_for_category(cat, designation, dept_id):
            flash(f"Invalid designation '{designation}' for category '{cat}'.", "danger")
            return redirect(url_for("department_admin.edit_member", user_id=user_id))

        ok, err_msg = update_department_member(
            user_id=uid,
            full_name=clean_name,
            email=clean_email,
            phone=clean_phone,
            designation=designation or user_doc.get("designation"),
            member_category=cat,
            program=program if cat == "Student" else None,
            academic_semester=academic_semester if cat == "Student" else None,
            qualification=qualification,
            is_active=is_active
        )

        if not ok:
            flash(err_msg, "danger")
            return redirect(url_for("department_admin.edit_member", user_id=user_id))

        flash(f"Member '{clean_name}' information has been updated successfully.", "success")
        return redirect(url_for("department_admin.members"))

    form_data = {
        "full_name": user_doc.get("full_name"),
        "username": user_doc.get("username"),
        "email": user_doc.get("email"),
        "phone": user_doc.get("phone"),
        "member_category": cat or "Academic Staff",
        "designation": user_doc.get("designation"),
        "system_role": user_doc.get("role"),
        "identifier_code": linked_rec.get("registration_number") if (linked_rec and cat == "Student") else (linked_rec.get("faculty_id") or linked_rec.get("employee_id") if linked_rec else "N/A"),
        "program": linked_rec.get("program") if linked_rec else "",
        "academic_semester": linked_rec.get("academic_semester") if linked_rec else "",
        "qualification": linked_rec.get("qualification") if linked_rec else "",
        "is_active": user_doc.get("is_active", True)
    }

    return render_template(
        "department_admin/member_form.html",
        department=dept,
        designations_map=designations_map,
        academic_sessions=academic_sessions,
        form_data=form_data,
        is_edit=True,
        user_id=user_id
    )

# ==============================================================================
# TOGGLE MEMBER ACTIVE STATUS
# ==============================================================================
@department_admin_bp.route("/members/toggle/<enc_user:user_id>", methods=["POST"])
@department_admin_or_hod_required
def toggle_member(user_id):
    """Activates or deactivates a member strictly within the HOD's department."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()
    uid = to_object_id(user_id)

    user_doc = db.users.find_one({"_id": uid, "department_id": dept_id})
    if not user_doc:
        flash("Member account not found in your department.", "danger")
        return redirect(url_for("department_admin.members"))

    if user_doc.get("role") == "super_admin":
        abort(403, description="Super Admin accounts cannot be modified here.")
    if current_user.role == "department_admin" and user_doc.get("role") == "hod":
        abort(403, description="Department Admin cannot toggle the Head of Department account.")

    # Security: User cannot toggle their own active status
    if uid == to_object_id(current_user.id):
        flash("You cannot deactivate your own account.", "warning")
        return redirect(url_for("department_admin.members"))

    ok, msg = toggle_user_active_status(uid)
    category = "success" if ok else "danger"
    flash(msg, category)
    return redirect(url_for("department_admin.members"))

# ==============================================================================
# RESET MEMBER PASSWORD
# ==============================================================================
@department_admin_bp.route("/members/reset-password/<enc_user:user_id>", methods=["POST"])
@department_admin_or_hod_required
def reset_member_password(user_id):
    """Resets the password of a department member."""
    dept = get_hod_department()
    dept_id = dept["_id"]
    db = get_db()
    uid = to_object_id(user_id)

    user_doc = db.users.find_one({"_id": uid, "department_id": dept_id})
    if not user_doc:
        flash("Member account not found in your department.", "danger")
        return redirect(url_for("department_admin.members"))

    if user_doc.get("role") == "super_admin":
        abort(403, description="Super Admin accounts cannot be modified here.")
    if current_user.role == "department_admin" and user_doc.get("role") == "hod":
        abort(403, description="Department Admin cannot reset the Head of Department password.")

    new_password = request.form.get("new_password", "").strip()
    v_pwd_ok, pwd_err = validate_password(new_password)
    if not v_pwd_ok:
        flash(f"Password Error: {pwd_err}", "danger")
        return redirect(url_for("department_admin.members"))

    ok, msg = reset_user_password(uid, new_password, must_change=True)
    flash(f"Password for @{user_doc.get('username')} reset successfully. The user must change password upon next login.", "success")
    return redirect(url_for("department_admin.members"))

# ==============================================================================
# CUSTOM DESIGNATIONS MANAGEMENT
# ==============================================================================
@department_admin_bp.route("/custom-designations", methods=["GET", "POST"])
@department_admin_or_hod_required
def custom_designations():
    """
    Allows HOD to view and add custom designations for their own department.
    Custom designations are stored in MongoDB linked to department_id.
    """
    dept = get_hod_department()
    dept_id = dept["_id"]

    if request.method == "POST":
        category = request.form.get("category", "").strip()
        designation_name = request.form.get("designation_name", "").strip()

        ok, custom_id, err = add_custom_designation(
            department_id=dept_id,
            category=category,
            designation_name=designation_name,
            created_by_user_id=current_user.id
        )

        if not ok:
            flash(err, "danger")
        else:
            flash(f"Custom designation '{designation_name}' added successfully under {category}!", "success")
        return redirect(url_for("department_admin.custom_designations"))

    custom_list = get_department_custom_designations(dept_id)
    return render_template(
        "department_admin/custom_designations.html",
        department=dept,
        custom_designations=custom_list,
        categories=MEMBER_CATEGORIES
    )

@department_admin_bp.route("/custom-designations/delete/<enc_desig:custom_id>", methods=["POST"])
@department_admin_or_hod_required
def delete_designation(custom_id):
    """Deletes a custom designation from the HOD's department."""
    dept = get_hod_department()
    dept_id = dept["_id"]

    ok, err = delete_custom_designation(custom_id, dept_id)
    if not ok:
        flash(err, "danger")
    else:
        flash("Custom designation removed successfully.", "success")
    return redirect(url_for("department_admin.custom_designations"))

@department_admin_bp.route("/api/designations")
@department_admin_or_hod_required
def api_designations():
    """Returns JSON map of categories to available designations for dynamic frontend dropdowns."""
    dept = get_hod_department()
    dept_id = dept["_id"] if dept else None
    category = request.args.get("category")
    if category:
        desigs = get_designations_for_category(category, dept_id)
        return jsonify({"success": True, "category": category, "designations": desigs})
    return jsonify({"success": True, "designations_map": get_all_designations_map(dept_id)})

# ==============================================================================
# BACKWARDS-COMPATIBLE CONVENIENCE ROUTES
# ==============================================================================
@department_admin_bp.route("/faculty")
@department_admin_or_hod_required
def faculty():
    return redirect(url_for("department_admin.members", category="Academic Staff"))

@department_admin_bp.route("/students")
@department_admin_or_hod_required
def students():
    return redirect(url_for("department_admin.members", category="Student"))

@department_admin_bp.route("/students/add", methods=["GET", "POST"])
@department_admin_or_hod_required
def add_student():
    return redirect(url_for("department_admin.add_member", category="Student"))

@department_admin_bp.route("/students/advance-semester/<enc_stu:stu_id>", methods=["GET", "POST"])
@department_admin_or_hod_required
def advance_student_semester(stu_id):
    """Advances a student's semester in place."""
    dept = get_hod_department()
    db = get_db()
    soid = to_object_id(stu_id)
    stu = db.students.find_one({"_id": soid, "department_id": dept["_id"]})
    if not stu:
        flash("Student record not found in your department.", "danger")
        return redirect(url_for("department_admin.members", category="Student"))

    academic_sessions = get_academic_sessions()

    if request.method == "POST":
        new_sem = request.form.get("academic_semester", "").strip()
        v_ok, clean_sem, err = validate_academic_session(new_sem)
        if not v_ok:
            flash(err, "danger")
            return render_template("department_admin/advance_semester.html", department=dept, student=stu, academic_sessions=academic_sessions)

        ok, msg = update_student_semester_only(soid, clean_sem)
        flash(msg, "success" if ok else "danger")
        return redirect(url_for("department_admin.members", category="Student"))

    return render_template("department_admin/advance_semester.html", department=dept, student=stu, academic_sessions=academic_sessions)

# ==============================================================================
# BULK STUDENT CSV IMPORT
# ==============================================================================
@department_admin_bp.route("/students/import-csv", methods=["GET", "POST"])
@department_admin_or_hod_required
def import_students_csv():
    """Bulk imports students via CSV for this HOD's department."""
    dept = get_hod_department()
    dept_id = dept["_id"]

    if request.method == "POST":
        if "csv_file" not in request.files:
            flash("No file was uploaded.", "danger")
            return redirect(url_for("department_admin.import_students_csv"))

        file = request.files["csv_file"]
        if file.filename == "":
            flash("Please select a CSV file to upload.", "warning")
            return redirect(url_for("department_admin.import_students_csv"))

        if not file.filename.lower().endswith(".csv"):
            flash("Invalid file format. Please upload a valid .csv file.", "danger")
            return redirect(url_for("department_admin.import_students_csv"))

        try:
            content = file.stream.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                file.stream.seek(0)
                content = file.stream.read().decode("latin-1")
            except Exception as e:
                flash(f"Could not read CSV file: {str(e)}", "danger")
                return redirect(url_for("department_admin.import_students_csv"))

        report = process_student_csv(content, dept_id)
        if not report.get("success"):
            flash(report.get("error_message", "Failed to process CSV file."), "danger")
            return redirect(url_for("department_admin.import_students_csv"))

        session["import_report"] = {
            "total_rows": report["total_rows"],
            "imported_count": report["imported_count"],
            "failed_count": report["failed_count"],
            "duplicate_count": report["duplicate_count"],
            "invalid_count": report["invalid_count"],
            "failed_rows": report["failed_rows"]
        }
        session["import_credentials"] = report["credentials"]

        if report["imported_count"] > 0:
            flash(f"Successfully imported {report['imported_count']} student(s) into {dept.get('name')}!", "success")
        if report["failed_count"] > 0:
            flash(f"{report['failed_count']} row(s) could not be imported due to validation or duplicate issues.", "warning")

        return render_template(
            "department_admin/import_students.html",
            department=dept,
            report=report,
            credentials=report["credentials"]
        )

    last_report = session.pop("import_report", None)
    last_creds = session.pop("import_credentials", None)
    return render_template(
        "department_admin/import_students.html",
        department=dept,
        report=last_report,
        credentials=last_creds
    )

@department_admin_bp.route("/students/sample-csv")
@department_admin_or_hod_required
def download_sample_csv():
    """Generates and serves a downloadable sample CSV template."""
    sample_content = generate_sample_csv()
    return Response(
        sample_content,
        mimetype="text/csv",
        headers={"Content-disposition": "attachment; filename=sample_students.csv"}
    )

# ==============================================================================
# DEPARTMENT APPLICATION MANAGEMENT (FILE TRACKING)
# ==============================================================================
@department_admin_bp.route("/applications")
@department_admin_or_hod_required
def applications():
    """All paginated applications currently residing in this department."""
    dept = get_department_context()
    dept_id = dept["_id"]
    db = get_db()

    page, page_size = parse_pagination_params(request.args, default_page_size=10)
    status_filter = request.args.get("status", "").strip().lower()
    search = request.args.get("search", "").strip()
    sort_by = request.args.get("sort", "newest").strip().lower()

    query = {"current_department_id": dept_id}
    if status_filter and status_filter != "all":
        query["status"] = status_filter
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            query["$or"] = [
                {"application_id": regex},
                {"subject": regex},
                {"sender_name": regex},
                {"sender_identifier": regex}
            ]

    sort_spec = [("created_at", ASCENDING)] if sort_by == "oldest" else [("updated_at", DESCENDING)]
    apps, pagination_meta = paginate_cursor(
        db.applications, query, sort_spec=sort_spec, page=page, page_size=page_size
    )
    return render_template(
        "department_admin/applications.html",
        department=dept,
        applications=apps,
        pagination=pagination_meta,
        status_filter=status_filter,
        search=search,
        sort_by=sort_by
    )

@department_admin_bp.route("/assign/<enc_app:app_id>", methods=["POST"])
@department_admin_or_hod_required
def assign_app(app_id):
    """Department Admin assigns application to a faculty or staff member for processing."""
    assigned_to_user_id = request.form.get("assigned_to_user_id")
    remarks = request.form.get("remarks", "").strip()
    if not assigned_to_user_id:
        flash("Please select a faculty or staff member to assign.", "warning")
        return redirect(url_for("applications.view", app_id=app_id))
    
    from services.application_service import assign_application
    success, msg = assign_application(app_id.strip().upper(), assigned_to_user_id, current_user, remarks)
    if success:
        flash(msg, "success")
    else:
        flash(msg, "danger")
    return redirect(url_for("applications.view", app_id=app_id))

@department_admin_bp.route("/submit-to-hod/<enc_app:app_id>", methods=["POST"])
@department_admin_or_hod_required
def submit_to_hod(app_id):
    """Department Admin submits processed application to HOD for formal approval."""
    remarks = request.form.get("remarks", "").strip()
    from services.application_service import submit_to_hod_for_approval
    success, msg = submit_to_hod_for_approval(app_id.strip().upper(), current_user, remarks)
    if success:
        flash(msg, "success")
    else:
        flash(msg, "danger")
    return redirect(url_for("applications.view", app_id=app_id))

@department_admin_bp.route("/forward/<enc_app:app_id>", methods=["POST"])
@department_admin_or_hod_required
def forward_app(app_id):
    """
    Department Admin is NOT authorized to directly forward applications across departments.
    Cross-department forwarding is authorized exclusively by Head of Department (HOD).
    """
    flash("Cross-department forwarding is authorized exclusively by the Head of Department (HOD).", "warning")
    return redirect(url_for("applications.view", app_id=app_id))

@department_admin_bp.route("/complete/<enc_app:app_id>", methods=["POST"])
@department_admin_or_hod_required
def complete_app(app_id):
    """
    Department Admin cannot manually complete or close applications.
    Applications are automatically finalized and closed exclusively upon final HOD decision.
    """
    flash("Applications are automatically finalized and closed upon HOD approval or rejection.", "warning")
    return redirect(url_for("applications.view", app_id=app_id))


