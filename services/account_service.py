from datetime import datetime, timezone
from bson.objectid import ObjectId
from database import get_db, to_object_id
from auth import hash_password
from services.audit_service import log_audit_event
from services.session_service import revoke_user_sessions
from services.validation import (
    validate_name, validate_email, validate_phone, 
    validate_username, validate_code, validate_password,
    validate_designation, validate_hod_eligibility, validate_academic_session
)

def utc_now():
    """Returns current UTC datetime."""
    return datetime.now(timezone.utc)

def is_username_taken(username, exclude_user_id=None):
    """Checks if a username already exists in the users collection."""
    db = get_db()
    query = {"username": username.strip().lower()}
    if exclude_user_id:
        query["_id"] = {"$ne": to_object_id(exclude_user_id)}
    return db.users.find_one(query) is not None

def is_email_taken(email, exclude_user_id=None):
    """Checks if an email already exists in the users collection."""
    db = get_db()
    query = {"email": email.strip().lower()}
    if exclude_user_id:
        query["_id"] = {"$ne": to_object_id(exclude_user_id)}
    return db.users.find_one(query) is not None

def is_faculty_id_taken(faculty_id, exclude_id=None):
    """Checks if a faculty/employee ID already exists."""
    db = get_db()
    query = {"faculty_id": faculty_id.strip().upper()}
    if exclude_id:
        query["_id"] = {"$ne": to_object_id(exclude_id)}
    if db.faculty.find_one(query):
        return True
    # Also check staff to prevent ID collisions
    stf_query = {"employee_id": faculty_id.strip().upper()}
    if exclude_id:
        stf_query["_id"] = {"$ne": to_object_id(exclude_id)}
    return db.staff.find_one(stf_query) is not None

def is_staff_id_taken(employee_id, exclude_id=None):
    """Checks if an employee/staff ID already exists in staff or faculty."""
    db = get_db()
    clean_id = employee_id.strip().upper()
    query = {"employee_id": clean_id}
    if exclude_id:
        query["_id"] = {"$ne": to_object_id(exclude_id)}
    if db.staff.find_one(query):
        return True
    fac_query = {"faculty_id": clean_id}
    if exclude_id:
        fac_query["_id"] = {"$ne": to_object_id(exclude_id)}
    return db.faculty.find_one(fac_query) is not None

def is_registration_number_taken(reg_num, exclude_id=None):
    """Checks if a student registration number already exists."""
    db = get_db()
    query = {"registration_number": reg_num.strip().upper()}
    if exclude_id:
        query["_id"] = {"$ne": to_object_id(exclude_id)}
    return db.students.find_one(query) is not None

def count_active_super_admins():
    """Counts the number of active super admin accounts."""
    db = get_db()
    return db.users.count_documents({"role": "super_admin", "is_active": True})

def create_hod_account(full_name, username, email, phone, password, department_id, designation="Professor", qualification="", faculty_id=None, is_active=True, creator_user=None):
    """
    Creates an HOD account and assigns them to a department.
    Enforces university HOD eligibility rules:
    - Professor is preferred.
    - Associate Professor is eligible only if no Professor is available in that department.
    - Lecturer and Assistant Professor cannot be HOD.
    - HOD is also a faculty member: a linked faculty record is created with NO duplicate record.
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return False, None, "Invalid department ID."
    
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, None, "Department not found."

    # Validate HOD designation eligibility
    is_eligible, elig_err = validate_hod_eligibility(designation, dept_oid)
    if not is_eligible:
        return False, None, elig_err

    # Check if department already has an active HOD
    if is_active and dept.get("hod_user_id"):
        existing_hod = db.users.find_one({"_id": dept["hod_user_id"], "is_active": True})
        if existing_hod:
            return False, None, f"Department '{dept.get('name')}' already has an active HOD ({existing_hod.get('full_name')}). Replace or deactivate the existing HOD first."

    cleaned_username = username.strip().lower()
    cleaned_email = email.strip().lower()

    # Validate unique username and email
    if is_username_taken(cleaned_username):
        return False, None, f"Username '{cleaned_username}' is already taken."
    if is_email_taken(cleaned_email):
        return False, None, f"Email '{cleaned_email}' is already in use."

    # Generate or validate faculty_id
    if not faculty_id:
        dept_code = dept.get("code", "DEP")
        candidate_fac_id = f"{dept_code}-HOD-{cleaned_username.upper()[:6]}"
        counter = 1
        while is_faculty_id_taken(candidate_fac_id):
            candidate_fac_id = f"{dept_code}-HOD-{counter:02d}"
            counter += 1
        clean_fac_id = candidate_fac_id
    else:
        clean_fac_id = faculty_id.strip().upper()
        if is_faculty_id_taken(clean_fac_id):
            return False, None, f"Faculty ID '{clean_fac_id}' is already registered."

    now = utc_now()

    # 1. Create User Document
    user_doc = {
        "full_name": full_name,
        "username": cleaned_username,
        "email": cleaned_email,
        "password_hash": hash_password(password),
        "phone": phone,
        "role": "hod",
        "member_category": "Academic Staff",
        "designation": designation.strip().title(),
        "department_id": dept_oid,
        "linked_record_id": None,
        "is_active": bool(is_active),
        "must_change_password": False,
        "created_at": now,
        "updated_at": now
    }
    user_result = db.users.insert_one(user_doc)
    user_id = user_result.inserted_id

    # 2. Create Linked Faculty Document (HOD is a faculty member)
    fac_doc = {
        "user_id": user_id,
        "faculty_id": clean_fac_id,
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "member_category": "Academic Staff",
        "designation": designation.strip().title(),
        "qualification": qualification.strip() if qualification else "",
        "department_id": dept_oid,
        "is_active": bool(is_active),
        "joining_date": now,
        "created_at": now,
        "updated_at": now
    }
    fac_res = db.faculty.insert_one(fac_doc)
    fac_id = fac_res.inserted_id

    # 3. Link Faculty Document to User
    db.users.update_one({"_id": user_id}, {"$set": {"linked_record_id": fac_id}})

    # 4. Update department with hod_user_id
    if is_active:
        db.departments.update_one(
            {"_id": dept_oid},
            {"$set": {"hod_user_id": user_id, "updated_at": now}}
        )

    # 5. Record initial HOD History
    creator_id = to_object_id(getattr(creator_user, "id", None)) if creator_user else None
    creator_name = getattr(creator_user, "full_name", "Super Admin") if creator_user else "Super Admin"
    db.hod_history.insert_one({
        "department_id": dept_oid,
        "department_name": dept.get("name"),
        "previous_hod_user_id": None,
        "previous_hod_name": "None (Initial Appointment)",
        "new_hod_user_id": user_id,
        "new_hod_name": full_name,
        "appointment_date": now,
        "replacement_date": None,
        "changed_by_user_id": creator_id,
        "changed_by_name": creator_name,
        "notes": f"Initial HOD appointment of {full_name} ({designation}) for department {dept.get('name')}.",
        "created_at": now
    })

    log_audit_event(
        action="user_created",
        resource_type="user",
        resource_id=str(user_id),
        user=creator_user,
        department_id=dept_oid,
        department_name=dept.get("name"),
        new_state="hod",
        remarks=f"Created HOD account @{cleaned_username} ({designation})"
    )

    return True, str(user_id), None

def appoint_existing_faculty_as_hod(faculty_id, department_id, creator_user=None):
    """
    Appoints an existing faculty member in a department as HOD.
    Validates eligibility rules and records change in HOD history.
    """
    db = get_db()
    foid = to_object_id(faculty_id)
    dept_oid = to_object_id(department_id)
    
    fac = db.faculty.find_one({"_id": foid, "department_id": dept_oid})
    if not fac:
        return False, "Faculty member not found in this department."
    
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, "Department not found."

    # Check eligibility
    is_eligible, elig_err = validate_hod_eligibility(fac.get("designation"), dept_oid, exclude_faculty_id=foid)
    if not is_eligible:
        return False, elig_err

    user_id = fac.get("user_id")
    if not user_id:
        return False, "Linked user account for faculty member not found."

    now = utc_now()
    old_hod_user_id = dept.get("hod_user_id")
    old_hod_name = "None"
    
    # If there was an old HOD, demote old HOD to faculty
    if old_hod_user_id and old_hod_user_id != user_id:
        old_hod = db.users.find_one({"_id": old_hod_user_id})
        if old_hod:
            old_hod_name = old_hod.get("full_name", "Previous HOD")
            # Demote previous HOD to faculty, preserving their faculty profile
            db.users.update_one({"_id": old_hod_user_id}, {"$set": {"role": "faculty", "updated_at": now}})

    # Promote new HOD
    db.users.update_one({"_id": user_id}, {"$set": {"role": "hod", "department_id": dept_oid, "updated_at": now}})
    db.departments.update_one({"_id": dept_oid}, {"$set": {"hod_user_id": user_id, "updated_at": now}})

    # Record in HOD history
    creator_id = to_object_id(getattr(creator_user, "id", None)) if creator_user else None
    creator_name = getattr(creator_user, "full_name", "Super Admin") if creator_user else "Super Admin"
    db.hod_history.insert_one({
        "department_id": dept_oid,
        "department_name": dept.get("name"),
        "previous_hod_user_id": old_hod_user_id,
        "previous_hod_name": old_hod_name,
        "new_hod_user_id": user_id,
        "new_hod_name": fac.get("full_name"),
        "appointment_date": now,
        "replacement_date": now,
        "changed_by_user_id": creator_id,
        "changed_by_name": creator_name,
        "notes": f"Replaced HOD: {old_hod_name} replaced with {fac.get('full_name')} ({fac.get('designation')}).",
        "created_at": now
    })

    log_audit_event(
        action="role_changed",
        resource_type="user",
        resource_id=str(user_id),
        user=creator_user,
        department_id=dept_oid,
        department_name=dept.get("name"),
        previous_state=old_hod_name,
        new_state=f"hod ({fac.get('full_name')})",
        remarks=f"Appointed {fac.get('full_name')} as HOD for {dept.get('name')}"
    )

    return True, f"{fac.get('full_name')} has been successfully appointed as HOD for {dept.get('name')}."

def replace_department_hod(department_id, new_hod_user_id, creator_user=None):
    """
    Replaces the current HOD of a department with a new HOD.
    Preserves the previous HOD's faculty record and profile.
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    new_uid = to_object_id(new_hod_user_id)

    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, "Department not found."

    new_user = db.users.find_one({"_id": new_uid})
    if not new_user:
        return False, "New HOD user account not found."

    # Fetch new HOD's faculty record to check eligibility
    fac_new = db.faculty.find_one({"user_id": new_uid})
    if not fac_new:
        return False, "Selected user does not have a linked faculty record."

    is_eligible, elig_err = validate_hod_eligibility(fac_new.get("designation"), dept_oid, exclude_faculty_id=fac_new["_id"])
    if not is_eligible:
        return False, elig_err

    now = utc_now()
    old_hod_user_id = dept.get("hod_user_id")
    old_hod_name = "None"

    # Step 1: Demote previous HOD to faculty (preserving their faculty profile)
    if old_hod_user_id and old_hod_user_id != new_uid:
        old_hod = db.users.find_one({"_id": old_hod_user_id})
        if old_hod:
            old_hod_name = old_hod.get("full_name", "Previous HOD")
            db.users.update_one({"_id": old_hod_user_id}, {"$set": {"role": "faculty", "updated_at": now}})

    # Step 2: Promote new HOD
    db.users.update_one({"_id": new_uid}, {"$set": {"role": "hod", "department_id": dept_oid, "updated_at": now}})
    db.departments.update_one({"_id": dept_oid}, {"$set": {"hod_user_id": new_uid, "updated_at": now}})

    # Step 3: Record in HOD history
    creator_id = to_object_id(getattr(creator_user, "id", None)) if creator_user else None
    creator_name = getattr(creator_user, "full_name", "Super Admin") if creator_user else "Super Admin"
    db.hod_history.insert_one({
        "department_id": dept_oid,
        "department_name": dept.get("name"),
        "previous_hod_user_id": old_hod_user_id,
        "previous_hod_name": old_hod_name,
        "new_hod_user_id": new_uid,
        "new_hod_name": new_user.get("full_name"),
        "appointment_date": now,
        "replacement_date": now,
        "changed_by_user_id": creator_id,
        "changed_by_name": creator_name,
        "notes": f"HOD replaced: {old_hod_name} &rarr; {new_user.get('full_name')} ({fac_new.get('designation')}).",
        "created_at": now
    })

    return True, f"HOD for {dept.get('name')} successfully replaced with {new_user.get('full_name')}."

def update_hod_account(user_id, full_name, email, phone, designation=None, is_active=None):
    """Updates HOD details and keeps linked faculty document in sync."""
    db = get_db()
    uid = to_object_id(user_id)
    hod = db.users.find_one({"_id": uid, "role": "hod"})
    if not hod:
        return False, "HOD account not found."
    
    if is_email_taken(email, exclude_user_id=uid):
        return False, f"Email '{email}' is already in use by another account."
        
    now = utc_now()
    user_update = {
        "full_name": full_name,
        "email": email.strip().lower(),
        "phone": phone,
        "updated_at": now
    }
    fac_update = {
        "full_name": full_name,
        "email": email.strip().lower(),
        "phone": phone,
        "updated_at": now
    }

    if designation:
        ok_desig, desig, err = validate_designation(designation)
        if not ok_desig:
            return False, err
        # Check eligibility
        is_elig, elig_err = validate_hod_eligibility(desig, hod.get("department_id"))
        if not is_elig:
            return False, elig_err
        fac_update["designation"] = desig

    if is_active is not None:
        user_update["is_active"] = bool(is_active)
        fac_update["is_active"] = bool(is_active)
        dept_id = hod.get("department_id")
        if not is_active and dept_id:
            # If HOD is deactivated, remove active hod_user_id from department
            db.departments.update_one({"_id": dept_id, "hod_user_id": uid}, {"$set": {"hod_user_id": None, "updated_at": now}})
        elif is_active and dept_id:
            db.departments.update_one({"_id": dept_id}, {"$set": {"hod_user_id": uid, "updated_at": now}})

    db.users.update_one({"_id": uid}, {"$set": user_update})
    db.faculty.update_one({"user_id": uid}, {"$set": fac_update})
    return True, None

def create_faculty_member(full_name, faculty_id, email, phone, designation, department_id, username, password, qualification="", joining_date=None, is_active=True):
    """
    Creates a faculty academic record and corresponding user login account.
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return False, None, "Invalid department ID."
        
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, None, "Department not found."

    ok_desig, clean_desig, desig_err = validate_designation(designation)
    if not ok_desig:
        return False, None, desig_err

    cleaned_username = username.strip().lower()
    cleaned_email = email.strip().lower()
    cleaned_faculty_id = faculty_id.strip().upper()

    if is_username_taken(cleaned_username):
        return False, None, f"Username '{cleaned_username}' is already in use."
    if is_email_taken(cleaned_email):
        return False, None, f"Email '{cleaned_email}' is already in use."
    if is_faculty_id_taken(cleaned_faculty_id):
        return False, None, f"Faculty ID '{cleaned_faculty_id}' is already registered."

    now = utc_now()

    # 1. Create User Account
    user_doc = {
        "full_name": full_name,
        "username": cleaned_username,
        "email": cleaned_email,
        "password_hash": hash_password(password),
        "phone": phone,
        "role": "faculty",
        "member_category": "Academic Staff",
        "designation": clean_desig,
        "department_id": dept_oid,
        "linked_record_id": None,
        "is_active": bool(is_active),
        "must_change_password": False,
        "created_at": now,
        "updated_at": now
    }
    user_res = db.users.insert_one(user_doc)
    user_id = user_res.inserted_id

    # 2. Create Faculty Record
    fac_doc = {
        "user_id": user_id,
        "faculty_id": cleaned_faculty_id,
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "member_category": "Academic Staff",
        "designation": clean_desig,
        "qualification": qualification.strip() if qualification else "",
        "department_id": dept_oid,
        "is_active": bool(is_active),
        "joining_date": joining_date or now,
        "created_at": now,
        "updated_at": now
    }
    fac_res = db.faculty.insert_one(fac_doc)
    fac_record_id = fac_res.inserted_id

    # 3. Link Faculty Record ID in User Document
    db.users.update_one({"_id": user_id}, {"$set": {"linked_record_id": fac_record_id}})

    log_audit_event(
        action="user_created",
        resource_type="user",
        resource_id=str(user_id),
        department_id=dept_oid,
        department_name=dept.get("name"),
        new_state="faculty",
        remarks=f"Created faculty @{cleaned_username} ({clean_desig})"
    )

    return True, str(fac_record_id), None

def update_faculty_member(fac_id, full_name, email, phone, designation, qualification="", department_id=None, is_active=None):
    """Updates a faculty member and keeps their user login document in sync."""
    db = get_db()
    foid = to_object_id(fac_id)
    fac = db.faculty.find_one({"_id": foid})
    if not fac:
        return False, "Faculty record not found."
    
    ok_desig, clean_desig, desig_err = validate_designation(designation)
    if not ok_desig:
        return False, desig_err

    uid = fac.get("user_id")
    cleaned_email = email.strip().lower()

    if is_email_taken(cleaned_email, exclude_user_id=uid):
        return False, f"Email '{cleaned_email}' is already in use by another user."

    now = utc_now()
    fac_update = {
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "designation": clean_desig,
        "qualification": qualification.strip() if qualification else "",
        "updated_at": now
    }
    user_update = {
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "updated_at": now
    }

    if department_id is not None:
        dept_oid = to_object_id(department_id)
        if dept_oid:
            fac_update["department_id"] = dept_oid
            user_update["department_id"] = dept_oid

    if is_active is not None:
        fac_update["is_active"] = bool(is_active)
        user_update["is_active"] = bool(is_active)

    db.faculty.update_one({"_id": foid}, {"$set": fac_update})
    if uid:
        db.users.update_one({"_id": uid}, {"$set": user_update})

    return True, None

def create_student_member(full_name, registration_number, email, phone, program, academic_semester, department_id, username, password, designation=None, admission_date=None, is_active=True, must_change_password=False):
    """
    Creates a student academic record with Academic Semester/Session (e.g. 'Fall 2026')
    and corresponding user login account.
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return False, None, "Invalid department ID."
        
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, None, "Department not found."

    cleaned_username = username.strip().lower()
    cleaned_email = email.strip().lower()
    cleaned_reg_num = registration_number.strip().upper()
    cleaned_session = academic_semester.strip()

    # Determine designation if not explicitly provided
    if not designation:
        clean_prog = program.strip().upper()
        if "PHD" in clean_prog:
            clean_desig = "PhD Student"
        elif "MPHIL" in clean_prog or "MS" in clean_prog:
            clean_desig = "MS Student"
        else:
            clean_desig = "BS Student"
    else:
        clean_desig = designation.strip()

    if is_username_taken(cleaned_username):
        return False, None, f"Username '{cleaned_username}' is already in use."
    if is_email_taken(cleaned_email):
        return False, None, f"Email '{cleaned_email}' is already in use."
    if is_registration_number_taken(cleaned_reg_num):
        return False, None, f"Registration number '{cleaned_reg_num}' is already registered."

    now = utc_now()

    # 1. Create User Account
    user_doc = {
        "full_name": full_name,
        "username": cleaned_username,
        "email": cleaned_email,
        "password_hash": hash_password(password),
        "phone": phone,
        "role": "student",
        "member_category": "Student",
        "designation": clean_desig,
        "department_id": dept_oid,
        "linked_record_id": None,
        "is_active": bool(is_active),
        "must_change_password": bool(must_change_password),
        "created_at": now,
        "updated_at": now
    }
    user_res = db.users.insert_one(user_doc)
    user_id = user_res.inserted_id

    # 2. Create Student Record (using academic_semester as a string, e.g. 'Fall 2026')
    stu_doc = {
        "user_id": user_id,
        "registration_number": cleaned_reg_num,
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "program": program.strip().upper(),
        "academic_semester": cleaned_session,
        "member_category": "Student",
        "designation": clean_desig,
        "department_id": dept_oid,
        "admission_date": admission_date or now,
        "is_active": bool(is_active),
        "created_at": now,
        "updated_at": now
    }
    stu_res = db.students.insert_one(stu_doc)
    stu_record_id = stu_res.inserted_id

    # 3. Link Student Record ID in User Document
    db.users.update_one({"_id": user_id}, {"$set": {"linked_record_id": stu_record_id}})

    log_audit_event(
        action="user_created",
        resource_type="user",
        resource_id=str(user_id),
        department_id=dept_oid,
        department_name=dept.get("name"),
        new_state="student",
        remarks=f"Created student @{cleaned_username} ({cleaned_reg_num})"
    )

    return True, str(stu_record_id), None

def update_student_member(stu_id, full_name, email, phone, program, academic_semester, department_id=None, is_active=None):
    """Updates a student record and keeps user document in sync."""
    db = get_db()
    soid = to_object_id(stu_id)
    stu = db.students.find_one({"_id": soid})
    if not stu:
        return False, "Student record not found."
    
    uid = stu.get("user_id")
    cleaned_email = email.strip().lower()

    if is_email_taken(cleaned_email, exclude_user_id=uid):
        return False, f"Email '{cleaned_email}' is already in use by another user."

    now = utc_now()
    stu_update = {
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "program": program.strip().upper(),
        "academic_semester": academic_semester.strip(),
        "updated_at": now
    }
    user_update = {
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "updated_at": now
    }

    if department_id is not None:
        dept_oid = to_object_id(department_id)
        if dept_oid:
            stu_update["department_id"] = dept_oid
            user_update["department_id"] = dept_oid

    if is_active is not None:
        stu_update["is_active"] = bool(is_active)
        user_update["is_active"] = bool(is_active)

    db.students.update_one({"_id": soid}, {"$set": stu_update})
    if uid:
        db.users.update_one({"_id": uid}, {"$set": user_update})

    return True, None

def update_student_semester_only(stu_id, new_academic_semester):
    """
    Updates a student's Academic Semester / Session in place when they advance.
    Preserves student registration number, user identity, and history.
    """
    db = get_db()
    soid = to_object_id(stu_id)
    stu = db.students.find_one({"_id": soid})
    if not stu:
        return False, "Student record not found."

    now = utc_now()
    db.students.update_one(
        {"_id": soid},
        {"$set": {
            "academic_semester": new_academic_semester.strip(),
            "updated_at": now
        }}
    )
    return True, f"Student {stu.get('full_name')} ({stu.get('registration_number')}) advanced to {new_academic_semester.strip()}."

def create_staff_member(full_name, employee_id, email, phone, member_category, designation, department_id, username, password, qualification="", is_active=True, must_change_password=False, system_role="staff"):
    """
    Creates a staff member (Administrative Staff) and corresponding user login account with role 'staff' or 'department_admin'.
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return False, None, "Invalid department ID."
        
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, None, "Department not found."

    if member_category not in ["Administrative Staff"]:
        return False, None, "Invalid staff member category. Must be 'Administrative Staff'."

    from services.designation_service import is_valid_designation_for_category
    if not is_valid_designation_for_category(member_category, designation, dept_oid):
        return False, None, f"Invalid designation '{designation}' for {member_category}."

    cleaned_username = username.strip().lower()
    cleaned_email = email.strip().lower()
    cleaned_emp_id = employee_id.strip().upper()

    if is_username_taken(cleaned_username):
        return False, None, f"Username '{cleaned_username}' is already in use."
    if is_email_taken(cleaned_email):
        return False, None, f"Email '{cleaned_email}' is already in use."
    if is_staff_id_taken(cleaned_emp_id):
        return False, None, f"Employee ID '{cleaned_emp_id}' is already registered."

    now = utc_now()
    assigned_role = system_role if system_role in ["staff", "department_admin"] else "staff"

    # 1. Create User Account
    user_doc = {
        "full_name": full_name,
        "username": cleaned_username,
        "email": cleaned_email,
        "password_hash": hash_password(password),
        "phone": phone,
        "role": assigned_role,
        "member_category": member_category,
        "designation": designation.strip(),
        "department_id": dept_oid,
        "linked_record_id": None,
        "is_active": bool(is_active),
        "must_change_password": bool(must_change_password),
        "created_at": now,
        "updated_at": now
    }
    user_res = db.users.insert_one(user_doc)
    user_id = user_res.inserted_id

    # 2. Create Staff Record
    staff_doc = {
        "user_id": user_id,
        "employee_id": cleaned_emp_id,
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "member_category": member_category,
        "designation": designation.strip(),
        "qualification": qualification.strip() if qualification else "",
        "department_id": dept_oid,
        "is_active": bool(is_active),
        "created_at": now,
        "updated_at": now
    }
    staff_res = db.staff.insert_one(staff_doc)
    staff_record_id = staff_res.inserted_id

    # 3. Link Staff Record ID in User Document
    db.users.update_one({"_id": user_id}, {"$set": {"linked_record_id": staff_record_id}})

    # If role is department_admin, update department document
    if assigned_role == "department_admin":
        db.departments.update_one({"_id": dept_oid}, {"$set": {"admin_user_id": user_id, "updated_at": now}})

    log_audit_event(
        action="user_created",
        resource_type="user",
        resource_id=str(user_id),
        department_id=dept_oid,
        department_name=dept.get("name"),
        new_state=assigned_role,
        remarks=f"Created staff @{cleaned_username} ({designation.strip()})"
    )

    return True, str(staff_record_id), None

def create_department_member(full_name, identifier_code, email, phone, member_category, designation, system_role, department_id, username, password, program=None, academic_semester=None, qualification="", is_active=True, must_change_password=False):
    """
    Unified entry point for adding department members across the 3 categories:
    - Academic Staff -> faculty
    - Administrative Staff -> staff
    - Student -> student
    Strictly forbids elevating role to hod, department_admin, or super_admin during member creation.
    """
    expected_roles = {
        "Academic Staff": "faculty",
        "Administrative Staff": "staff",
        "Student": "student"
    }
    if member_category not in expected_roles:
        return False, None, f"Unsupported member category: '{member_category}'."

    expected_role = expected_roles[member_category]
    if system_role and system_role != expected_role:
        return False, None, f"Unauthorized system role '{system_role}'. New {member_category} accounts must hold role '{expected_role}'."

    if member_category == "Academic Staff":
        return create_faculty_member(
            full_name=full_name,
            faculty_id=identifier_code,
            email=email,
            phone=phone,
            designation=designation,
            department_id=department_id,
            username=username,
            password=password,
            qualification=qualification,
            is_active=is_active
        )
    elif member_category == "Administrative Staff":
        return create_staff_member(
            full_name=full_name,
            employee_id=identifier_code,
            email=email,
            phone=phone,
            member_category="Administrative Staff",
            designation=designation,
            department_id=department_id,
            username=username,
            password=password,
            qualification=qualification,
            is_active=is_active,
            must_change_password=must_change_password,
            system_role="staff"
        )
    elif member_category == "Student":
        return create_student_member(
            full_name=full_name,
            registration_number=identifier_code,
            email=email,
            phone=phone,
            program=program or "BSCS",
            academic_semester=academic_semester or "Fall 2026",
            department_id=department_id,
            username=username,
            password=password,
            designation=designation,
            is_active=is_active,
            must_change_password=must_change_password
        )


def _restore_base_role_for_member(user_doc):
    """Restores the appropriate base system role when a Department Admin is replaced or revoked."""
    orig = user_doc.get("previous_base_role")
    if orig in ("faculty", "staff"):
        return orig
    if user_doc.get("member_category") == "Academic Staff":
        return "faculty"
    return "staff"


def appoint_department_admin(department_id, user_id, appointed_by_user=None):
    """
    Appoints an existing active Faculty or Administrative Staff member of a department as Department Admin.
    - Enforces HOD authority and same-department ownership when actor is provided
    - Restores previous Department Admin back to their base role ('faculty' or 'staff')
    - Sets target user role to 'department_admin'
    - Updates department document with admin_user_id and resets delegated notification perms
    - Records entry in dept_admin_history and audit_logs
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    uid = to_object_id(user_id)
    if not dept_oid or not uid:
        return False, "Invalid department or user ID."

    if appointed_by_user is not None:
        actor_role = appointed_by_user.get("role") if isinstance(appointed_by_user, dict) else getattr(appointed_by_user, "role", None)
        actor_dept = appointed_by_user.get("department_id") if isinstance(appointed_by_user, dict) else getattr(appointed_by_user, "department_id", None)
        if actor_role != "hod":
            return False, "Only the Head of Department (HOD) can appoint a Department Admin."
        if str(to_object_id(actor_dept)) != str(dept_oid):
            return False, "You can only appoint a Department Admin for your own department."

    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, "Department not found."

    user = db.users.find_one({"_id": uid, "department_id": dept_oid})
    if not user:
        return False, "Selected user does not exist in your department."

    if not user.get("is_active", True):
        return False, "Inactive members cannot be appointed as Department Admin."

    if user.get("role") not in ("faculty", "staff", "department_admin") or user.get("member_category") not in ("Academic Staff", "Administrative Staff"):
        return False, "Only eligible Faculty or Administrative Staff members can be appointed as Department Admin."

    now = utc_now()
    prev_admin_id = dept.get("admin_user_id")
    prev_admin_name = "None"

    if prev_admin_id and prev_admin_id == uid and user.get("role") == "department_admin":
        return False, f"{user.get('full_name')} is already the active Department Admin."

    if prev_admin_id and prev_admin_id != uid:
        prev_user = db.users.find_one({"_id": prev_admin_id})
        if prev_user:
            prev_admin_name = prev_user.get("full_name", "Previous Admin")
            restored_role = _restore_base_role_for_member(prev_user)
            db.users.update_one(
                {"_id": prev_admin_id},
                {"$set": {"role": restored_role, "updated_at": now}, "$unset": {"previous_base_role": ""}}
            )

    # Promote new department admin while remembering their base role for safe revocation
    base_role = user.get("role") if user.get("role") in ("faculty", "staff") else (
        "faculty" if user.get("member_category") == "Academic Staff" else "staff"
    )
    db.users.update_one(
        {"_id": uid},
        {"$set": {"role": "department_admin", "previous_base_role": base_role, "updated_at": now}}
    )
    dept_update_fields = {"admin_user_id": uid, "updated_at": now}
    if prev_admin_id and prev_admin_id != uid:
        dept_update_fields["dept_admin_can_publish_official_notifications"] = False
    db.departments.update_one({"_id": dept_oid}, {"$set": dept_update_fields})

    appointer_id = to_object_id(appointed_by_user.get("_id") if isinstance(appointed_by_user, dict) else getattr(appointed_by_user, "id", None)) if appointed_by_user else None
    appointer_name = (appointed_by_user.get("full_name") if isinstance(appointed_by_user, dict) else getattr(appointed_by_user, "full_name", "HOD")) if appointed_by_user else "HOD"

    db.dept_admin_history.insert_one({
        "department_id": dept_oid,
        "department_name": dept.get("name"),
        "previous_admin_user_id": prev_admin_id,
        "previous_admin_name": prev_admin_name,
        "new_admin_user_id": uid,
        "new_admin_name": user.get("full_name"),
        "appointment_date": now,
        "appointed_by_user_id": appointer_id,
        "appointed_by_name": appointer_name,
        "notes": f"Appointed {user.get('full_name')} ({user.get('member_category')} - {user.get('designation')}) as Department Admin.",
        "created_at": now
    })

    log_audit_event(
        action="dept_admin_appointed",
        resource_type="department",
        resource_id=str(dept_oid),
        user=appointed_by_user,
        department_id=dept_oid,
        department_name=dept.get("name"),
        previous_state=prev_admin_name,
        new_state=f"{user.get('full_name')} (@{user.get('username')})",
        remarks=f"HOD appointed {user.get('full_name')} as Department Admin."
    )

    return True, f"{user.get('full_name')} is now the Department Admin for {dept.get('name')}."


def revoke_department_admin(department_id, revoked_by_user):
    """
    HOD revokes the current Department Admin appointment, restoring the user's base
    role ('faculty' or 'staff'), clearing admin_user_id, and recording audit history.
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return False, "Invalid department ID."

    if not revoked_by_user:
        return False, "Authentication required."
    actor_role = revoked_by_user.get("role") if isinstance(revoked_by_user, dict) else getattr(revoked_by_user, "role", None)
    actor_dept = revoked_by_user.get("department_id") if isinstance(revoked_by_user, dict) else getattr(revoked_by_user, "department_id", None)
    if actor_role != "hod":
        return False, "Only the Head of Department (HOD) can revoke a Department Admin appointment."
    if str(to_object_id(actor_dept)) != str(dept_oid):
        return False, "You can only manage the Department Admin for your own department."

    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, "Department not found."

    prev_admin_id = dept.get("admin_user_id")
    if not prev_admin_id:
        return False, "No active Department Admin is currently appointed for this department."

    prev_user = db.users.find_one({"_id": prev_admin_id, "department_id": dept_oid})
    now = utc_now()
    prev_admin_name = prev_user.get("full_name", "Previous Admin") if prev_user else "Previous Admin"

    if prev_user:
        restored_role = _restore_base_role_for_member(prev_user)
        db.users.update_one(
            {"_id": prev_admin_id},
            {"$set": {"role": restored_role, "updated_at": now}, "$unset": {"previous_base_role": ""}}
        )

    db.departments.update_one(
        {"_id": dept_oid},
        {"$set": {
            "admin_user_id": None,
            "dept_admin_can_publish_official_notifications": False,
            "updated_at": now
        }}
    )

    actor_id = to_object_id(revoked_by_user.get("_id") if isinstance(revoked_by_user, dict) else getattr(revoked_by_user, "id", None))
    actor_name = revoked_by_user.get("full_name") if isinstance(revoked_by_user, dict) else getattr(revoked_by_user, "full_name", "HOD")

    db.dept_admin_history.insert_one({
        "department_id": dept_oid,
        "department_name": dept.get("name"),
        "previous_admin_user_id": prev_admin_id,
        "previous_admin_name": prev_admin_name,
        "new_admin_user_id": None,
        "new_admin_name": "None (Revoked)",
        "appointment_date": now,
        "appointed_by_user_id": actor_id,
        "appointed_by_name": actor_name,
        "notes": f"Revoked Department Admin appointment from {prev_admin_name}.",
        "created_at": now
    })

    log_audit_event(
        action="dept_admin_revoked",
        resource_type="department",
        resource_id=str(dept_oid),
        user=revoked_by_user,
        department_id=dept_oid,
        department_name=dept.get("name"),
        previous_state=prev_admin_name,
        new_state="None (Revoked)",
        remarks=f"HOD revoked Department Admin role from {prev_admin_name}."
    )

    return True, f"Department Admin appointment for {prev_admin_name} has been revoked."

def replace_department_admin(department_id, new_admin_user_id, appointed_by_user=None):
    """Replaces the Department Admin with another Administrative Staff member."""
    return appoint_department_admin(department_id, new_admin_user_id, appointed_by_user)


def set_dept_admin_official_notification_permission(department_id, allowed, updated_by_user):
    """
    HOD grants or revokes Department Admin authorization to create & directly publish
    departmental Official Notifications (without per-notification approval).
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return False, "Invalid department ID."

    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, "Department not found."

    if not updated_by_user or getattr(updated_by_user, "role", None) != "hod":
        return False, "Only the Head of Department can update this authorization."
    if str(getattr(updated_by_user, "department_id", "")) != str(dept_oid):
        return False, "You can only configure permissions for your own department."

    now = utc_now()
    prev_val = bool(dept.get("dept_admin_can_publish_official_notifications", False))
    new_val = bool(allowed)
    actor_id = to_object_id(getattr(updated_by_user, "id", None))
    actor_name = getattr(updated_by_user, "full_name", "HOD")

    db.departments.update_one(
        {"_id": dept_oid},
        {"$set": {
            "dept_admin_can_publish_official_notifications": new_val,
            "dept_admin_notif_perm_updated_at": now,
            "dept_admin_notif_perm_by_id": actor_id,
            "dept_admin_notif_perm_by_name": actor_name,
            "updated_at": now
        }}
    )

    log_audit_event(
        action="dept_admin_official_notif_permission_changed",
        resource_type="department",
        resource_id=str(dept_oid),
        user=updated_by_user,
        department_id=dept_oid,
        department_name=dept.get("name"),
        previous_state="granted" if prev_val else "revoked",
        new_state="granted" if new_val else "revoked",
        remarks=f"HOD {'granted' if new_val else 'revoked'} Department Admin Official Notifications publishing permission."
    )

    status_label = "granted" if new_val else "revoked"
    return True, f"Department Admin permission to publish Official Notifications has been {status_label}."

def update_department_member(user_id, full_name, email, phone, designation, member_category=None, program=None, academic_semester=None, qualification="", is_active=None):
    """
    Updates department member information in users and linked records (faculty, staff, students).
    """
    db = get_db()
    uid = to_object_id(user_id)
    user = db.users.find_one({"_id": uid})
    if not user:
        return False, "User account not found."

    cleaned_email = email.strip().lower()
    if is_email_taken(cleaned_email, exclude_user_id=uid):
        return False, f"Email '{cleaned_email}' is already in use by another account."

    now = utc_now()
    user_update = {
        "full_name": full_name,
        "email": cleaned_email,
        "phone": phone,
        "designation": designation.strip() if designation else user.get("designation"),
        "updated_at": now
    }
    if member_category:
        user_update["member_category"] = member_category
    if is_active is not None:
        user_update["is_active"] = bool(is_active)

    db.users.update_one({"_id": uid}, {"$set": user_update})

    # Update linked collection based on member_category first (supports faculty promoted to department_admin)
    role = user.get("role")
    eff_cat = user.get("member_category") or member_category
    if eff_cat == "Academic Staff" or role in ["faculty", "hod"]:
        fac_update = {
            "full_name": full_name,
            "email": cleaned_email,
            "phone": phone,
            "designation": designation.strip() if designation else user.get("designation"),
            "qualification": qualification.strip() if qualification else "",
            "updated_at": now
        }
        if is_active is not None:
            fac_update["is_active"] = bool(is_active)
        db.faculty.update_one({"user_id": uid}, {"$set": fac_update})
    elif eff_cat == "Administrative Staff" or role in ["staff", "department_admin"]:
        staff_update = {
            "full_name": full_name,
            "email": cleaned_email,
            "phone": phone,
            "designation": designation.strip() if designation else user.get("designation"),
            "qualification": qualification.strip() if qualification else "",
            "updated_at": now
        }
        if member_category:
            staff_update["member_category"] = member_category
        if is_active is not None:
            staff_update["is_active"] = bool(is_active)
        db.staff.update_one({"user_id": uid}, {"$set": staff_update})
    elif role == "student":
        stu_update = {
            "full_name": full_name,
            "email": cleaned_email,
            "phone": phone,
            "designation": designation.strip() if designation else user.get("designation"),
            "updated_at": now
        }
        if program:
            stu_update["program"] = program.strip().upper()
        if academic_semester:
            stu_update["academic_semester"] = academic_semester.strip()
        if is_active is not None:
            stu_update["is_active"] = bool(is_active)
        db.students.update_one({"user_id": uid}, {"$set": stu_update})

    log_audit_event(
        action="user_updated",
        resource_type="user",
        resource_id=str(uid),
        department_id=user.get("department_id"),
        previous_state=user.get("full_name"),
        new_state=full_name,
        remarks=f"Updated member profile ({user.get('username')})."
    )

    return True, None

def toggle_user_active_status(user_id):
    """
    Toggles the active/inactive status of a user.
    Protects the last active Super Admin from accidental deactivation.
    Also syncs status to linked faculty/staff/student record.
    """
    db = get_db()
    uid = to_object_id(user_id)
    user = db.users.find_one({"_id": uid})
    if not user:
        return False, "User not found."

    current_status = user.get("is_active", True)
    new_status = not current_status

    # Security rule: Protect the last active Super Admin
    if user.get("role") == "super_admin" and not new_status:
        if count_active_super_admins() <= 1:
            return False, "Cannot deactivate the only active Super Admin account! The system requires at least one active Super Admin."

    now = utc_now()
    db.users.update_one({"_id": uid}, {"$set": {"is_active": new_status, "updated_at": now}})

    # Sync with linked record
    if user.get("role") in ["faculty", "hod"]:
        db.faculty.update_one({"user_id": uid}, {"$set": {"is_active": new_status, "updated_at": now}})
        if user.get("role") == "hod":
            if not new_status and user.get("department_id"):
                db.departments.update_one({"_id": user["department_id"], "hod_user_id": uid}, {"$set": {"hod_user_id": None, "updated_at": now}})
            elif new_status and user.get("department_id"):
                db.departments.update_one({"_id": user["department_id"]}, {"$set": {"hod_user_id": uid, "updated_at": now}})
    elif user.get("role") in ["staff", "department_admin"]:
        db.staff.update_one({"user_id": uid}, {"$set": {"is_active": new_status, "updated_at": now}})
        if user.get("role") == "department_admin":
            if not new_status and user.get("department_id"):
                db.departments.update_one({"_id": user["department_id"], "admin_user_id": uid}, {"$set": {"admin_user_id": None, "updated_at": now}})
            elif new_status and user.get("department_id"):
                db.departments.update_one({"_id": user["department_id"]}, {"$set": {"admin_user_id": uid, "updated_at": now}})
    elif user.get("role") == "student":
        db.students.update_one({"user_id": uid}, {"$set": {"is_active": new_status, "updated_at": now}})

    if not new_status:
        revoke_user_sessions(uid, reason="account_deactivated")

    log_audit_event(
        action="user_status_toggled",
        resource_type="user",
        resource_id=str(uid),
        department_id=user.get("department_id"),
        previous_state="active" if current_status else "inactive",
        new_state="active" if new_status else "inactive",
        remarks=f"Toggled account @{user.get('username')}"
    )

    action_word = "activated" if new_status else "deactivated"
    return True, f"Account '{user.get('username')}' has been successfully {action_word}."

def reset_user_password(user_id, new_password, must_change=False):
    """Resets a user's password and sets password change flag if required."""
    db = get_db()
    uid = to_object_id(user_id)
    user = db.users.find_one({"_id": uid})
    if not user:
        return False, "User not found."
    
    now = utc_now()
    db.users.update_one(
        {"_id": uid},
        {"$set": {
            "password_hash": hash_password(new_password),
            "must_change_password": bool(must_change),
            "updated_at": now
        }}
    )
    revoke_user_sessions(uid, reason="password_reset")
    log_audit_event(
        action="password_reset",
        resource_type="user",
        resource_id=str(uid),
        department_id=user.get("department_id"),
        remarks=f"Administrative password reset for @{user.get('username')} (must_change={bool(must_change)})"
    )
    return True, "Password has been successfully updated."
