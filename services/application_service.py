"""
Application Management & File Tracking Service.
Handles:
- Sequential Application ID generation (FTR-YYYY-XXXXX)
- Application creation and attachment handling
- Confirmed Application Workflows:
  * Same-Department: Student -> Dept Admin -> Faculty/Staff -> Direct to HOD -> Closed
  * Cross-Department: Sending Dept Admin -> Faculty/Staff -> Sending HOD -> Dept Admin forwards -> Receiving Dept Admin -> Faculty/Staff -> Receiving HOD -> Closed
- Application Close & Lock System:
  * Final decision (Approval by destination HOD or any Rejection) automatically closes and locks application.
  * Reopen functionality strictly restricted to authorized HOD with mandatory justification reason.
- Forwarding & Responsibility Transfer:
  * Single current responsible person.
  * Previous responsible person loses processing/forwarding rights (read-only preserved).
  * Clear tracking: current, previous, assigned by, assignment date, assignment remarks.
- Persistent Notification System in MongoDB:
  * 9 defined lifecycle events.
  * Bell icon with live unread badge, interactive dropdown, and full notifications page.
- 3-tier comments: Public, Internal, Confidential (backend privacy enforcement)
- Immutable audit timeline (application_history)
"""

from datetime import datetime, timezone
from pymongo import ReturnDocument
from bson.objectid import ObjectId
from database import get_db, to_object_id
from services.audit_service import log_audit_event
from services.notification_service import (
    create_notification,
    get_user_notifications,
    get_user_notifications_paginated,
    get_unread_notification_count,
    mark_notification_as_read,
    mark_notification_as_unread,
    mark_all_notifications_as_read
)

def utc_now():
    """Returns current UTC datetime."""
    return datetime.now(timezone.utc)

def ensure_user_obj(u):
    """Converts a dict or UserMixin to User object if needed."""
    if isinstance(u, dict):
        from auth import User
        return User(u)
    return u

def generate_application_id(db=None):
    """
    Generates a unique, sequential, permanent Application ID: FTR-YYYY-XXXXX
    e.g. FTR-2026-00001, FTR-2026-00002.
    Uses atomic MongoDB counters to prevent collisions.
    """
    if db is None:
        db = get_db()
    current_year = datetime.now(timezone.utc).year
    counter_id = f"application_id_{current_year}"
    
    counter = db.counters.find_one_and_update(
        {"_id": counter_id},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER
    )
    seq_num = counter.get("seq", 1)
    return f"FTR-{current_year}-{seq_num:05d}"

def create_application(sender_user, destination_department_id, subject, body, remarks="", attachments=None):
    """
    Creates a new application in MongoDB and initializes its audit timeline.
    Event 1: Notifies receiving Department Admin (and origin if different).
    Returns: (success: bool, application_doc or None, error_message: str or None)
    """
    sender_user = ensure_user_obj(sender_user)
    if sender_user.role == "super_admin":
        return False, None, "Super Admin has read-only monitoring access and cannot create applications."
    db = get_db()
    
    if not subject or not subject.strip():
        return False, None, "Application subject is required."
    if not body or not body.strip():
        return False, None, "Application description/body is required."

    dest_oid = to_object_id(destination_department_id)
    if not dest_oid:
        return False, None, "Invalid destination department."
        
    dest_dept = db.departments.find_one({"_id": dest_oid})
    if not dest_dept:
        return False, None, "Destination department not found."

    sender_dept_id = to_object_id(getattr(sender_user, "department_id", None))
    sender_dept = db.departments.find_one({"_id": sender_dept_id}) if sender_dept_id else None
    sender_dept_name = sender_dept.get("name", "Unknown Department") if sender_dept else "University Administration"

    # Origin department is sender's department (or destination if sender has no dept, e.g. super admin)
    origin_dept_id = sender_dept_id or dest_oid
    origin_dept_name = sender_dept_name if sender_dept else dest_dept.get("name")

    app_id = generate_application_id(db)
    now = utc_now()

    # Determine identifier code (roll number or employee ID)
    sender_code = ""
    if sender_user.role == "student":
        stu = sender_user.get_student_record() if hasattr(sender_user, "get_student_record") else None
        if stu:
            sender_code = stu.get("registration_number", "")
    elif sender_user.role in ["faculty", "hod"]:
        fac = sender_user.get_faculty_record() if hasattr(sender_user, "get_faculty_record") else None
        if fac:
            sender_code = fac.get("faculty_id", "")
    elif sender_user.role in ["staff", "department_admin"]:
        stf = sender_user.get_staff_record() if hasattr(sender_user, "get_staff_record") else None
        if stf:
            sender_code = stf.get("employee_id", "")

    app_doc = {
        "application_id": app_id,
        "sender_id": to_object_id(sender_user.id),
        "sender_name": sender_user.full_name,
        "sender_role": sender_user.role,
        "sender_email": sender_user.email,
        "sender_identifier": sender_code,
        "origin_department_id": origin_dept_id,
        "origin_department_name": origin_dept_name,
        "destination_department_id": dest_oid,
        "destination_department_name": dest_dept.get("name"),
        "current_department_id": origin_dept_id,
        "current_department_name": origin_dept_name,
        "subject": subject.strip(),
        "body": body.strip(),
        "remarks": remarks.strip() if remarks else "",
        "status": "submitted",
        "current_assigned_to_id": None,
        "current_assigned_to_name": None,
        "current_assigned_role": None,
        "current_assigned_at": None,
        "current_responsible_user_id": None,
        "current_responsible_user_name": None,
        "current_responsible_role": None,
        "previous_responsible_user_id": None,
        "previous_responsible_user_name": None,
        "previous_responsible_role": None,
        "assigned_by_id": None,
        "assigned_by_name": None,
        "assigned_by_role": None,
        "assignment_date": None,
        "assignment_remarks": "",
        "origin_hod_approval": None,
        "destination_hod_approval": None,
        "is_closed": False,
        "final_decision": None,
        "closed_at": None,
        "closed_by_id": None,
        "closed_by_name": None,
        "rejection_reason": None,
        "revision_instructions": None,
        "reopened_at": None,
        "reopened_by_id": None,
        "reopened_by_name": None,
        "reopen_reason": None,
        "attachments": attachments or [],
        "created_at": now,
        "updated_at": now
    }

    res = db.applications.insert_one(app_doc)

    # Initial Audit Trail Log
    db.application_history.insert_one({
        "application_id": app_id,
        "action": "submitted",
        "actor_id": to_object_id(sender_user.id),
        "actor_name": sender_user.full_name,
        "actor_role": sender_user.role,
        "department_id": origin_dept_id,
        "department_name": origin_dept_name,
        "remarks": remarks.strip() if remarks else "Application created and submitted.",
        "metadata": {
            "origin_department": origin_dept_name,
            "destination_department": dest_dept.get("name")
        },
        "timestamp": now
    })

    # Optional initial public remark as a comment
    if remarks and remarks.strip():
        db.application_comments.insert_one({
            "application_id": app_id,
            "user_id": to_object_id(sender_user.id),
            "user_name": sender_user.full_name,
            "user_role": sender_user.role,
            "department_id": origin_dept_id,
            "department_name": origin_dept_name,
            "comment_text": remarks.strip(),
            "visibility": "public",
            "created_at": now
        })

    # Event 1: New application received -> Receiving Department Admin
    # Target is origin department admin (first receiver in workflow)
    receiving_depts = [origin_dept_id]
    if dest_oid and dest_oid != origin_dept_id:
        receiving_depts.append(dest_oid)
    dept_admins = list(db.users.find({
        "department_id": {"$in": receiving_depts},
        "role": {"$in": ["department_admin", "hod"]},
        "is_active": True
    }))
    for adm in dept_admins:
        create_notification(
            user_id=adm["_id"],
            title=f"New Application Received: {app_id}",
            message=f"New request submitted by {sender_user.full_name}: '{subject.strip()}'",
            link=f"/applications/view/{app_id}",
            category="application",
            event_type="new_application",
            resource_type="application",
            resource_id=app_id
        )

    log_audit_event(
        action="application_created",
        resource_type="application",
        resource_id=app_id,
        user=sender_user,
        new_state="submitted",
        remarks=f"Application submitted to {dest_dept.get('name')}."
    )

    return True, app_doc, None

def assign_application(app_id, assigned_to_user_id, admin_user, remarks=""):
    """
    Department Admin assigns or reassigns an application to a Faculty or Staff member.
    Enforces Responsibility Transfer & Department Jurisdiction:
    - Maintains single current responsible assignee within the current department.
    - Previous assignee loses processing/forwarding rights (read-only preserved).
    - Event 2: Notifies newly assigned member.
    - Event 3: If reassigned, notifies both new and previous responsible members.
    - Locks prevent modifications on closed applications.
    """
    admin_user = ensure_user_obj(admin_user)
    if admin_user.role == "super_admin":
        return False, "Super Admin has read-only access and cannot perform workflow actions."
    if admin_user.role not in ["department_admin", "hod"]:
        return False, "Only Department Admin or HOD can assign applications."

    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    curr_dept_id = app.get("current_department_id")
    if str(getattr(admin_user, "department_id", None)) != str(curr_dept_id):
        return False, "You do not have jurisdiction over this application's current department."

    assignee_uid = to_object_id(assigned_to_user_id)
    assignee = db.users.find_one({"_id": assignee_uid, "is_active": True})
    if not assignee:
        return False, "Selected assignee user not found or is inactive."
    if str(assignee.get("department_id")) != str(curr_dept_id) or assignee.get("role") not in ["faculty", "staff"]:
        return False, "Assignee must be an active Faculty or Staff member of the current department."

    now = utc_now()
    prev_responsible_id = app.get("current_responsible_user_id")
    prev_responsible_name = app.get("current_responsible_user_name")
    prev_responsible_role = app.get("current_responsible_role")

    is_reassignment = (prev_responsible_id is not None and str(prev_responsible_id) != str(assignee_uid))

    db.applications.update_one(
        {"application_id": app_id},
        {"$set": {
            "current_assigned_to_id": assignee_uid,
            "current_assigned_to_name": assignee.get("full_name"),
            "current_assigned_role": assignee.get("role"),
            "current_assigned_at": now,
            "current_responsible_user_id": assignee_uid,
            "current_responsible_user_name": assignee.get("full_name"),
            "current_responsible_role": assignee.get("role"),
            "previous_responsible_user_id": prev_responsible_id,
            "previous_responsible_user_name": prev_responsible_name,
            "previous_responsible_role": prev_responsible_role,
            "assigned_by_id": to_object_id(admin_user.id),
            "assigned_by_name": admin_user.full_name,
            "assigned_by_role": admin_user.role,
            "assignment_date": now,
            "assignment_remarks": remarks.strip() if remarks else "",
            "status": "under_processing",
            "updated_at": now
        }}
    )

    action = "reassigned" if is_reassignment else "assigned"
    if is_reassignment:
        action_text = f"Reassigned from {prev_responsible_name} to {assignee.get('full_name')} ({assignee.get('role').title()})."
    else:
        action_text = f"Assigned to {assignee.get('full_name')} ({assignee.get('role').title()})."
    if remarks:
        action_text += f" Remarks: {remarks.strip()}"

    db.application_history.insert_one({
        "application_id": app_id,
        "action": action,
        "actor_id": to_object_id(admin_user.id),
        "actor_name": admin_user.full_name,
        "actor_role": admin_user.role,
        "department_id": app.get("current_department_id"),
        "department_name": app.get("current_department_name"),
        "remarks": action_text,
        "metadata": {
            "assigned_to_id": str(assignee_uid),
            "assigned_to_name": assignee.get("full_name"),
            "assigned_to_role": assignee.get("role"),
            "previous_responsible_id": str(prev_responsible_id) if prev_responsible_id else None,
            "previous_responsible_name": prev_responsible_name
        },
        "timestamp": now
    })

    # Event 2: Application assigned -> Assigned Faculty/Staff
    create_notification(
        user_id=assignee_uid,
        title=f"Task Assigned: {app_id}",
        message=f"{admin_user.full_name} assigned application '{app.get('subject')}' to you for processing.",
        link=f"/applications/view/{app_id}"
    )

    # Event 3: Application reassigned -> Previous responsible member notified of transfer
    if is_reassignment and prev_responsible_id:
        create_notification(
            user_id=prev_responsible_id,
            title=f"Responsibility Reassigned: {app_id}",
            message=f"Application '{app.get('subject')}' has been reassigned to {assignee.get('full_name')}. Your active processing permissions have been transitioned to read-only.",
            link=f"/applications/view/{app_id}"
        )

    log_audit_event(
        action="application_reassigned" if is_reassignment else "application_assigned",
        resource_type="application",
        resource_id=app_id,
        user=admin_user,
        previous_state=app.get("status"),
        new_state="under_processing",
        remarks=f"Assigned to {assignee.get('full_name')}"
    )

    return True, f"Application {app_id} successfully {action} to {assignee.get('full_name')}."

def forward_to_member(app_id, target_user_id, current_user, remarks=""):
    """
    Assigned Faculty or Staff forwards the application to another Faculty or Staff
    member in the same department.
    - Performs responsibility transfer.
    - Previous member loses processing/forwarding rights (retains read-only view).
    - Single responsible person maintained.
    - Repeated member-to-member forwarding permitted.
    - Does NOT return to Department Admin.
    """
    current_user = ensure_user_obj(current_user)
    if current_user.role == "super_admin":
        return False, "Super Admin has read-only access and cannot forward applications."
    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    resp_id = app.get("current_responsible_user_id")
    if resp_id and str(resp_id) != str(current_user.id) and current_user.role not in ["department_admin", "hod"]:
        return False, "Only the current responsible person can forward this application to another member."

    target_uid = to_object_id(target_user_id)
    if not target_uid:
        return False, "Invalid target member selected."

    if str(target_uid) == str(current_user.id):
        return False, "Cannot forward the application to yourself."

    target_user = db.users.find_one({"_id": target_uid, "is_active": True})
    if not target_user:
        return False, "Selected target member was not found or is inactive."

    curr_dept_id = app.get("current_department_id")
    if str(target_user.get("department_id")) != str(curr_dept_id):
        return False, "Target member must belong to the same department."

    if target_user.get("role") not in ["faculty", "staff"]:
        return False, "Application can only be forwarded to Faculty or Staff members."

    now = utc_now()
    prev_responsible_id = to_object_id(current_user.id)
    prev_responsible_name = current_user.full_name
    prev_responsible_role = current_user.role

    db.applications.update_one(
        {"application_id": app_id},
        {"$set": {
            "current_assigned_to_id": target_uid,
            "current_assigned_to_name": target_user.get("full_name"),
            "current_assigned_role": target_user.get("role"),
            "current_assigned_at": now,
            "current_responsible_user_id": target_uid,
            "current_responsible_user_name": target_user.get("full_name"),
            "current_responsible_role": target_user.get("role"),
            "previous_responsible_user_id": prev_responsible_id,
            "previous_responsible_user_name": prev_responsible_name,
            "previous_responsible_role": prev_responsible_role,
            "status": "under_processing",
            "updated_at": now
        }}
    )

    action_text = f"Forwarded to {target_user.get('full_name')} ({target_user.get('role').title()})."
    if remarks and remarks.strip():
        action_text += f" Remarks: {remarks.strip()}"

    db.application_history.insert_one({
        "application_id": app_id,
        "action": "member_forwarded",
        "actor_id": prev_responsible_id,
        "actor_name": prev_responsible_name,
        "actor_role": prev_responsible_role,
        "department_id": curr_dept_id,
        "department_name": app.get("current_department_name"),
        "remarks": action_text,
        "metadata": {
            "forwarded_from_id": str(prev_responsible_id),
            "forwarded_from_name": prev_responsible_name,
            "forwarded_to_id": str(target_uid),
            "forwarded_to_name": target_user.get("full_name"),
            "forwarded_to_role": target_user.get("role")
        },
        "timestamp": now
    })

    if remarks and remarks.strip():
        db.application_comments.insert_one({
            "application_id": app_id,
            "user_id": prev_responsible_id,
            "user_name": prev_responsible_name,
            "user_role": prev_responsible_role,
            "department_id": curr_dept_id,
            "department_name": app.get("current_department_name"),
            "comment_text": f"[FORWARDING REMARKS] {remarks.strip()}",
            "visibility": "internal",
            "created_at": now
        })

    # Notify newly responsible member
    create_notification(
        user_id=target_uid,
        title=f"Task Forwarded to You: {app_id}",
        message=f"{prev_responsible_name} forwarded application '{app.get('subject')}' to you for processing.",
        link=f"/applications/view/{app_id}"
    )

    # Notify previous member of responsibility transition
    create_notification(
        user_id=prev_responsible_id,
        title=f"Responsibility Transferred: {app_id}",
        message=f"You forwarded application '{app.get('subject')}' to {target_user.get('full_name')}. Your active processing permissions have transitioned to read-only.",
        link=f"/applications/view/{app_id}"
    )

    log_audit_event(
        action="application_member_forwarded",
        resource_type="application",
        resource_id=app_id,
        user=current_user,
        previous_state=app.get("status"),
        new_state="under_processing",
        remarks=f"Forwarded to {target_user.get('full_name')}"
    )

    return True, f"Application {app_id} successfully forwarded to {target_user.get('full_name')}."

def add_processing_remarks(app_id, user, remarks, status_update=None):
    """
    Assigned Faculty or Staff records processing notes / verification updates.
    Enforces that only the current responsible member (or Dept Admin / HOD of dept) can process.
    Locks prevent modifications on closed applications.
    """
    user = ensure_user_obj(user)
    if user.role == "super_admin":
        return False, "Super Admin has read-only access and cannot add processing remarks."
    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    # Backend responsibility & department enforcement
    if user.role == "student":
        return False, "Students cannot add processing remarks."
    if str(getattr(user, "department_id", None)) != str(app.get("current_department_id")):
        return False, "You do not have department jurisdiction to process this application."
    resp_id = app.get("current_responsible_user_id")
    if resp_id and str(resp_id) != str(user.id) and user.role not in ["department_admin", "hod"]:
        return False, "Only the current responsible person can record processing remarks."
    if not resp_id and user.role not in ["department_admin", "hod"]:
        return False, "This application has not been assigned to you."

    if not remarks or not remarks.strip():
        return False, "Remarks cannot be empty."

    now = utc_now()
    update_data = {"updated_at": now}
    if status_update:
        update_data["status"] = status_update

    db.applications.update_one({"application_id": app_id}, {"$set": update_data})

    # Internal Comment
    db.application_comments.insert_one({
        "application_id": app_id,
        "user_id": to_object_id(user.id),
        "user_name": user.full_name,
        "user_role": user.role,
        "department_id": app.get("current_department_id"),
        "department_name": app.get("current_department_name"),
        "comment_text": remarks.strip(),
        "visibility": "internal",
        "created_at": now
    })

    # Audit Trail
    db.application_history.insert_one({
        "application_id": app_id,
        "action": "processing_remarks_added",
        "actor_id": to_object_id(user.id),
        "actor_name": user.full_name,
        "actor_role": user.role,
        "department_id": app.get("current_department_id"),
        "department_name": app.get("current_department_name"),
        "remarks": remarks.strip(),
        "metadata": {},
        "timestamp": now
    })

    return True, "Processing remarks recorded successfully."

def submit_to_hod_for_approval(app_id, user, remarks=""):
    """
    Assigned Faculty/Staff or Department Admin submits the application directly to the HOD for formal approval.
    Requirement 2.A: Faculty/Staff sends the application directly to the HOD (does NOT go back to Dept Admin).
    Event 5: Notifies concerned HOD that approval is required.
    Status moves to 'pending_hod_approval'.
    Locks prevent modifications on closed applications.
    """
    user = ensure_user_obj(user)
    if user.role == "super_admin":
        return False, "Super Admin has read-only access and cannot perform workflow actions."
    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    curr_dept_id = app.get("current_department_id")
    resp_id = app.get("current_responsible_user_id")
    is_resp = (resp_id and str(resp_id) == str(user.id))
    is_dept_admin = (user.role == "department_admin" and str(getattr(user, "department_id", None)) == str(curr_dept_id))

    if not (is_resp or is_dept_admin or user.role == "hod"):
        return False, "Only the assigned responsible member or Department Admin can submit this file to the HOD."

    dept = db.departments.find_one({"_id": curr_dept_id})
    if not dept or not dept.get("hod_user_id"):
        return False, "No active HOD is currently appointed for this department."

    now = utc_now()
    db.applications.update_one(
        {"application_id": app_id},
        {"$set": {
            "status": "pending_hod_approval",
            "updated_at": now
        }}
    )

    action_text = f"Submitted to Head of Department by {user.full_name} ({user.role.title()}) for formal approval."
    if remarks:
        action_text += f" Note: {remarks.strip()}"

    db.application_history.insert_one({
        "application_id": app_id,
        "action": "submitted_to_hod",
        "actor_id": to_object_id(user.id),
        "actor_name": user.full_name,
        "actor_role": user.role,
        "department_id": curr_dept_id,
        "department_name": app.get("current_department_name"),
        "remarks": action_text,
        "metadata": {"hod_user_id": str(dept.get("hod_user_id"))},
        "timestamp": now
    })

    # Event 5: HOD approval required -> Concerned HOD
    create_notification(
        user_id=dept["hod_user_id"],
        title=f"Approval Required: {app_id}",
        message=f"Application '{app.get('subject')}' submitted by {user.full_name} requires your approval.",
        link=f"/applications/view/{app_id}",
        category="application",
        event_type="hod_approval_required",
        resource_type="application",
        resource_id=app_id
    )

    log_audit_event(
        action="application_submitted_to_hod",
        resource_type="application",
        resource_id=app_id,
        user=user,
        previous_state=app.get("status"),
        new_state="pending_hod_approval",
        remarks="Submitted directly to HOD."
    )

    return True, f"Application {app_id} submitted to HOD for approval."

def hod_decision(app_id, hod_user, decision, remarks="", confidential_notes=""):
    """
    HOD sole decision authority: approve, reject, or return.
    - Mandatory rejection reason: Rejection requires remarks.
    - Mandatory return instructions: Return requires remarks.
    - Automatic Closure & Lock:
      * Same-department approval or destination HOD approval automatically closes application (status='closed', is_closed=True).
      * Any HOD rejection automatically closes application as rejected (status='closed', is_closed=True).
      * Intermediate approval leaves status='approved' for cross-department forwarding.
    - Notifications:
      * Event 6: HOD decision -> Dept Admin, applicant, involved users.
      * Event 7: Application returned for revision -> Responsible member & applicant.
      * Event 8: Application closed -> Applicant and relevant involved users.
    - Confidential notes: Strictly visible only to HOD of this department.
    """
    hod_user = ensure_user_obj(hod_user)
    if hod_user.role == "super_admin":
        return False, "Super Admin has read-only access and cannot make HOD approval decisions."
    if hod_user.role != "hod":
        return False, "Only an authorized Head of Department (HOD) can make formal decisions."
    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    if str(getattr(hod_user, "department_id", None)) != str(app.get("current_department_id")):
        return False, "You do not have jurisdiction over this application's current department."

    clean_decision = decision.strip().lower()
    if clean_decision not in ["approve", "reject", "return"]:
        return False, "Invalid decision. Must be 'approve', 'reject', or 'return'."

    # Enforce mandatory remarks for rejection and return
    if clean_decision == "reject" and (not remarks or not remarks.strip()):
        return False, "A rejection reason is mandatory when rejecting an application."
    if clean_decision == "return" and (not remarks or not remarks.strip()):
        return False, "Revision instructions are mandatory when returning an application."

    now = utc_now()
    curr_dept_id = app.get("current_department_id")
    orig_dept_id = app.get("origin_department_id")
    dest_dept_id = app.get("destination_department_id")

    approval_payload = {
        "approved": (clean_decision == "approve"),
        "approved_by_id": to_object_id(hod_user.id),
        "approved_by_name": hod_user.full_name,
        "decision": clean_decision,
        "remarks": remarks.strip() if remarks else "",
        "date": now
    }

    set_fields = {"updated_at": now}
    is_closed_action = False

    if clean_decision == "approve":
        # Check if this is the final department (destination department or same-dept)
        if str(curr_dept_id) == str(dest_dept_id):
            # Final Approval -> Automatically Close and Lock
            set_fields["status"] = "closed"
            set_fields["is_closed"] = True
            set_fields["final_decision"] = "approved"
            set_fields["destination_hod_approval"] = approval_payload
            if str(curr_dept_id) == str(orig_dept_id):
                set_fields["origin_hod_approval"] = approval_payload
            set_fields["closed_at"] = now
            set_fields["closed_by_id"] = to_object_id(hod_user.id)
            set_fields["closed_by_name"] = hod_user.full_name
            history_action = "closed_approved"
            desc = f"Final approval granted by HOD {hod_user.full_name}. Application is now closed and finalized."
            is_closed_action = True
        else:
            # Intermediate approval (e.g. Origin HOD approving cross-department request)
            set_fields["status"] = "approved"
            set_fields["origin_hod_approval"] = approval_payload
            history_action = "hod_approved"
            desc = f"Approved by HOD {hod_user.full_name}. Application is ready for cross-department forwarding."

    elif clean_decision == "reject":
        # Rejection by ANY HOD automatically closes and locks application
        set_fields["status"] = "closed"
        set_fields["is_closed"] = True
        set_fields["final_decision"] = "rejected"
        set_fields["rejection_reason"] = remarks.strip()
        set_fields["closed_at"] = now
        set_fields["closed_by_id"] = to_object_id(hod_user.id)
        set_fields["closed_by_name"] = hod_user.full_name
        history_action = "closed_rejected"
        desc = f"Rejected by HOD {hod_user.full_name}. Reason: {remarks.strip()}. Application is now closed."
        is_closed_action = True

    else: # return
        set_fields["status"] = "returned"
        set_fields["revision_instructions"] = remarks.strip()
        history_action = "hod_returned"
        desc = f"Returned by HOD {hod_user.full_name} for revisions. Instructions: {remarks.strip()}"

    if remarks and clean_decision == "approve":
        desc += f" Remarks: {remarks.strip()}"

    db.applications.update_one({"application_id": app_id}, {"$set": set_fields})

    # History Entry
    db.application_history.insert_one({
        "application_id": app_id,
        "action": history_action,
        "actor_id": to_object_id(hod_user.id),
        "actor_name": hod_user.full_name,
        "actor_role": "hod",
        "department_id": curr_dept_id,
        "department_name": app.get("current_department_name"),
        "remarks": desc,
        "metadata": {
            "decision": clean_decision,
            "is_closed": is_closed_action,
            "remarks": remarks.strip() if remarks else ""
        },
        "timestamp": now
    })

    # Public comment with decision remarks if provided
    if remarks and remarks.strip():
        db.application_comments.insert_one({
            "application_id": app_id,
            "user_id": to_object_id(hod_user.id),
            "user_name": hod_user.full_name,
            "user_role": "hod",
            "department_id": curr_dept_id,
            "department_name": app.get("current_department_name"),
            "comment_text": f"[{clean_decision.upper()}] {remarks.strip()}",
            "visibility": "public",
            "created_at": now
        })

    # Confidential Note: Strictly accessible only to HOD of this department
    if confidential_notes and confidential_notes.strip():
        db.application_comments.insert_one({
            "application_id": app_id,
            "user_id": to_object_id(hod_user.id),
            "user_name": hod_user.full_name,
            "user_role": "hod",
            "department_id": curr_dept_id,
            "department_name": app.get("current_department_name"),
            "comment_text": confidential_notes.strip(),
            "visibility": "confidential",
            "created_at": now
        })

    # Event 6: HOD decision -> Department Admin, applicant, and relevant involved users
    users_to_notify = set()
    if app.get("sender_id"):
        users_to_notify.add(app["sender_id"])
    if app.get("current_responsible_user_id"):
        users_to_notify.add(app["current_responsible_user_id"])
    
    curr_dept = db.departments.find_one({"_id": curr_dept_id})
    if curr_dept and curr_dept.get("admin_user_id"):
        users_to_notify.add(curr_dept["admin_user_id"])

    for u_id in users_to_notify:
        if str(u_id) != str(hod_user.id):
            create_notification(
                user_id=u_id,
                title=f"HOD Decision on {app_id}: {clean_decision.upper()}",
                message=f"HOD {hod_user.full_name} marked application '{app.get('subject')}' as {clean_decision.upper()}.",
                link=f"/applications/view/{app_id}"
            )

    # Event 7: Application returned for revision -> Responsible member & applicant
    if clean_decision == "return":
        return_recipients = [app.get("sender_id"), app.get("current_responsible_user_id")]
        for rec_id in return_recipients:
            if rec_id and str(rec_id) != str(hod_user.id):
                create_notification(
                    user_id=rec_id,
                    title=f"Application Returned for Revision: {app_id}",
                    message=f"HOD returned '{app.get('subject')}' for revision: {remarks.strip()}",
                    link=f"/applications/view/{app_id}"
                )

    # Event 8: Application completed or closed -> Applicant and relevant involved users
    if is_closed_action:
        for u_id in users_to_notify:
            create_notification(
                user_id=u_id,
                title=f"Application Closed: {app_id} ({clean_decision.upper()})",
                message=f"Application '{app.get('subject')}' has been finalized and closed with decision: {clean_decision.upper()}.",
                link=f"/applications/view/{app_id}",
                category="application",
                event_type=f"application_closed_{clean_decision}",
                resource_type="application",
                resource_id=app_id
            )

    log_audit_event(
        action=f"application_hod_{clean_decision}",
        resource_type="application",
        resource_id=app_id,
        user=hod_user,
        previous_state=app.get("status"),
        new_state=set_fields.get("status", app.get("status")),
        remarks=desc
    )

    return True, f"Application {app_id} successfully {clean_decision}ed by HOD."

def hod_return_for_revision(app_id, return_to_user_id, hod_user, instructions, confidential_notes=""):
    """
    HOD Action C: Return for Revision.
    Allows HOD to select any Faculty or Administrative Staff member from the concerned
    department (or applicant) to receive the application for correction.
    - Mandatory revision instructions required.
    - Sets status to 'returned' (remains open, is_closed=False).
    - Transfers responsibility to the selected member.
    - Records audit history, internal comments, and optional confidential notes.
    - Event 7 notifications sent to the selected member and applicant.
    """
    hod_user = ensure_user_obj(hod_user)
    if hod_user.role != "hod":
        return False, "Only an authorized Head of Department (HOD) can return an application for revision."
    if not instructions or not instructions.strip():
        return False, "Revision instructions are mandatory when returning an application."

    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    curr_dept_id = app.get("current_department_id")
    user_dept_id = getattr(hod_user, "department_id", None)
    if user_dept_id and str(user_dept_id) != str(curr_dept_id):
        return False, "You do not have jurisdiction over this application's current department."

    target_uid = to_object_id(return_to_user_id)
    if not target_uid:
        return False, "Please select an eligible member to return the application to."

    target_user = db.users.find_one({"_id": target_uid, "is_active": True})
    if not target_user:
        return False, "Selected return recipient not found or is inactive."

    now = utc_now()
    prev_responsible_id = app.get("current_responsible_user_id")
    prev_responsible_name = app.get("current_responsible_user_name")
    prev_responsible_role = app.get("current_responsible_role")

    db.applications.update_one(
        {"application_id": app_id},
        {"$set": {
            "status": "returned",
            "revision_instructions": instructions.strip(),
            "is_closed": False,
            "current_assigned_to_id": target_uid,
            "current_assigned_to_name": target_user.get("full_name"),
            "current_assigned_role": target_user.get("role"),
            "current_assigned_at": now,
            "current_responsible_user_id": target_uid,
            "current_responsible_user_name": target_user.get("full_name"),
            "current_responsible_role": target_user.get("role"),
            "previous_responsible_user_id": prev_responsible_id,
            "previous_responsible_user_name": prev_responsible_name,
            "previous_responsible_role": prev_responsible_role,
            "updated_at": now
        }}
    )

    action_text = f"Returned for revision to {target_user.get('full_name')} ({target_user.get('role').title()}) by HOD {hod_user.full_name}."
    action_text += f" Instructions: {instructions.strip()}"

    db.application_history.insert_one({
        "application_id": app_id,
        "action": "hod_returned",
        "actor_id": to_object_id(hod_user.id),
        "actor_name": hod_user.full_name,
        "actor_role": "hod",
        "department_id": curr_dept_id,
        "department_name": app.get("current_department_name"),
        "remarks": action_text,
        "metadata": {
            "returned_to_id": str(target_uid),
            "returned_to_name": target_user.get("full_name"),
            "returned_to_role": target_user.get("role"),
            "instructions": instructions.strip()
        },
        "timestamp": now
    })

    # Internal Comment with revision instructions
    db.application_comments.insert_one({
        "application_id": app_id,
        "user_id": to_object_id(hod_user.id),
        "user_name": hod_user.full_name,
        "user_role": "hod",
        "department_id": curr_dept_id,
        "department_name": app.get("current_department_name"),
        "comment_text": f"[RETURNED FOR REVISION] {instructions.strip()}",
        "visibility": "internal",
        "created_at": now
    })

    # Optional Confidential Notes
    if confidential_notes and confidential_notes.strip():
        db.application_comments.insert_one({
            "application_id": app_id,
            "user_id": to_object_id(hod_user.id),
            "user_name": hod_user.full_name,
            "user_role": "hod",
            "department_id": curr_dept_id,
            "department_name": app.get("current_department_name"),
            "comment_text": confidential_notes.strip(),
            "visibility": "confidential",
            "created_at": now
        })

    # Event 7 Notifications to returned member and applicant
    create_notification(
        user_id=target_uid,
        title=f"Application Returned for Revision: {app_id}",
        message=f"HOD {hod_user.full_name} returned '{app.get('subject')}' to you for revision. Instructions: {instructions.strip()}",
        link=f"/applications/view/{app_id}"
    )

    if app.get("sender_id") and str(app.get("sender_id")) != str(target_uid):
        create_notification(
            user_id=app["sender_id"],
            title=f"Application Returned for Revision: {app_id}",
            message=f"HOD returned your application '{app.get('subject')}' for revision: {instructions.strip()}",
            link=f"/applications/view/{app_id}"
        )

    log_audit_event(
        action="application_returned_for_revision",
        resource_type="application",
        resource_id=app_id,
        user=hod_user,
        previous_state=app.get("status"),
        new_state="returned",
        remarks=f"Returned to {target_user.get('full_name')}: {instructions.strip()}"
    )

    return True, f"Application {app_id} returned for revision to {target_user.get('full_name')}."

def hod_forward_to_next_department(app_id, next_department_id, hod_user, remarks="", confidential_notes=""):
    """
    HOD Action D: Forward to Next Department.
    HOD authorizes and initiates forwarding to the next department in a sequential workflow.
    - Approves on behalf of current department before forwarding.
    - Sets current_department_id to target department.
    - Clears current assigned/responsible members for clean receipt at next department.
    - Status set to 'forwarded'.
    - Event 4 notification sent to receiving Department Admin and receiving HOD.
    - Does NOT close the application; only final destination HOD decision closes it.
    """
    hod_user = ensure_user_obj(hod_user)
    if hod_user.role != "hod":
        return False, "Only an authorized Head of Department (HOD) can authorize cross-department forwarding."

    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    curr_dept_id = app.get("current_department_id")
    user_dept_id = getattr(hod_user, "department_id", None)
    if user_dept_id and str(user_dept_id) != str(curr_dept_id):
        return False, "You do not have jurisdiction over this application's current department."

    to_dept_oid = to_object_id(next_department_id)
    if not to_dept_oid:
        return False, "Invalid next department selected."

    if str(to_dept_oid) == str(curr_dept_id):
        return False, "Cannot forward to the same department."

    target_dept = db.departments.find_one({"_id": to_dept_oid, "is_active": True})
    if not target_dept:
        return False, "Target department not found or is inactive."

    now = utc_now()
    prev_dept_name = app.get("current_department_name")

    approval_payload = {
        "approved": True,
        "approved_by_id": to_object_id(hod_user.id),
        "approved_by_name": hod_user.full_name,
        "decision": "approve",
        "remarks": remarks.strip() if remarks else "Approved and authorized for next department.",
        "date": now
    }

    set_fields = {
        "current_department_id": to_dept_oid,
        "current_department_name": target_dept.get("name"),
        "current_assigned_to_id": None,
        "current_assigned_to_name": None,
        "current_assigned_role": None,
        "current_assigned_at": None,
        "current_responsible_user_id": None,
        "current_responsible_user_name": None,
        "current_responsible_role": None,
        "status": "forwarded",
        "updated_at": now
    }

    # Record approval for origin department if forwarding from origin
    if str(curr_dept_id) == str(app.get("origin_department_id")):
        set_fields["origin_hod_approval"] = approval_payload

    db.applications.update_one({"application_id": app_id}, {"$set": set_fields})

    action_text = f"Approved and forwarded from {prev_dept_name} to {target_dept.get('name')} by HOD {hod_user.full_name}."
    if remarks and remarks.strip():
        action_text += f" Remarks: {remarks.strip()}"

    db.application_history.insert_one({
        "application_id": app_id,
        "action": "forwarded_to_department",
        "actor_id": to_object_id(hod_user.id),
        "actor_name": hod_user.full_name,
        "actor_role": "hod",
        "department_id": to_dept_oid,
        "department_name": target_dept.get("name"),
        "remarks": action_text,
        "metadata": {
            "from_department": prev_dept_name,
            "to_department": target_dept.get("name"),
            "authorized_by": hod_user.full_name
        },
        "timestamp": now
    })

    if remarks and remarks.strip():
        db.application_comments.insert_one({
            "application_id": app_id,
            "user_id": to_object_id(hod_user.id),
            "user_name": hod_user.full_name,
            "user_role": "hod",
            "department_id": curr_dept_id,
            "department_name": prev_dept_name,
            "comment_text": f"[FORWARDED TO {target_dept.get('name').upper()}] {remarks.strip()}",
            "visibility": "public",
            "created_at": now
        })

    if confidential_notes and confidential_notes.strip():
        db.application_comments.insert_one({
            "application_id": app_id,
            "user_id": to_object_id(hod_user.id),
            "user_name": hod_user.full_name,
            "user_role": "hod",
            "department_id": curr_dept_id,
            "department_name": prev_dept_name,
            "comment_text": confidential_notes.strip(),
            "visibility": "confidential",
            "created_at": now
        })

    # Event 4: Notifies receiving Department Admin & HOD
    target_staff = list(db.users.find({
        "department_id": to_dept_oid,
        "role": {"$in": ["department_admin", "hod"]},
        "is_active": True
    }))
    for staff in target_staff:
        create_notification(
            user_id=staff["_id"],
            title=f"Incoming Forwarded Application: {app_id}",
            message=f"Application '{app.get('subject')}' forwarded to your department from {prev_dept_name} by HOD {hod_user.full_name}.",
            link=f"/applications/view/{app_id}"
        )

    # Notify applicant
    if app.get("sender_id"):
        create_notification(
            user_id=app["sender_id"],
            title=f"Application Forwarded: {app_id}",
            message=f"Your application '{app.get('subject')}' has been approved and forwarded to {target_dept.get('name')}.",
            link=f"/applications/view/{app_id}"
        )

    log_audit_event(
        action="application_forwarded_department",
        resource_type="application",
        resource_id=app_id,
        user=hod_user,
        previous_state=prev_dept_name,
        new_state=target_dept.get("name"),
        remarks=f"HOD authorized forwarding from {prev_dept_name} to {target_dept.get('name')}"
    )

    return True, f"Application {app_id} successfully approved and forwarded to {target_dept.get('name')}."

def forward_application(app_id, to_department_id, admin_user, remarks=""):
    """
    Department Admin forwards application across departments.
    MANDATORY RULES:
    - Origin HOD approval is required before cross-department forwarding!
    - Strictly sequential department routing (never parallel).
    - Clears current responsible member upon arrival at target department.
    - Event 4: Notifies receiving Department Admin & HOD.
    - Locks prevent forwarding on closed applications.
    """
    admin_user = ensure_user_obj(admin_user)
    if admin_user.role == "super_admin":
        return False, "Super Admin has read-only access and cannot perform workflow actions."
    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    # Origin HOD approval check
    origin_approval = app.get("origin_hod_approval")
    if not origin_approval or not origin_approval.get("approved"):
        return False, "Cannot forward application: Origin Department HOD approval is mandatory prior to cross-department forwarding."

    to_dept_oid = to_object_id(to_department_id)
    target_dept = db.departments.find_one({"_id": to_dept_oid})
    if not target_dept:
        return False, "Target department not found."

    now = utc_now()
    prev_dept_name = app.get("current_department_name")

    db.applications.update_one(
        {"application_id": app_id},
        {"$set": {
            "current_department_id": to_dept_oid,
            "current_department_name": target_dept.get("name"),
            "current_assigned_to_id": None,
            "current_assigned_to_name": None,
            "current_assigned_role": None,
            "current_assigned_at": None,
            "current_responsible_user_id": None,
            "current_responsible_user_name": None,
            "current_responsible_role": None,
            "status": "forwarded",
            "updated_at": now
        }}
    )

    action_text = f"Forwarded from {prev_dept_name} to {target_dept.get('name')}."
    if remarks:
        action_text += f" Remarks: {remarks.strip()}"

    db.application_history.insert_one({
        "application_id": app_id,
        "action": "forwarded_to_department",
        "actor_id": to_object_id(admin_user.id),
        "actor_name": admin_user.full_name,
        "actor_role": admin_user.role,
        "department_id": to_dept_oid,
        "department_name": target_dept.get("name"),
        "remarks": action_text,
        "metadata": {
            "from_department": prev_dept_name,
            "to_department": target_dept.get("name")
        },
        "timestamp": now
    })

    # Event 4: Application forwarded to another department -> Receiving Department Admin & HOD
    target_staff = list(db.users.find({
        "department_id": to_dept_oid,
        "role": {"$in": ["department_admin", "hod"]},
        "is_active": True
    }))
    for staff in target_staff:
        create_notification(
            user_id=staff["_id"],
            title=f"Incoming Forwarded Application: {app_id}",
            message=f"Application '{app.get('subject')}' forwarded to your department from {prev_dept_name}.",
            link=f"/applications/view/{app_id}"
        )

    return True, f"Application {app_id} successfully forwarded to {target_dept.get('name')}."

def complete_application(app_id, admin_user, remarks=""):
    """
    Department Admin marks application as 'completed' and closes it.
    """
    admin_user = ensure_user_obj(admin_user)
    if admin_user.role == "super_admin":
        return False, "Super Admin has read-only access and cannot perform workflow actions."
    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is already closed and locked."

    orig_app = app.get("origin_hod_approval", {})
    dest_app = app.get("destination_hod_approval", {})
    if not (orig_app.get("approved") or dest_app.get("approved")):
        return False, "Cannot complete application without formal HOD approval."

    now = utc_now()
    db.applications.update_one(
        {"application_id": app_id},
        {"$set": {
            "status": "closed",
            "is_closed": True,
            "final_decision": "approved",
            "closed_at": now,
            "closed_by_id": to_object_id(admin_user.id),
            "closed_by_name": admin_user.full_name,
            "updated_at": now
        }}
    )

    action_text = "Application marked as completed and closed."
    if remarks:
        action_text += f" Closing notes: {remarks.strip()}"

    db.application_history.insert_one({
        "application_id": app_id,
        "action": "completed",
        "actor_id": to_object_id(admin_user.id),
        "actor_name": admin_user.full_name,
        "actor_role": admin_user.role,
        "department_id": app.get("current_department_id"),
        "department_name": app.get("current_department_name"),
        "remarks": action_text,
        "metadata": {},
        "timestamp": now
    })

    # Event 8: Application completed or closed -> Applicant and relevant involved users
    users_to_notify = set([app.get("sender_id")])
    if app.get("current_responsible_user_id"):
        users_to_notify.add(app["current_responsible_user_id"])

    for uid in users_to_notify:
        if uid:
            create_notification(
                user_id=uid,
                title=f"Application Finalized & Closed: {app_id}",
                message=f"Your application '{app.get('subject')}' has been finalized and closed.",
                link=f"/applications/view/{app_id}"
            )

    return True, f"Application {app_id} has been finalized and closed."

def reopen_application(app_id, hod_user, reason):
    """
    Only an authorized HOD can reopen a closed application.
    Requirement 3:
    - Mandatory reason required.
    - Records who reopened it, timestamp, and stores permanently in history and internal comments.
    - Returns application to 'under_processing' stage with is_closed=False.
    - Preserves all previous decisions and audit history.
    - Event 9: Notifies relevant involved users.
    """
    hod_user = ensure_user_obj(hod_user)
    if hod_user.role != "hod":
        return False, "Only an authorized Head of Department (HOD) can reopen a closed application."
    if not reason or not reason.strip():
        return False, "A mandatory reason is required to reopen a closed application."

    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if not app.get("is_closed") and app.get("status") != "closed":
        return False, "This application is not closed."

    user_dept_id = str(hod_user.department_id) if hasattr(hod_user, "department_id") and hod_user.department_id else None
    app_depts = [
        str(app.get("current_department_id")),
        str(app.get("destination_department_id")),
        str(app.get("origin_department_id"))
    ]
    if user_dept_id not in app_depts:
        return False, "You do not have jurisdiction to reopen this application."

    now = utc_now()
    db.applications.update_one(
        {"application_id": app_id},
        {"$set": {
            "is_closed": False,
            "status": "under_processing",
            "reopened_at": now,
            "reopened_by_id": to_object_id(hod_user.id),
            "reopened_by_name": hod_user.full_name,
            "reopen_reason": reason.strip(),
            "updated_at": now
        }}
    )

    action_text = f"Application reopened by HOD {hod_user.full_name}. Reason: {reason.strip()}"
    db.application_history.insert_one({
        "application_id": app_id,
        "action": "reopened",
        "actor_id": to_object_id(hod_user.id),
        "actor_name": hod_user.full_name,
        "actor_role": "hod",
        "department_id": to_object_id(user_dept_id),
        "department_name": app.get("current_department_name"),
        "remarks": action_text,
        "metadata": {
            "reason": reason.strip(),
            "previous_status": "closed",
            "new_status": "under_processing"
        },
        "timestamp": now
    })

    # Internal Comment recording reopen justification permanently
    db.application_comments.insert_one({
        "application_id": app_id,
        "user_id": to_object_id(hod_user.id),
        "user_name": hod_user.full_name,
        "user_role": "hod",
        "department_id": to_object_id(user_dept_id),
        "department_name": app.get("current_department_name"),
        "comment_text": f"[REOPENED BY HOD] Reason: {reason.strip()}",
        "visibility": "internal",
        "created_at": now
    })

    # Event 9: Application reopened -> Relevant involved users
    involved_users = set()
    if app.get("sender_id"):
        involved_users.add(app["sender_id"])
    if app.get("current_responsible_user_id"):
        involved_users.add(app["current_responsible_user_id"])
    if app.get("previous_responsible_user_id"):
        involved_users.add(app["previous_responsible_user_id"])
    
    dept = db.departments.find_one({"_id": app.get("current_department_id")})
    if dept and dept.get("admin_user_id"):
        involved_users.add(dept["admin_user_id"])

    for u_id in involved_users:
        if str(u_id) != str(hod_user.id):
            create_notification(
                user_id=u_id,
                title=f"Application Reopened: {app_id}",
                message=f"HOD {hod_user.full_name} has reopened application '{app.get('subject')}'. Reason: {reason.strip()}",
                link=f"/applications/view/{app_id}"
            )

    log_audit_event(
        action="application_reopened",
        resource_type="application",
        resource_id=app_id,
        user=hod_user,
        previous_state="closed",
        new_state="under_processing",
        remarks=reason.strip()
    )

    return True, f"Application {app_id} successfully reopened."

def add_comment(app_id, user, comment_text, visibility="public"):
    """
    Adds a comment to an application.
    Locks prevent commenting on closed applications.
    Enforces visibility access rules:
    - public: visible to applicant & processing users
    - internal: visible to department members
    - confidential: ONLY HOD of that department (and super admin) can create and view
    """
    user = ensure_user_obj(user)
    if user.role == "super_admin":
        return False, "Super Admin has read-only monitoring access and cannot add comments."
    if not comment_text or not comment_text.strip():
        return False, "Comment text cannot be empty."

    db = get_db()
    app = db.applications.find_one({"application_id": app_id})
    if not app:
        return False, "Application not found."

    if app.get("is_closed") or app.get("status") == "closed":
        return False, "This application is closed and locked in read-only mode."

    clean_vis = visibility.strip().lower()
    if clean_vis not in ["public", "internal", "confidential"]:
        return False, "Invalid visibility level."

    if clean_vis == "confidential" and user.role != "hod":
        return False, "Only Head of Department is permitted to record confidential comments."

    dept_oid = to_object_id(getattr(user, "department_id", None)) or app.get("current_department_id")
    dept = db.departments.find_one({"_id": dept_oid}) if dept_oid else None
    dept_name = dept.get("name") if dept else app.get("current_department_name")

    now = utc_now()
    doc = {
        "application_id": app_id,
        "user_id": to_object_id(user.id),
        "user_name": user.full_name,
        "user_role": user.role,
        "department_id": dept_oid,
        "department_name": dept_name,
        "comment_text": comment_text.strip(),
        "visibility": clean_vis,
        "created_at": now
    }
    db.application_comments.insert_one(doc)
    return True, "Comment posted successfully."

def get_visible_comments(app_id, user):
    """
    Backend privacy enforcement for comments:
    - Super Admin: sees all non-confidential comments (public + internal across all departments).
    - HOD: sees public, internal (for their department), and confidential (for their department).
    - Other users (Dept Admin, Faculty, Staff):
        - sees 'public'
        - sees 'internal' ONLY if user.department_id matches comment.department_id
        - NEVER sees 'confidential' comments
    - Students:
        - sees ONLY 'public' comments
    """
    user = ensure_user_obj(user)
    db = get_db()
    raw_comments = list(db.application_comments.find({"application_id": app_id}).sort("created_at", 1))

    user_dept_id = str(user.department_id) if hasattr(user, "department_id") and user.department_id else None
    is_super = (user.role == "super_admin")
    is_hod = (user.role == "hod")

    filtered = []
    for c in raw_comments:
        vis = c.get("visibility", "public")
        c_dept_id = str(c.get("department_id")) if c.get("department_id") else None

        if vis == "confidential":
            # Strictly only the HOD of that department can view confidential notes. Never expose to Super Admin or others.
            if is_hod and user_dept_id and user_dept_id == c_dept_id:
                filtered.append(c)
        elif is_super:
            # Super Admin can view all non-confidential comments across departments
            filtered.append(c)
        elif vis == "public":
            filtered.append(c)
        elif vis == "internal":
            # Department staff/faculty/admins can view internal notes for their department; students cannot
            if user_dept_id and user_dept_id == c_dept_id and user.role != "student":
                filtered.append(c)

    return filtered

def get_application_timeline(app_id, page=None, page_size=None):
    """
    Fetches the chronological audit history of an application.
    Supports optional pagination when page/page_size are supplied.
    """
    db = get_db()
    query = {"application_id": app_id}
    if page is not None and page_size is not None:
        from services.pagination_service import paginate_cursor
        return paginate_cursor(db.application_history, query, [("timestamp", 1)], page=page, page_size=page_size)
    return list(db.application_history.find(query).sort("timestamp", 1))

