"""
Global Search Service for University File Management and Tracking System.
Provides strictly role-authorized, MongoDB-side searching across:
1. Applications (FTR-YYYY-XXXXX, subject, applicant, status, department)
2. Students (name, registration number, email, department, program)
3. Faculty (name, designation, email, department)
4. Administrative Staff (name, designation, email, department)
5. Official Notifications (NOT-YYYY-XXXXX, subject, department)
6. Official News & Announcements (NEWS-YYYY-XXXXX, title, category, department)

All authorization checks are enforced on the backend.
"""

from flask import has_request_context, url_for
from database import get_db, to_object_id
from services.security_utils import escape_regex
from services.official_notification_service import build_official_notification_visibility_query
from services.news_service import build_news_feed_query


def _user_ctx(user):
    if isinstance(user, dict):
        return (
            user.get("role", "student"),
            to_object_id(user.get("_id") or user.get("id")),
            to_object_id(user.get("department_id"))
        )
    return (
        getattr(user, "role", "student"),
        to_object_id(getattr(user, "id", None)),
        to_object_id(getattr(user, "department_id", None))
    )


def can_user_view_member_profile(viewer, target_user_doc):
    """
    Independently enforces backend authorization for viewing a member's profile page.
    Returns: (allowed: bool, include_contact_phone: bool, error_reason: str or None)
    """
    if not viewer or not target_user_doc:
        return False, False, "Member record not found."

    role, viewer_id, viewer_dept_id = _user_ctx(viewer)
    target_id = to_object_id(target_user_doc.get("_id"))
    target_dept_id = to_object_id(target_user_doc.get("department_id"))
    target_role = target_user_doc.get("role", "")
    target_cat = target_user_doc.get("member_category", "")

    # Never expose Super Admin profile to lower roles
    if target_role == "super_admin" and role != "super_admin":
        return False, False, "You are not authorized to view this account."

    if role == "super_admin":
        return True, True, None

    if role in ("hod", "department_admin"):
        if viewer_dept_id and target_dept_id and str(viewer_dept_id) == str(target_dept_id):
            return True, True, None
        return False, False, "You can only view profiles of members belonging to your own department."

    if role in ("faculty", "staff"):
        if str(viewer_id) == str(target_id):
            return True, True, None
        if viewer_dept_id and target_dept_id and str(viewer_dept_id) == str(target_dept_id):
            # Peer academic/staff directory view: do not expose personal phone numbers
            return True, False, None
        return False, False, "You can only view profiles within your own department."

    if role == "student":
        if str(viewer_id) == str(target_id):
            return True, True, None
        # Students cannot inspect other students' profiles or restricted info
        if target_role == "student" or target_cat == "Student":
            return False, False, "Students are not permitted to view other students' profiles."
        # Permitted to view directory info of Faculty & Staff in their own department
        if viewer_dept_id and target_dept_id and str(viewer_dept_id) == str(target_dept_id):
            return True, False, None
        return False, False, "You are not authorized to view members outside your department."

    return False, False, "Access denied."


def perform_global_search(query_str, user, limit_per_section=10):
    """
    Executes a role-filtered global search across all 6 system entities in MongoDB.
    """
    empty_payload = {
        "applications": [],
        "students": [],
        "faculty": [],
        "staff": [],
        "official_notifications": [],
        "official_news": [],
        "total_count": 0,
        "query": ""
    }
    if not query_str or not query_str.strip():
        return empty_payload

    clean_query = query_str.strip()
    escaped = escape_regex(clean_query)
    if not escaped:
        empty_payload["query"] = clean_query
        return empty_payload

    regex = {"$regex": escaped, "$options": "i"}
    db = get_db()
    results = {
        "applications": [],
        "students": [],
        "faculty": [],
        "staff": [],
        "official_notifications": [],
        "official_news": [],
        "total_count": 0,
        "query": clean_query
    }

    user_role, user_id, user_dept_id = _user_ctx(user)

    # Cache department names once to eliminate N+1 queries
    dept_cache = {str(d["_id"]): d.get("name", "N/A") for d in db.departments.find({}, {"name": 1})}

    # =========================================================================
    # 1. SEARCH APPLICATIONS
    # =========================================================================
    app_base_query = {
        "$or": [
            {"application_id": regex},
            {"subject": regex},
            {"sender_name": regex},
            {"status": regex},
            {"origin_department_name": regex},
            {"destination_department_name": regex},
            {"current_department_name": regex}
        ]
    }

    if user_role == "super_admin":
        app_perm_filter = {}
    elif user_role == "student":
        app_perm_filter = {"sender_id": user_id}
    elif user_role in ("faculty", "staff"):
        conditions = [
            {"sender_id": user_id},
            {"current_assigned_to_id": user_id},
            {"current_responsible_user_id": user_id}
        ]
        if user_dept_id:
            conditions.extend([
                {"origin_department_id": user_dept_id},
                {"destination_department_id": user_dept_id},
                {"current_department_id": user_dept_id}
            ])
        app_perm_filter = {"$or": conditions}
    elif user_role in ("department_admin", "hod"):
        conditions = [{"sender_id": user_id}]
        if user_dept_id:
            conditions.extend([
                {"origin_department_id": user_dept_id},
                {"destination_department_id": user_dept_id},
                {"current_department_id": user_dept_id}
            ])
        app_perm_filter = {"$or": conditions}
    else:
        app_perm_filter = {"sender_id": user_id}

    app_final_query = {"$and": [app_base_query, app_perm_filter]} if app_perm_filter else app_base_query
    matched_apps = list(
        db.applications.find(
            app_final_query,
            {
                "application_id": 1, "subject": 1, "sender_name": 1, "sender_role": 1,
                "current_department_name": 1, "status": 1, "is_closed": 1,
                "current_responsible_user_name": 1, "current_assigned_to_name": 1
            }
        ).sort("created_at", -1).limit(limit_per_section)
    )
    for a in matched_apps:
        app_link = url_for("applications.view", app_id=a.get("application_id")) if has_request_context() else f"/applications/view/{a.get('application_id')}"
        results["applications"].append({
            "application_id": a.get("application_id"),
            "subject": a.get("subject"),
            "applicant": a.get("sender_name"),
            "applicant_role": a.get("sender_role"),
            "current_department": a.get("current_department_name"),
            "status": a.get("status"),
            "is_closed": a.get("is_closed", False),
            "current_responsible": a.get("current_responsible_user_name") or a.get("current_assigned_to_name") or "Unassigned",
            "link": app_link
        })

    # =========================================================================
    # 2. SEARCH STUDENTS
    # =========================================================================
    # Find matching student records scoped appropriately
    stu_sub_query = {
        "$or": [
            {"registration_number": regex},
            {"full_name": regex},
            {"email": regex},
            {"program": regex}
        ]
    }
    if user_role == "student":
        stu_sub_query["user_id"] = user_id
    elif user_role != "super_admin" and user_dept_id:
        stu_sub_query["department_id"] = user_dept_id

    stu_matches = list(db.students.find(stu_sub_query, {"user_id": 1}).limit(limit_per_section * 2))
    stu_user_ids = [s["user_id"] for s in stu_matches if s.get("user_id")]

    matching_dept_ids = [to_object_id(did) for did, dname in dept_cache.items() if clean_query.lower() in dname.lower() and to_object_id(did)]

    stu_or = [
        {"full_name": regex},
        {"username": regex},
        {"email": regex},
        {"department_name": regex},
        {"_id": {"$in": stu_user_ids}}
    ]
    if matching_dept_ids:
        stu_or.append({"department_id": {"$in": matching_dept_ids}})

    student_base_query = {
        "member_category": "Student",
        "is_active": True,
        "$or": stu_or
    }

    if user_role == "super_admin":
        student_perm_filter = {}
    elif user_role in ("hod", "department_admin", "faculty", "staff"):
        student_perm_filter = {"department_id": user_dept_id} if user_dept_id else {"_id": None}
    elif user_role == "student":
        # Students can only view/search their own student record
        student_perm_filter = {"_id": user_id}
    else:
        student_perm_filter = {"_id": user_id}

    student_final_query = {"$and": [student_base_query, student_perm_filter]} if student_perm_filter else student_base_query
    matched_students = list(
        db.users.find(
            student_final_query,
            {"password_hash": 0}
        ).sort("full_name", 1).limit(limit_per_section)
    )

    if matched_students:
        matched_uids = [s["_id"] for s in matched_students]
        stu_rec_map = {
            str(sr["user_id"]): sr
            for sr in db.students.find({"user_id": {"$in": matched_uids}})
            if sr.get("user_id")
        }
        for s in matched_students:
            sid_str = str(s["_id"])
            stu_rec = stu_rec_map.get(sid_str, {})
            dept_id_key = str(s.get("department_id"))
            if user_role == "student" and str(user_id) == sid_str:
                profile_link = url_for("student.profile") if has_request_context() else "/student/profile"
            else:
                profile_link = url_for("applications.member_profile", user_id=sid_str) if has_request_context() else f"/applications/member/{sid_str}"
            results["students"].append({
                "id": sid_str,
                "name": s.get("full_name"),
                "registration_number": stu_rec.get("registration_number") or s.get("registration_number", "N/A"),
                "department": s.get("department_name") or dept_cache.get(dept_id_key, "N/A"),
                "program": stu_rec.get("program") or stu_rec.get("degree_program") or s.get("designation", "Student"),
                "batch": stu_rec.get("academic_semester") or stu_rec.get("batch") or s.get("batch", "N/A"),
                "email": s.get("email"),
                "link": profile_link
            })

    # =========================================================================
    # 3. SEARCH FACULTY (Academic Staff)
    # =========================================================================
    fac_or = [
        {"full_name": regex},
        {"username": regex},
        {"email": regex},
        {"designation": regex},
        {"department_name": regex}
    ]
    if matching_dept_ids:
        fac_or.append({"department_id": {"$in": matching_dept_ids}})

    faculty_base_query = {
        "member_category": "Academic Staff",
        "is_active": True,
        "$or": fac_or
    }

    if user_role == "super_admin":
        fac_perm_filter = {}
    elif user_dept_id:
        fac_perm_filter = {"department_id": user_dept_id}
    else:
        fac_perm_filter = {"_id": user_id}

    fac_final_query = {"$and": [faculty_base_query, fac_perm_filter]} if fac_perm_filter else faculty_base_query
    matched_faculty = list(
        db.users.find(fac_final_query, {"password_hash": 0}).sort("full_name", 1).limit(limit_per_section)
    )
    for f in matched_faculty:
        fid_str = str(f["_id"])
        fac_link = url_for("applications.member_profile", user_id=fid_str) if has_request_context() else f"/applications/member/{fid_str}"
        results["faculty"].append({
            "id": fid_str,
            "name": f.get("full_name"),
            "designation": f.get("designation", "Faculty"),
            "department": f.get("department_name") or dept_cache.get(str(f.get("department_id")), "N/A"),
            "email": f.get("email"),
            "link": fac_link
        })

    # =========================================================================
    # 4. SEARCH ADMINISTRATIVE STAFF
    # =========================================================================
    staff_or = [
        {"full_name": regex},
        {"username": regex},
        {"email": regex},
        {"designation": regex},
        {"department_name": regex}
    ]
    if matching_dept_ids:
        staff_or.append({"department_id": {"$in": matching_dept_ids}})

    staff_base_query = {
        "member_category": "Administrative Staff",
        "is_active": True,
        "$or": staff_or
    }

    if user_role == "super_admin":
        staff_perm_filter = {}
    elif user_dept_id:
        staff_perm_filter = {"department_id": user_dept_id}
    else:
        staff_perm_filter = {"_id": user_id}

    staff_final_query = {"$and": [staff_base_query, staff_perm_filter]} if staff_perm_filter else staff_base_query
    matched_staff = list(
        db.users.find(staff_final_query, {"password_hash": 0}).sort("full_name", 1).limit(limit_per_section)
    )
    for st in matched_staff:
        stid_str = str(st["_id"])
        staff_link = url_for("applications.member_profile", user_id=stid_str) if has_request_context() else f"/applications/member/{stid_str}"
        results["staff"].append({
            "id": stid_str,
            "name": st.get("full_name"),
            "designation": st.get("designation", "Staff"),
            "department": st.get("department_name") or dept_cache.get(str(st.get("department_id")), "N/A"),
            "email": st.get("email"),
            "link": staff_link
        })

    # =========================================================================
    # 5. SEARCH OFFICIAL NOTIFICATIONS (PDF Documents)
    # =========================================================================
    notif_vis_query = build_official_notification_visibility_query(user, db=db, include_archived=False)
    notif_match_query = {
        "$or": [
            {"notification_id": regex},
            {"subject": regex},
            {"department_name": regex},
            {"target_department_names": regex}
        ]
    }
    notif_final_query = {"$and": [notif_vis_query, notif_match_query]}
    matched_official_notifs = list(
        db.official_notifications.find(notif_final_query).sort("upload_date", -1).limit(limit_per_section)
    )
    for on in matched_official_notifs:
        dept_label = "All Departments" if on.get("scope") == "university" else (
            ", ".join(on.get("target_department_names") or []) or on.get("department_name") or "Department"
        )
        on_link = url_for("official_notifications.view", notification_id=on.get("notification_id")) if has_request_context() else f"/official-notifications/view/{on.get('notification_id')}"
        results["official_notifications"].append({
            "notification_id": on.get("notification_id"),
            "subject": on.get("subject"),
            "scope": on.get("scope"),
            "department": dept_label,
            "uploaded_by": on.get("uploaded_by_name"),
            "upload_date": on.get("upload_date").strftime("%d-%b-%Y") if on.get("upload_date") else "",
            "link": on_link
        })

    # =========================================================================
    # 6. SEARCH OFFICIAL NEWS & ANNOUNCEMENTS
    # =========================================================================
    news_final_query = build_news_feed_query(user, view_mode="active", search=clean_query)
    matched_news = list(
        db.news.find(
            news_final_query,
            {
                "news_id": 1, "title": 1, "category": 1, "news_type": 1,
                "target_scope": 1, "department_name": 1, "target_department_names": 1,
                "priority": 1, "publish_date": 1
            }
        ).sort([("is_pinned", -1), ("publish_date", -1)]).limit(limit_per_section)
    )
    for nw in matched_news:
        if nw.get("target_scope") == "entire_university":
            nw_dept = "Entire University"
        elif nw.get("target_department_names"):
            nw_dept = ", ".join(nw.get("target_department_names"))
        else:
            nw_dept = nw.get("department_name") or "Department"

        nw_link = url_for("news.view", news_id=nw.get("news_id")) if has_request_context() else f"/news/view/{nw.get('news_id')}"
        results["official_news"].append({
            "news_id": nw.get("news_id"),
            "title": nw.get("title"),
            "category": nw.get("category"),
            "department": nw_dept,
            "priority": nw.get("priority", "Normal"),
            "publish_date": nw.get("publish_date").strftime("%d-%b-%Y") if nw.get("publish_date") else "",
            "link": nw_link
        })

    results["total_count"] = (
        len(results["applications"]) +
        len(results["students"]) +
        len(results["faculty"]) +
        len(results["staff"]) +
        len(results["official_notifications"]) +
        len(results["official_news"])
    )

    return results
