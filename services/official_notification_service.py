"""
Official Notifications Service (Formal PDF Circulars & Notices).
Distinct from Official News & Announcements and Personal Notifications.

Implements:
- Unique sequential ID generation (NOT-YYYY-XXXXX)
- Strict role & HOD-delegated authorization checks
- PDF-only storage & metadata management
- Department / Selected Departments / University-wide visibility enforcement
- Server-side paginated listing with search, scope, department, and date filters
- Archiving (no destructive deletion of official documents)
- Immutable audit logging
"""

from datetime import datetime, timezone, timedelta
from pymongo import ReturnDocument, ASCENDING, DESCENDING
from config import Config
from database import get_db, to_object_id
from services.pagination_service import paginate_cursor, DEFAULT_PAGE_SIZE
from services.security_utils import escape_regex
from services.audit_service import log_audit_event


OFFICIAL_NOTIFICATION_SCOPES = ["university", "selected_departments", "department"]
OFFICIAL_NOTIFICATION_STATUSES = ["published", "archived"]


def utc_now():
    return datetime.now(timezone.utc)


def _user_ctx(user):
    if isinstance(user, dict):
        return (
            to_object_id(user.get("_id") or user.get("id")),
            user.get("role", "student"),
            to_object_id(user.get("department_id")),
            user.get("full_name", "User")
        )
    return (
        to_object_id(getattr(user, "id", None)),
        getattr(user, "role", "student"),
        to_object_id(getattr(user, "department_id", None)),
        getattr(user, "full_name", "User")
    )


def _generate_official_notification_id(db=None):
    if db is None:
        db = get_db()
    year = utc_now().year
    counter = db.counters.find_one_and_update(
        {"_id": f"official_notif_id_{year}"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER
    )
    seq = counter.get("seq", 1)
    return f"NOT-{year}-{seq:05d}"


def can_user_create_official_notification(user, db=None):
    """
    Determines whether the authenticated user can create & publish Official Notifications:
    - Super Admin: Always allowed (university-wide or selected departments)
    - HOD: Always allowed (own department only)
    - Department Admin: Allowed ONLY if prior HOD permission is active on their department
    - Faculty / Staff / Student: Never allowed
    """
    if not user:
        return False, "Authentication required."
    if db is None:
        db = get_db()

    uid, role, dept_id, _ = _user_ctx(user)
    if role == "super_admin":
        return True, None
    if role in ("faculty", "staff", "student"):
        return False, "Only Super Admin, HODs, or HOD-authorized Department Admins can create Official Notifications."

    if not dept_id:
        return False, "Your account is not associated with a department."
    dept = db.departments.find_one({"_id": dept_id, "is_active": True})
    if not dept:
        return False, "Your department is not active."

    if role == "hod":
        return True, None

    if role == "department_admin":
        if str(dept.get("admin_user_id")) != str(uid):
            return False, "You are not the active Department Admin for this department."
        if not dept.get("dept_admin_can_publish_official_notifications", False):
            return False, "Permission required: Your HOD must first authorize the Department Admin to publish Official Notifications."
        return True, None

    return False, "Unauthorized role."


def can_user_manage_official_notification(user, notif_doc, db=None):
    """
    Determines whether the user can edit or archive/restore a specific Official Notification:
    - Super Admin: manages university-wide, selected_departments, or records they uploaded
    - HOD: manages notifications belonging to their own department (scope == 'department')
    - Authorized Department Admin: manages departmental notifications of their own department
    """
    if not user or not notif_doc:
        return False
    if db is None:
        db = get_db()

    uid, role, dept_id, _ = _user_ctx(user)
    scope = notif_doc.get("scope")
    notif_dept_id = notif_doc.get("department_id")

    if role == "super_admin":
        if scope in ("university", "selected_departments") or str(notif_doc.get("uploaded_by_id")) == str(uid):
            return True
        return False

    if role == "hod" and dept_id and scope == "department":
        return str(notif_dept_id) == str(dept_id)

    if role == "department_admin" and dept_id and scope == "department":
        ok_create, _ = can_user_create_official_notification(user, db=db)
        return ok_create and str(notif_dept_id) == str(dept_id)

    return False


def build_official_notification_visibility_query(user, db=None, include_archived=False):
    """
    Builds strict MongoDB query filtering Official Notifications visible to `user`.
    - Active ('published') visibility:
      * University-wide -> visible to all authenticated roles
      * Selected departments -> visible to users in target_department_ids (and Super Admin)
      * Department -> visible strictly to users in that department_id
    - Archived visibility (only when include_archived=True):
      * Restricted strictly to managers of those notifications
    """
    uid, role, dept_id, _ = _user_ctx(user)
    if db is None:
        db = get_db()

    if include_archived:
        if role == "super_admin":
            return {
                "status": "archived",
                "$or": [
                    {"scope": {"$in": ["university", "selected_departments"]}},
                    {"uploaded_by_id": uid}
                ]
            }
        if role == "hod" and dept_id:
            return {"status": "archived", "scope": "department", "department_id": dept_id}
        if role == "department_admin" and dept_id:
            ok_create, _ = can_user_create_official_notification(user, db=db)
            if ok_create:
                return {"status": "archived", "scope": "department", "department_id": dept_id}
        return {"_id": None}  # empty match

    # Active published visibility
    if role == "super_admin":
        # Super Admin sees university-wide, selected-departments, and any they uploaded
        return {
            "status": "published",
            "$or": [
                {"scope": "university"},
                {"scope": "selected_departments"},
                {"uploaded_by_id": uid}
            ]
        }

    if not dept_id:
        return {"status": "published", "scope": "university"}

    return {
        "status": "published",
        "$or": [
            {"scope": "university"},
            {"scope": "selected_departments", "target_department_ids": dept_id},
            {"scope": "department", "department_id": dept_id}
        ]
    }


def can_user_view_official_notification(user, notif_doc, db=None):
    """Object-level backend check before viewing, streaming, printing, or downloading PDF."""
    if not user or not notif_doc:
        return False
    if db is None:
        db = get_db()

    if notif_doc.get("status") == "archived":
        return can_user_manage_official_notification(user, notif_doc, db=db)

    if notif_doc.get("status") != "published":
        return False

    uid, role, dept_id, _ = _user_ctx(user)
    scope = notif_doc.get("scope")

    if scope == "university":
        return True

    if scope == "selected_departments":
        if role == "super_admin":
            return True
        if not dept_id:
            return False
        target_ids = [str(tid) for tid in (notif_doc.get("target_department_ids") or [])]
        return str(dept_id) in target_ids

    if scope == "department":
        if str(notif_doc.get("uploaded_by_id")) == str(uid):
            return True
        if not dept_id:
            return False
        return str(notif_doc.get("department_id")) == str(dept_id)

    return False


def create_official_notification(
    publisher_user,
    subject,
    pdf_meta,
    requested_scope="department",
    target_department_ids=None
):
    """
    Validates permissions, resolves scope/departments on backend, and creates
    a new Official Notification record in `db.official_notifications`.
    """
    db = get_db()
    ok_perm, err_perm = can_user_create_official_notification(publisher_user, db=db)
    if not ok_perm:
        return False, None, err_perm

    clean_subject = " ".join((subject or "").strip().split())
    if not clean_subject or len(clean_subject) < 3:
        return False, None, "Notification subject must be at least 3 characters."
    if len(clean_subject) > 250:
        return False, None, "Notification subject must not exceed 250 characters."
    if not pdf_meta or not pdf_meta.get("filename"):
        return False, None, "A valid PDF notification file is required."

    uid, role, user_dept_id, user_name = _user_ctx(publisher_user)
    now = utc_now()

    if role == "super_admin":
        clean_scope = (requested_scope or "university").strip()
        if clean_scope == "university":
            scope = "university"
            dept_id = None
            dept_name = "University-Wide"
            target_oids = []
            target_names = ["All Departments"]
        elif clean_scope == "selected_departments":
            oids = []
            for raw_id in (target_department_ids or []):
                oid = to_object_id(raw_id)
                if oid and oid not in oids:
                    oids.append(oid)
            if not oids:
                return False, None, "Please select at least one target department."
            depts = list(db.departments.find({"_id": {"$in": oids}, "is_active": True}))
            if not depts:
                return False, None, "Selected target department(s) not found or inactive."
            scope = "selected_departments"
            dept_id = None
            dept_name = ", ".join(d["name"] for d in depts)
            target_oids = [d["_id"] for d in depts]
            target_names = [d["name"] for d in depts]
        else:
            return False, None, "Super Admin notifications must target University-wide or Selected Departments."
    else:
        # HOD or authorized Department Admin: strictly locked to their own department
        if requested_scope == "university":
            return False, None, "Only Super Admin can publish university-wide official notifications."
        dept = db.departments.find_one({"_id": user_dept_id, "is_active": True})
        if not dept:
            return False, None, "Publishing department not found or inactive."
        scope = "department"
        dept_id = dept["_id"]
        dept_name = dept["name"]
        target_oids = [dept["_id"]]
        target_names = [dept["name"]]

    notif_id = _generate_official_notification_id(db)
    doc = {
        "notification_id": notif_id,
        "subject": clean_subject,
        "pdf_file": pdf_meta,
        "uploaded_by_id": uid,
        "uploaded_by_name": user_name,
        "publisher_role": role,
        "department_id": dept_id,
        "department_name": dept_name,
        "scope": scope,
        "target_department_ids": target_oids,
        "target_department_names": target_names,
        "upload_date": now,
        "publish_date": now,
        "updated_at": now,
        "status": "published"
    }

    res = db.official_notifications.insert_one(doc)
    doc["_id"] = res.inserted_id

    log_audit_event(
        action="official_notification_published",
        resource_type="official_notification",
        resource_id=notif_id,
        user=publisher_user,
        department_id=dept_id,
        department_name=dept_name,
        new_state=f"published ({scope})",
        remarks=f"Published Official Notification: {clean_subject}"
    )
    return True, doc, None


def edit_official_notification(
    notif_id,
    actor_user,
    subject,
    requested_scope=None,
    target_department_ids=None,
    new_pdf_meta=None
):
    """
    Edits metadata (and optionally replaces PDF if a new valid PDF was uploaded;
    otherwise preserves existing uploaded PDF metadata untouched).
    """
    db = get_db()
    clean_id = (notif_id or "").strip().upper()
    notif = db.official_notifications.find_one({"notification_id": clean_id})
    if not notif:
        return False, None, "Official Notification not found."

    if not can_user_manage_official_notification(actor_user, notif, db=db):
        log_audit_event(
            action="unauthorized_official_notification_edit",
            resource_type="official_notification",
            resource_id=clean_id,
            user=actor_user,
            new_state="blocked",
            remarks="Unauthorized attempt to edit Official Notification."
        )
        return False, None, "You are not authorized to edit this Official Notification."

    clean_subject = " ".join((subject or "").strip().split())
    if not clean_subject or len(clean_subject) < 3:
        return False, None, "Notification subject must be at least 3 characters."
    if len(clean_subject) > 250:
        return False, None, "Notification subject must not exceed 250 characters."

    _, role, _, _ = _user_ctx(actor_user)
    now = utc_now()
    updates = {
        "subject": clean_subject,
        "updated_at": now
    }

    # Only update PDF file if a replacement valid PDF was explicitly supplied
    if new_pdf_meta and new_pdf_meta.get("filename"):
        updates["pdf_file"] = new_pdf_meta

    # Super Admin may adjust scope between university / selected_departments
    if role == "super_admin" and requested_scope:
        if requested_scope == "university":
            updates["scope"] = "university"
            updates["department_id"] = None
            updates["department_name"] = "University-Wide"
            updates["target_department_ids"] = []
            updates["target_department_names"] = ["All Departments"]
        elif requested_scope == "selected_departments":
            oids = []
            for raw_id in (target_department_ids or []):
                oid = to_object_id(raw_id)
                if oid and oid not in oids:
                    oids.append(oid)
            if not oids:
                return False, None, "Please select at least one target department."
            depts = list(db.departments.find({"_id": {"$in": oids}, "is_active": True}))
            if not depts:
                return False, None, "Selected target department(s) not found."
            updates["scope"] = "selected_departments"
            updates["department_id"] = None
            updates["department_name"] = ", ".join(d["name"] for d in depts)
            updates["target_department_ids"] = [d["_id"] for d in depts]
            updates["target_department_names"] = [d["name"] for d in depts]

    db.official_notifications.update_one({"_id": notif["_id"]}, {"$set": updates})
    updated = db.official_notifications.find_one({"_id": notif["_id"]})

    log_audit_event(
        action="official_notification_edited",
        resource_type="official_notification",
        resource_id=clean_id,
        user=actor_user,
        department_id=updated.get("department_id"),
        department_name=updated.get("department_name"),
        previous_state=notif.get("subject"),
        new_state=clean_subject,
        remarks=f"Updated Official Notification metadata{' and PDF file' if new_pdf_meta else ' (existing PDF preserved)'}."
    )
    return True, updated, None


def archive_official_notification(notif_id, actor_user, target_status="archived"):
    """Archives or restores an Official Notification without deleting its record."""
    if target_status not in ("published", "archived"):
        return False, "Invalid target status."

    db = get_db()
    clean_id = (notif_id or "").strip().upper()
    notif = db.official_notifications.find_one({"notification_id": clean_id})
    if not notif:
        return False, "Official Notification not found."

    if not can_user_manage_official_notification(actor_user, notif, db=db):
        log_audit_event(
            action="unauthorized_official_notification_status",
            resource_type="official_notification",
            resource_id=clean_id,
            user=actor_user,
            new_state="blocked",
            remarks=f"Unauthorized attempt to change Official Notification status to {target_status}."
        )
        return False, "You are not authorized to change this Official Notification's status."

    prev_status = notif.get("status", "published")
    if prev_status == target_status:
        return True, f"Notification is already {target_status}."

    now = utc_now()
    db.official_notifications.update_one(
        {"_id": notif["_id"]},
        {"$set": {"status": target_status, "updated_at": now}}
    )
    log_audit_event(
        action="official_notification_archived" if target_status == "archived" else "official_notification_restored",
        resource_type="official_notification",
        resource_id=clean_id,
        user=actor_user,
        department_id=notif.get("department_id"),
        department_name=notif.get("department_name"),
        previous_state=prev_status,
        new_state=target_status,
        remarks=f"Changed Official Notification status to {target_status}."
    )
    return True, f"Official Notification {clean_id} has been {'archived' if target_status == 'archived' else 'restored'}."


def list_official_notifications_paginated(
    user,
    view_mode="active",
    search="",
    scope_filter="",
    department_filter="",
    date_from="",
    date_to="",
    page=1,
    page_size=DEFAULT_PAGE_SIZE
):
    """
    Lists Official Notifications visible to `user` using MongoDB server-side filtering & pagination.
    """
    db = get_db()
    include_archived = view_mode == "archived"
    vis_query = build_official_notification_visibility_query(user, db=db, include_archived=include_archived)
    and_conds = [vis_query]

    if scope_filter and scope_filter in OFFICIAL_NOTIFICATION_SCOPES:
        and_conds.append({"scope": scope_filter})

    # Department filter: only meaningful for users allowed to query cross-dept/university scope
    if department_filter:
        dept_oid = to_object_id(department_filter)
        if dept_oid:
            and_conds.append({
                "$or": [
                    {"department_id": dept_oid},
                    {"target_department_ids": dept_oid}
                ]
            })

    if date_from:
        try:
            dt_from = datetime.strptime(date_from.strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc)
            and_conds.append({"upload_date": {"$gte": dt_from}})
        except ValueError:
            pass

    if date_to:
        try:
            dt_to = datetime.strptime(date_to.strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
            and_conds.append({"upload_date": {"$lt": dt_to}})
        except ValueError:
            pass

    if search and search.strip():
        esc = escape_regex(search.strip())
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            and_conds.append({
                "$or": [
                    {"notification_id": regex},
                    {"subject": regex},
                    {"department_name": regex},
                    {"target_department_names": regex},
                    {"uploaded_by_name": regex}
                ]
            })

    final_query = {"$and": and_conds} if len(and_conds) > 1 else and_conds[0]
    items, pagination_meta = paginate_cursor(
        db.official_notifications,
        final_query,
        sort_spec=[("upload_date", DESCENDING), ("_id", DESCENDING)],
        page=page,
        page_size=page_size
    )
    return items, pagination_meta


def count_visible_official_notifications(user, db=None):
    """Returns count of published Official Notifications visible to `user` for dashboard KPIs."""
    if db is None:
        db = get_db()
    query = build_official_notification_visibility_query(user, db=db, include_archived=False)
    return db.official_notifications.count_documents(query)


def get_dashboard_official_comms(user, db=None, limit=4):
    """
    Returns real MongoDB counts & recent items for Official Notifications and Official News
    scoped strictly to `user` for role dashboards (zero code duplication).
    """
    if db is None:
        db = get_db()
    from services.news_service import count_visible_news
    notif_query = build_official_notification_visibility_query(user, db=db, include_archived=False)
    official_notif_count = db.official_notifications.count_documents(notif_query)
    recent_official_notifs = list(
        db.official_notifications.find(notif_query).sort("upload_date", DESCENDING).limit(limit)
    )
    official_news_count = count_visible_news(user, db=db)
    return {
        "official_notif_count": official_notif_count,
        "official_news_count": official_news_count,
        "recent_official_notifs": recent_official_notifs
    }
