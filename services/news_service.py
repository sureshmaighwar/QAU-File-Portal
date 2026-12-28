"""
Official News & Announcements Service.
Implements the complete University-wide and Department-level Official News module:
- Sequential News ID generation (NEWS-YYYY-XXXXX)
- Strict role-based creation, direct publishing vs HOD approval workflow
- Target department scoping (Entire University, Own Department, Selected Departments)
- Target audience & designation filtering enforced strictly on MongoDB backend queries
- Faculty / Staff submission -> HOD review (Approve & Publish, Reject, Request Changes) -> Resubmission
- Automatic expiry handling (moves to Archive cleanly without deletion)
- Pinning, archiving, controlled editing, HTML XSS sanitization, and history/audit logging
- Scoped news notifications sent strictly to eligible target recipients
"""

from datetime import datetime, timezone
from pymongo import ReturnDocument, ASCENDING, DESCENDING
from database import get_db, to_object_id
from services.security_utils import sanitize_html, escape_regex
from services.pagination_service import paginate_cursor, DEFAULT_PAGE_SIZE
from services.notification_service import create_notification
from services.audit_service import log_audit_event

NEWS_CATEGORIES = [
    "General Announcement",
    "Examination",
    "Admissions",
    "Academic Notice",
    "Events",
    "Holidays",
    "Faculty Notice",
    "Student Notice",
    "Administrative Notice",
    "Workshops and Seminars",
    "Other"
]

NEWS_PRIORITIES = ["Normal", "Important", "Urgent"]

NEWS_AUDIENCE_OPTIONS = [
    "All Department Members",
    "Student",
    "Academic Staff",
    "Administrative Staff"
]

NEWS_STATUSES = [
    "draft",
    "pending_approval",
    "changes_requested",
    "published",
    "rejected",
    "archived"
]


def utc_now():
    return datetime.now(timezone.utc)


def _ensure_user(u):
    if isinstance(u, dict):
        from auth import User
        return User(u)
    return u


def _generate_news_id(db=None):
    if db is None:
        db = get_db()
    year = datetime.now(timezone.utc).year
    counter = db.counters.find_one_and_update(
        {"_id": f"news_id_{year}"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER
    )
    seq = counter.get("seq", 1)
    return f"NEWS-{year}-{seq:05d}"


def _dept_admin_cross_dept_allowed(user, db):
    """Checks if a Department Admin has explicit cross-department publishing authorization."""
    uid = to_object_id(getattr(user, "id", None))
    if not uid:
        return False
    u_doc = db.users.find_one({"_id": uid}, {"allow_cross_dept_news": 1})
    return bool(u_doc and u_doc.get("allow_cross_dept_news"))


def _resolve_target_scope_and_depts(user, requested_scope, requested_dept_ids, news_type, db):
    """
    Validates and normalizes news_type, target_scope, and target_department_ids
    against the publisher's actual backend permissions.
    Returns: (ok, news_type, scope, dept_oids, dept_names, err)
    """
    role = getattr(user, "role", "student")
    user_dept_id = to_object_id(getattr(user, "department_id", None))

    if role == "student":
        return False, None, None, [], [], "Students cannot publish or create official news."

    # Normalize scope
    scope = (requested_scope or "").strip()
    if role == "super_admin":
        clean_type = "university" if news_type == "university" else "department"
        if scope not in ("entire_university", "selected_departments", "own_department"):
            scope = "entire_university" if clean_type == "university" else "selected_departments"
        if scope == "entire_university":
            return True, "university", "entire_university", [], ["Entire University"], None
        # Selected departments
        oids = [to_object_id(d) for d in (requested_dept_ids or []) if to_object_id(d)]
        if not oids:
            return False, None, None, [], [], "Please select at least one target department."
        depts = list(db.departments.find({"_id": {"$in": oids}, "is_active": True}))
        if not depts:
            return False, None, None, [], [], "Selected target department(s) not found or inactive."
        return True, clean_type, "selected_departments", [d["_id"] for d in depts], [d["name"] for d in depts], None

    # Non-super-admin roles must have a department
    if not user_dept_id:
        return False, None, None, [], [], "Your account is not associated with a department."
    own_dept = db.departments.find_one({"_id": user_dept_id})
    if not own_dept:
        return False, None, None, [], [], "Publishing department not found."

    if role == "hod":
        # HOD publishes department news (own dept or multiple selected depts)
        if scope == "entire_university":
            return False, None, None, [], [], "Only Super Admin can publish announcements to the Entire University scope."
        if scope == "selected_departments":
            oids = [to_object_id(d) for d in (requested_dept_ids or []) if to_object_id(d)]
            if not oids:
                oids = [user_dept_id]
            depts = list(db.departments.find({"_id": {"$in": oids}, "is_active": True}))
            if not depts:
                return False, None, None, [], [], "Selected target department(s) not found."
            return True, "department", "selected_departments", [d["_id"] for d in depts], [d["name"] for d in depts], None
        # Default own department
        return True, "department", "own_department", [own_dept["_id"]], [own_dept["name"]], None

    if role == "department_admin":
        if scope == "entire_university":
            return False, None, None, [], [], "Department Admin cannot publish university-wide news."
        if scope == "selected_departments":
            oids = [to_object_id(d) for d in (requested_dept_ids or []) if to_object_id(d)]
            other_depts = [oid for oid in oids if str(oid) != str(user_dept_id)]
            if other_depts and not _dept_admin_cross_dept_allowed(user, db):
                return False, None, None, [], [], "Cross-department news publishing requires authorization from HOD or Super Admin."
            depts = list(db.departments.find({"_id": {"$in": oids or [user_dept_id]}, "is_active": True}))
            if not depts:
                return False, None, None, [], [], "Target department not found."
            eff_scope = "selected_departments" if len(depts) > 1 or other_depts else "own_department"
            return True, "department", eff_scope, [d["_id"] for d in depts], [d["name"] for d in depts], None
        return True, "department", "own_department", [own_dept["_id"]], [own_dept["name"]], None

    # Faculty & Staff: request intended departments; HOD will review & approve
    if scope == "entire_university":
        return False, None, None, [], [], "Faculty and Staff cannot request university-wide scope; only department scopes are permitted."
    if scope == "selected_departments":
        oids = [to_object_id(d) for d in (requested_dept_ids or []) if to_object_id(d)]
        if not oids:
            oids = [user_dept_id]
        depts = list(db.departments.find({"_id": {"$in": oids}, "is_active": True}))
        if not depts:
            return False, None, None, [], [], "Selected target department(s) not found."
        return True, "department", "selected_departments", [d["_id"] for d in depts], [d["name"] for d in depts], None

    return True, "department", "own_department", [own_dept["_id"]], [own_dept["name"]], None


def _normalize_audiences(target_audiences, target_designations):
    """Normalizes audience categories and designations cleanly."""
    clean_aud = []
    for a in (target_audiences or []):
        if a in NEWS_AUDIENCE_OPTIONS and a not in clean_aud:
            clean_aud.append(a)
    if not clean_aud:
        clean_aud = ["All Department Members"]

    clean_desigs = []
    for d in (target_designations or []):
        d_str = str(d).strip()
        if d_str and d_str not in clean_desigs:
            clean_desigs.append(d_str)
    return clean_aud, clean_desigs


def can_user_view_news(news_doc, user):
    """
    Object-level backend authorization verifying whether `user` can view `news_doc`.
    Enforces:
    - Super Admin can view all news across the university.
    - Publisher/creator can always view their own news regardless of status.
    - Same-department HOD and Dept Admin can view all department news & submissions.
    - Unapproved/draft/rejected/changes_requested news cannot be viewed by unauthorized users.
    - Published/Archived news requires matching target department AND target audience/designation.
    """
    if not news_doc:
        return False
    user = _ensure_user(user)
    role = getattr(user, "role", "student")
    uid = to_object_id(getattr(user, "id", None))
    user_dept_id = to_object_id(getattr(user, "department_id", None))

    if role == "super_admin":
        return True

    if uid and str(news_doc.get("publisher_id")) == str(uid):
        return True

    # HOD and Dept Admin can view submissions/news belonging to their publishing department
    if role in ("hod", "department_admin") and user_dept_id:
        if str(news_doc.get("department_id")) == str(user_dept_id):
            return True

    # For all other users (and cross-dept viewers), item must be published (or archived/expired for archive)
    status = news_doc.get("status")
    if status not in ("published", "archived"):
        return False

    # Not yet published in the future
    now = utc_now()
    pub_dt = news_doc.get("publish_date")
    if pub_dt:
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        if pub_dt > now:
            return False

    # Check Department targeting
    scope = news_doc.get("target_scope", "own_department")
    target_depts = [str(d) for d in (news_doc.get("target_department_ids") or [])]
    if scope != "entire_university":
        if not user_dept_id or str(user_dept_id) not in target_depts:
            return False

    # Check Audience targeting
    audiences = news_doc.get("target_audiences") or ["All Department Members"]
    if "All Department Members" in audiences:
        return True

    user_cat = getattr(user, "member_category", "") or ""
    if not user_cat:
        if role == "student":
            user_cat = "Student"
        elif role in ("faculty", "hod"):
            user_cat = "Academic Staff"
        elif role in ("staff", "department_admin"):
            user_cat = "Administrative Staff"

    # HOD is Academic Staff; Dept Admin is Administrative Staff
    if user_cat not in audiences:
        return False

    # Optional Designation narrowing
    target_desigs = news_doc.get("target_designations") or []
    if target_desigs:
        user_desig = (getattr(user, "designation", "") or "").strip().lower()
        if not any(user_desig == td.strip().lower() for td in target_desigs):
            return False

    return True


def can_user_edit_news(news_doc, user):
    """Verifies whether `user` is authorized to edit `news_doc`."""
    if not news_doc or not user:
        return False
    user = _ensure_user(user)
    role = getattr(user, "role", "student")
    uid = str(getattr(user, "id", ""))
    user_dept_id = str(getattr(user, "department_id", ""))

    if role == "super_admin":
        return True
    if role == "student":
        return False
    if role == "hod":
        return str(news_doc.get("department_id")) == user_dept_id
    if role == "department_admin":
        return str(news_doc.get("department_id")) == user_dept_id and (
            str(news_doc.get("publisher_id")) == uid or news_doc.get("publisher_role") in ("department_admin", "staff", "faculty")
        )
    # Faculty & Staff can edit their own draft or changes_requested (or own published triggering re-approval)
    if str(news_doc.get("publisher_id")) == uid:
        return news_doc.get("status") in ("draft", "changes_requested", "published")
    return False


def build_news_feed_query(user, view_mode="active", category_filter="", dept_filter="", audience_filter="", status_filter="", search="", news_type_filter=""):
    """
    Constructs a strict MongoDB query enforcing department & audience visibility on the backend.
    view_mode:
      - 'active': currently active & non-expired published news visible to user
      - 'archive': archived OR expired news visible to user
      - 'my_submissions': user's own created/submitted items (all statuses)
      - 'pending_approvals': HOD queue for pending_approval items in their department
      - 'manage': management view for Super Admin / HOD / Dept Admin
    """
    user = _ensure_user(user)
    role = getattr(user, "role", "student")
    uid = to_object_id(getattr(user, "id", None))
    user_dept_id = to_object_id(getattr(user, "department_id", None))
    now = utc_now()

    conditions = []

    if view_mode == "my_submissions":
        conditions.append({"publisher_id": uid})
    elif view_mode == "pending_approvals":
        if role == "super_admin":
            conditions.append({"status": "pending_approval"})
        elif role == "hod" and user_dept_id:
            conditions.append({"department_id": user_dept_id, "status": "pending_approval"})
        else:
            conditions.append({"_id": None})  # Empty for unauthorized roles
    elif view_mode == "manage":
        if role == "super_admin":
            pass  # Full access
        elif role in ("hod", "department_admin") and user_dept_id:
            conditions.append({"$or": [{"department_id": user_dept_id}, {"publisher_id": uid}]})
        else:
            conditions.append({"publisher_id": uid})
    else:
        # Active or Archive public/department feed -> enforce strict audience & department matching
        if view_mode == "archive":
            conditions.append({
                "$or": [
                    {"status": "archived"},
                    {"status": "published", "expiry_date": {"$ne": None, "$lte": now}}
                ]
            })
        else:
            # Active feed: published, publish_date <= now, not expired
            conditions.append({"status": "published"})
            conditions.append({"$or": [{"publish_date": None}, {"publish_date": {"$lte": now}}]})
            conditions.append({"$or": [{"expiry_date": None}, {"expiry_date": {"$gt": now}}]})

        if role != "super_admin":
            # Department visibility
            dept_conds = [{"target_scope": "entire_university"}]
            if user_dept_id:
                dept_conds.append({"target_department_ids": user_dept_id})
            conditions.append({"$or": dept_conds})

            # Audience visibility
            user_cat = getattr(user, "member_category", "") or ""
            if not user_cat:
                if role == "student":
                    user_cat = "Student"
                elif role in ("faculty", "hod"):
                    user_cat = "Academic Staff"
                elif role in ("staff", "department_admin"):
                    user_cat = "Administrative Staff"

            user_desig = (getattr(user, "designation", "") or "").strip()
            aud_branch = {
                "$and": [
                    {"target_audiences": user_cat},
                    {
                        "$or": [
                            {"target_designations": {"$exists": False}},
                            {"target_designations": {"$size": 0}},
                            {"target_designations": user_desig}
                        ]
                    }
                ]
            }
            conditions.append({
                "$or": [
                    {"target_audiences": "All Department Members"},
                    aud_branch
                ]
            })

    # Interactive search & filter criteria
    if category_filter:
        conditions.append({"category": category_filter})
    if news_type_filter in ("university", "department"):
        conditions.append({"news_type": news_type_filter})
    if dept_filter:
        doid = to_object_id(dept_filter)
        if doid:
            conditions.append({
                "$or": [
                    {"department_id": doid},
                    {"target_department_ids": doid},
                    {"target_scope": "entire_university"}
                ]
            })
    if audience_filter:
        conditions.append({"target_audiences": audience_filter})
    if status_filter and status_filter in NEWS_STATUSES:
        conditions.append({"status": status_filter})
    if search:
        esc = escape_regex(search)
        if esc:
            regex = {"$regex": esc, "$options": "i"}
            conditions.append({
                "$or": [
                    {"news_id": regex},
                    {"title": regex},
                    {"summary": regex},
                    {"description": regex},
                    {"category": regex},
                    {"department_name": regex},
                    {"target_department_names": regex},
                    {"publisher_name": regex}
                ]
            })

    if not conditions:
        return {}
    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}


def _find_eligible_recipients(news_doc, exclude_user_id=None):
    """
    Finds all active MongoDB users who belong to the target departments and target audiences/designations
    of a published news item. Strictly filters on backend so non-eligible users never get notified.
    """
    db = get_db()
    query = {"is_active": True}

    scope = news_doc.get("target_scope", "own_department")
    target_dept_ids = news_doc.get("target_department_ids") or []
    if scope != "entire_university":
        if not target_dept_ids:
            return []
        query["department_id"] = {"$in": target_dept_ids}

    audiences = news_doc.get("target_audiences") or ["All Department Members"]
    if "All Department Members" not in audiences:
        query["member_category"] = {"$in": audiences}
        target_desigs = news_doc.get("target_designations") or []
        if target_desigs:
            query["designation"] = {"$in": target_desigs}

    if exclude_user_id:
        ex_oid = to_object_id(exclude_user_id)
        if ex_oid:
            query["_id"] = {"$ne": ex_oid}

    return list(db.users.find(query, {"_id": 1, "role": 1, "member_category": 1, "designation": 1, "department_id": 1}))


def _notify_eligible_audience(news_doc, exclude_user_id=None):
    """Dispatches deduplicated news notifications exclusively to authorized recipients."""
    recipients = _find_eligible_recipients(news_doc, exclude_user_id=exclude_user_id)
    priority = news_doc.get("priority", "Normal")
    news_id = news_doc.get("news_id")
    prefix = f"[{priority.upper()}] " if priority in ("Important", "Urgent") else ""
    title = f"{prefix}Official News: {news_doc.get('title')}"
    summary_msg = news_doc.get("summary") or f"New {news_doc.get('category')} published by {news_doc.get('publisher_name')}."

    for r in recipients:
        create_notification(
            user_id=r["_id"],
            title=title[:140],
            message=summary_msg[:220],
            link=f"/news/view/{news_id}",
            category="news",
            event_type="news_published",
            resource_type="news",
            resource_id=news_id,
            priority=priority
        )


def create_news(
    publisher_user,
    title,
    category,
    description,
    summary="",
    news_type="department",
    target_scope="own_department",
    target_department_ids=None,
    target_audiences=None,
    target_designations=None,
    priority="Normal",
    is_pinned=False,
    publish_date=None,
    expiry_date=None,
    featured_image=None,
    attachments=None,
    submit_action="publish"
):
    """
    Creates an Official News record in MongoDB following strict role permissions:
    - Super Admin / HOD / Dept Admin can direct publish (`status='published'`) or save draft (`status='draft'`).
    - Faculty / Staff can ONLY save draft (`status='draft'`) or submit for HOD approval (`status='pending_approval'`).
    Returns: (success: bool, news_doc or None, error_message or None)
    """
    publisher_user = _ensure_user(publisher_user)
    role = getattr(publisher_user, "role", "student")
    if role == "student":
        return False, None, "Students are not permitted to create or publish Official News."

    clean_title = (title or "").strip()
    if len(clean_title) < 3 or len(clean_title) > 200:
        return False, None, "News title must be between 3 and 200 characters."

    if category not in NEWS_CATEGORIES:
        return False, None, "Please select a valid news category."

    clean_desc = sanitize_html(description)
    if not clean_desc or len(clean_desc.strip()) < 5:
        return False, None, "News description is required."

    clean_summary = (summary or "").strip()[:400]
    clean_priority = priority if priority in NEWS_PRIORITIES else "Normal"

    db = get_db()
    ok_scope, eff_type, eff_scope, dept_oids, dept_names, scope_err = _resolve_target_scope_and_depts(
        publisher_user, target_scope, target_department_ids, news_type, db
    )
    if not ok_scope:
        return False, None, scope_err

    clean_aud, clean_desigs = _normalize_audiences(target_audiences, target_designations)

    now = utc_now()
    pub_dt = publish_date or now
    if pub_dt.tzinfo is None:
        pub_dt = pub_dt.replace(tzinfo=timezone.utc)

    exp_dt = expiry_date
    if exp_dt:
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if exp_dt <= pub_dt:
            return False, None, "Expiry date must be later than the publish date."

    # Enforce publishing permissions strictly on backend
    can_direct_publish = role in ("super_admin", "hod", "department_admin")
    action_clean = (submit_action or "").strip().lower()

    if can_direct_publish:
        if action_clean == "draft":
            initial_status = "draft"
        else:
            initial_status = "published"
    else:
        # Faculty / Staff cannot publish directly
        if action_clean == "publish":
            return False, None, "Faculty and Administrative Staff cannot directly publish news; submissions require HOD approval."
        if action_clean == "submit":
            initial_status = "pending_approval"
        else:
            initial_status = "draft"

    pub_dept_oid = to_object_id(getattr(publisher_user, "department_id", None))
    pub_dept_doc = db.departments.find_one({"_id": pub_dept_oid}) if pub_dept_oid else None
    pub_dept_name = pub_dept_doc.get("name") if pub_dept_doc else "University Administration"

    news_id = _generate_news_id(db)
    uid = to_object_id(publisher_user.id)

    doc = {
        "news_id": news_id,
        "title": clean_title,
        "category": category,
        "summary": clean_summary,
        "description": clean_desc,
        "news_type": eff_type,
        "publisher_id": uid,
        "publisher_name": publisher_user.full_name,
        "publisher_role": role,
        "publisher_designation": getattr(publisher_user, "designation", role.title()),
        "department_id": pub_dept_oid,
        "department_name": pub_dept_name,
        "target_scope": eff_scope,
        "target_department_ids": dept_oids,
        "target_department_names": dept_names,
        "target_audiences": clean_aud,
        "target_designations": clean_desigs,
        "featured_image": featured_image,
        "attachments": attachments or [],
        "priority": clean_priority,
        "is_pinned": bool(is_pinned) if can_direct_publish else False,
        "status": initial_status,
        "publish_date": pub_dt,
        "expiry_date": exp_dt,
        "approved_by_id": uid if initial_status == "published" else None,
        "approved_by_name": publisher_user.full_name if initial_status == "published" else None,
        "approved_at": now if initial_status == "published" else None,
        "rejection_reason": None,
        "revision_instructions": None,
        "archived_at": None,
        "archived_by_id": None,
        "archived_by_name": None,
        "created_at": now,
        "updated_at": now
    }

    db.news.insert_one(doc)

    # Record history
    hist_action = "published" if initial_status == "published" else ("submitted_for_approval" if initial_status == "pending_approval" else "draft_created")
    db.news_history.insert_one({
        "news_id": news_id,
        "action": hist_action,
        "actor_id": uid,
        "actor_name": publisher_user.full_name,
        "actor_role": role,
        "previous_status": None,
        "new_status": initial_status,
        "remarks": f"News '{clean_title}' ({initial_status.replace('_', ' ')})",
        "metadata": {
            "target_scope": eff_scope,
            "target_departments": dept_names,
            "target_audiences": clean_aud,
            "target_designations": clean_desigs
        },
        "timestamp": now
    })

    # Audit log
    log_audit_event(
        action=f"news_{hist_action}",
        resource_type="news",
        resource_id=news_id,
        user=publisher_user,
        new_state=initial_status,
        remarks=clean_title
    )

    # Notifications
    if initial_status == "pending_approval":
        if pub_dept_doc and pub_dept_doc.get("hod_user_id"):
            create_notification(
                user_id=pub_dept_doc["hod_user_id"],
                title=f"News Approval Required: {news_id}",
                message=f"{publisher_user.full_name} submitted '{clean_title}' for your approval.",
                link=f"/news/view/{news_id}",
                category="news",
                event_type="news_submitted",
                resource_type="news",
                resource_id=news_id,
                priority=clean_priority
            )
    elif initial_status == "published":
        _notify_eligible_audience(doc, exclude_user_id=uid)

    return True, doc, None


def edit_news(
    news_id,
    editor_user,
    title,
    category,
    description,
    summary="",
    target_scope="own_department",
    target_department_ids=None,
    target_audiences=None,
    target_designations=None,
    priority="Normal",
    is_pinned=False,
    publish_date=None,
    expiry_date=None,
    new_featured_image=None,
    new_attachments=None,
    submit_action="save"
):
    """
    Edits an existing Official News item with strict permission & re-approval enforcement:
    - Enforces `can_user_edit_news`.
    - Material changes or Faculty/Staff edits on published/changes_requested items require HOD re-approval.
    """
    editor_user = _ensure_user(editor_user)
    db = get_db()
    news_doc = db.news.find_one({"news_id": news_id})
    if not news_doc:
        return False, "News item not found."

    if not can_user_edit_news(news_doc, editor_user):
        return False, "You are not authorized to edit this news item."

    clean_title = (title or "").strip()
    if len(clean_title) < 3 or len(clean_title) > 200:
        return False, "News title must be between 3 and 200 characters."
    if category not in NEWS_CATEGORIES:
        return False, "Please select a valid news category."
    clean_desc = sanitize_html(description)
    if not clean_desc or len(clean_desc.strip()) < 5:
        return False, "News description is required."

    clean_summary = (summary or "").strip()[:400]
    clean_priority = priority if priority in NEWS_PRIORITIES else "Normal"

    ok_scope, eff_type, eff_scope, dept_oids, dept_names, scope_err = _resolve_target_scope_and_depts(
        editor_user, target_scope, target_department_ids, news_doc.get("news_type", "department"), db
    )
    if not ok_scope:
        return False, scope_err

    clean_aud, clean_desigs = _normalize_audiences(target_audiences, target_designations)
    role = getattr(editor_user, "role", "student")
    now = utc_now()
    pub_dt = publish_date or news_doc.get("publish_date") or now
    if pub_dt.tzinfo is None:
        pub_dt = pub_dt.replace(tzinfo=timezone.utc)

    exp_dt = expiry_date
    if exp_dt:
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if exp_dt <= pub_dt:
            return False, "Expiry date must be later than the publish date."

    prev_status = news_doc.get("status")
    audience_changed = (
        eff_scope != news_doc.get("target_scope") or
        [str(x) for x in dept_oids] != [str(x) for x in (news_doc.get("target_department_ids") or [])] or
        clean_aud != (news_doc.get("target_audiences") or []) or
        clean_desigs != (news_doc.get("target_designations") or [])
    )

    can_direct_publish = role in ("super_admin", "hod", "department_admin")
    action_clean = (submit_action or "").strip().lower()

    if can_direct_publish:
        if action_clean == "publish":
            new_status = "published"
        elif action_clean == "draft":
            new_status = "draft"
        else:
            new_status = prev_status
    else:
        # Faculty / Staff editing: cannot self-publish
        if action_clean == "submit" or prev_status in ("published", "changes_requested", "pending_approval"):
            new_status = "pending_approval"
        else:
            new_status = "draft"

    existing_attachments = list(news_doc.get("attachments") or [])
    if new_attachments:
        existing_attachments.extend(new_attachments)

    update_fields = {
        "title": clean_title,
        "category": category,
        "summary": clean_summary,
        "description": clean_desc,
        "news_type": eff_type,
        "target_scope": eff_scope,
        "target_department_ids": dept_oids,
        "target_department_names": dept_names,
        "target_audiences": clean_aud,
        "target_designations": clean_desigs,
        "priority": clean_priority,
        "status": new_status,
        "publish_date": pub_dt,
        "expiry_date": exp_dt,
        "attachments": existing_attachments,
        "updated_at": now
    }
    if can_direct_publish:
        update_fields["is_pinned"] = bool(is_pinned)
    if new_featured_image is not None:
        update_fields["featured_image"] = new_featured_image

    if new_status == "published" and prev_status != "published":
        update_fields["approved_by_id"] = to_object_id(editor_user.id)
        update_fields["approved_by_name"] = editor_user.full_name
        update_fields["approved_at"] = now

    db.news.update_one({"news_id": news_id}, {"$set": update_fields})
    updated_doc = db.news.find_one({"news_id": news_id})

    remarks = "News updated."
    if audience_changed:
        remarks += f" Audience updated to {', '.join(clean_aud)} ({', '.join(dept_names)})."
    if new_status == "pending_approval" and prev_status != "pending_approval":
        remarks += " Submitted for HOD approval."

    db.news_history.insert_one({
        "news_id": news_id,
        "action": "edited",
        "actor_id": to_object_id(editor_user.id),
        "actor_name": editor_user.full_name,
        "actor_role": role,
        "previous_status": prev_status,
        "new_status": new_status,
        "remarks": remarks,
        "metadata": {
            "audience_changed": audience_changed,
            "target_departments": dept_names,
            "target_audiences": clean_aud
        },
        "timestamp": now
    })

    log_audit_event(
        action="news_audience_changed" if audience_changed else "news_edited",
        resource_type="news",
        resource_id=news_id,
        user=editor_user,
        previous_state=prev_status,
        new_state=new_status,
        remarks=remarks
    )

    if new_status == "pending_approval":
        dept_doc = db.departments.find_one({"_id": news_doc.get("department_id")})
        if dept_doc and dept_doc.get("hod_user_id"):
            create_notification(
                user_id=dept_doc["hod_user_id"],
                title=f"News Approval Required: {news_id}",
                message=f"{editor_user.full_name} submitted/updated '{clean_title}' for your approval.",
                link=f"/news/view/{news_id}",
                category="news",
                event_type="news_submitted",
                resource_type="news",
                resource_id=news_id,
                priority=clean_priority
            )
    elif new_status == "published" and (prev_status != "published" or audience_changed):
        _notify_eligible_audience(updated_doc, exclude_user_id=editor_user.id)

    return True, f"News '{clean_title}' updated successfully."


def submit_news_for_approval(news_id, user):
    """Faculty or Staff submits a draft / changes_requested news item to their HOD."""
    user = _ensure_user(user)
    db = get_db()
    news_doc = db.news.find_one({"news_id": news_id})
    if not news_doc:
        return False, "News record not found."

    if str(news_doc.get("publisher_id")) != str(user.id) and user.role != "super_admin":
        return False, "Only the news creator can submit this draft for approval."

    if news_doc.get("status") not in ("draft", "changes_requested"):
        return False, f"Cannot submit a news item currently in '{news_doc.get('status')}' status."

    dept_doc = db.departments.find_one({"_id": news_doc.get("department_id")})
    if not dept_doc or not dept_doc.get("hod_user_id"):
        return False, "No active HOD is currently assigned to your department."

    now = utc_now()
    prev_status = news_doc.get("status")
    db.news.update_one(
        {"news_id": news_id},
        {"$set": {"status": "pending_approval", "updated_at": now}}
    )

    db.news_history.insert_one({
        "news_id": news_id,
        "action": "submitted_for_approval",
        "actor_id": to_object_id(user.id),
        "actor_name": user.full_name,
        "actor_role": user.role,
        "previous_status": prev_status,
        "new_status": "pending_approval",
        "remarks": "Submitted to Head of Department for review and publication approval.",
        "metadata": {},
        "timestamp": now
    })

    create_notification(
        user_id=dept_doc["hod_user_id"],
        title=f"News Approval Required: {news_id}",
        message=f"{user.full_name} submitted '{news_doc.get('title')}' for HOD approval.",
        link=f"/news/view/{news_id}",
        category="news",
        event_type="news_submitted",
        resource_type="news",
        resource_id=news_id,
        priority=news_doc.get("priority", "Normal")
    )

    log_audit_event(
        action="news_submitted",
        resource_type="news",
        resource_id=news_id,
        user=user,
        previous_state=prev_status,
        new_state="pending_approval",
        remarks=news_doc.get("title", "")
    )
    return True, f"News submission '{news_doc.get('title')}' sent to HOD for approval."


def hod_review_news(
    news_id,
    hod_user,
    decision,
    remarks="",
    adjusted_scope=None,
    adjusted_dept_ids=None,
    adjusted_audiences=None,
    adjusted_designations=None
):
    """
    HOD reviews a Faculty/Staff news submission:
    - approve: Approve & Publish (optionally adjusting target departments & audience first)
    - reject: Reject with mandatory reason
    - request_changes: Request changes with mandatory instructions
    Strictly prevents non-HODs, cross-department HODs, or self-approval by creators.
    """
    hod_user = _ensure_user(hod_user)
    if hod_user.role not in ("hod", "super_admin"):
        return False, "Only the concerned Head of Department (HOD) can approve, reject, or request changes for news submissions."

    db = get_db()
    news_doc = db.news.find_one({"news_id": news_id})
    if not news_doc:
        return False, "News submission not found."

    # Prevent creator from self-approving if they are Faculty/Staff (and enforce dept boundary for HOD)
    if str(news_doc.get("publisher_id")) == str(hod_user.id) and hod_user.role in ("faculty", "staff"):
        return False, "Creators cannot approve their own news submissions."

    if hod_user.role == "hod" and str(getattr(hod_user, "department_id", None)) != str(news_doc.get("department_id")):
        return False, "You can only review news submissions belonging to your own department."

    clean_dec = (decision or "").strip().lower()
    if clean_dec not in ("approve", "reject", "request_changes"):
        return False, "Invalid review decision. Must be 'approve', 'reject', or 'request_changes'."

    clean_remarks = (remarks or "").strip()
    if clean_dec == "reject" and not clean_remarks:
        return False, "A mandatory rejection reason is required when rejecting a news submission."
    if clean_dec == "request_changes" and not clean_remarks:
        return False, "Mandatory change instructions are required when requesting revisions."

    now = utc_now()
    prev_status = news_doc.get("status")
    set_fields = {"updated_at": now}

    if clean_dec == "approve":
        # Allow HOD to adjust audience / target departments prior to approval
        if adjusted_scope is not None or adjusted_dept_ids is not None:
            ok_s, _, eff_scope, dept_oids, dept_names, err_s = _resolve_target_scope_and_depts(
                hod_user,
                adjusted_scope or news_doc.get("target_scope"),
                adjusted_dept_ids if adjusted_dept_ids is not None else news_doc.get("target_department_ids"),
                news_doc.get("news_type", "department"),
                db
            )
            if not ok_s:
                return False, err_s
            set_fields["target_scope"] = eff_scope
            set_fields["target_department_ids"] = dept_oids
            set_fields["target_department_names"] = dept_names

        if adjusted_audiences is not None or adjusted_designations is not None:
            clean_aud, clean_desigs = _normalize_audiences(
                adjusted_audiences if adjusted_audiences is not None else news_doc.get("target_audiences"),
                adjusted_designations if adjusted_designations is not None else news_doc.get("target_designations")
            )
            set_fields["target_audiences"] = clean_aud
            set_fields["target_designations"] = clean_desigs

        set_fields["status"] = "published"
        set_fields["approved_by_id"] = to_object_id(hod_user.id)
        set_fields["approved_by_name"] = hod_user.full_name
        set_fields["approved_at"] = now
        set_fields["rejection_reason"] = None
        set_fields["revision_instructions"] = None
        existing_pub = news_doc.get("publish_date")
        if not existing_pub:
            set_fields["publish_date"] = now
        else:
            if existing_pub.tzinfo is None:
                existing_pub = existing_pub.replace(tzinfo=timezone.utc)
            if existing_pub > now:
                set_fields["publish_date"] = now
        hist_action = "approved_and_published"
        new_status = "published"
        desc = f"Approved and published by {hod_user.full_name}."
        if clean_remarks:
            desc += f" Remarks: {clean_remarks}"

    elif clean_dec == "reject":
        set_fields["status"] = "rejected"
        set_fields["rejection_reason"] = clean_remarks
        hist_action = "rejected"
        new_status = "rejected"
        desc = f"Rejected by {hod_user.full_name}. Reason: {clean_remarks}"

    else:  # request_changes
        set_fields["status"] = "changes_requested"
        set_fields["revision_instructions"] = clean_remarks
        hist_action = "changes_requested"
        new_status = "changes_requested"
        desc = f"Changes requested by {hod_user.full_name}. Instructions: {clean_remarks}"

    db.news.update_one({"news_id": news_id}, {"$set": set_fields})
    updated_doc = db.news.find_one({"news_id": news_id})

    db.news_history.insert_one({
        "news_id": news_id,
        "action": hist_action,
        "actor_id": to_object_id(hod_user.id),
        "actor_name": hod_user.full_name,
        "actor_role": hod_user.role,
        "previous_status": prev_status,
        "new_status": new_status,
        "remarks": desc,
        "metadata": {
            "target_departments": updated_doc.get("target_department_names", []),
            "target_audiences": updated_doc.get("target_audiences", [])
        },
        "timestamp": now
    })

    log_audit_event(
        action=f"news_{hist_action}",
        resource_type="news",
        resource_id=news_id,
        user=hod_user,
        previous_state=prev_status,
        new_state=new_status,
        remarks=desc
    )

    creator_id = news_doc.get("publisher_id")
    if clean_dec == "approve":
        if creator_id and str(creator_id) != str(hod_user.id):
            create_notification(
                user_id=creator_id,
                title=f"News Approved & Published: {news_id}",
                message=f"Your news submission '{news_doc.get('title')}' has been approved and published by {hod_user.full_name}.",
                link=f"/news/view/{news_id}",
                category="news",
                event_type="news_approved",
                resource_type="news",
                resource_id=news_id,
                priority=updated_doc.get("priority", "Normal")
            )
        # Notify strictly the final approved eligible audience
        _notify_eligible_audience(updated_doc, exclude_user_id=hod_user.id)

    elif clean_dec == "reject":
        if creator_id:
            create_notification(
                user_id=creator_id,
                title=f"News Submission Rejected: {news_id}",
                message=f"'{news_doc.get('title')}' was rejected by {hod_user.full_name}. Reason: {clean_remarks}",
                link=f"/news/view/{news_id}",
                category="news",
                event_type="news_rejected",
                resource_type="news",
                resource_id=news_id
            )

    else:  # request_changes
        if creator_id:
            create_notification(
                user_id=creator_id,
                title=f"Changes Requested on News: {news_id}",
                message=f"HOD requested changes for '{news_doc.get('title')}': {clean_remarks}",
                link=f"/news/view/{news_id}",
                category="news",
                event_type="news_changes_requested",
                resource_type="news",
                resource_id=news_id
            )

    return True, f"News submission {news_id} processed ({new_status.replace('_', ' ')})."


def toggle_news_pin(news_id, user):
    """Pins or unpins an announcement (Super Admin, HOD, or Dept Admin within department)."""
    user = _ensure_user(user)
    if user.role not in ("super_admin", "hod", "department_admin"):
        return False, "Only Super Admin, HOD, or Department Admin can pin/unpin announcements."
    db = get_db()
    news_doc = db.news.find_one({"news_id": news_id})
    if not news_doc:
        return False, "News record not found."
    if user.role != "super_admin" and str(news_doc.get("department_id")) != str(getattr(user, "department_id", None)):
        return False, "You do not have permission to pin news outside your department."

    new_pinned = not bool(news_doc.get("is_pinned", False))
    now = utc_now()
    db.news.update_one({"news_id": news_id}, {"$set": {"is_pinned": new_pinned, "updated_at": now}})

    db.news_history.insert_one({
        "news_id": news_id,
        "action": "pinned" if new_pinned else "unpinned",
        "actor_id": to_object_id(user.id),
        "actor_name": user.full_name,
        "actor_role": user.role,
        "previous_status": news_doc.get("status"),
        "new_status": news_doc.get("status"),
        "remarks": "Announcement pinned to top." if new_pinned else "Announcement unpinned.",
        "metadata": {},
        "timestamp": now
    })
    log_audit_event(
        action="news_pinned_toggled",
        resource_type="news",
        resource_id=news_id,
        user=user,
        previous_state=str(not new_pinned),
        new_state=str(new_pinned),
        remarks=news_doc.get("title", "")
    )
    return True, "Announcement pinned." if new_pinned else "Announcement unpinned."


def change_news_status(news_id, user, target_status):
    """Archives or unpublishes a news item cleanly within role authorization."""
    user = _ensure_user(user)
    if user.role not in ("super_admin", "hod", "department_admin"):
        return False, "You do not have permission to archive or unpublish announcements."
    if target_status not in ("archived", "draft", "published"):
        return False, "Invalid target status."

    db = get_db()
    news_doc = db.news.find_one({"news_id": news_id})
    if not news_doc:
        return False, "News record not found."
    if user.role != "super_admin" and str(news_doc.get("department_id")) != str(getattr(user, "department_id", None)):
        return False, "You do not have jurisdiction over news outside your department."

    now = utc_now()
    prev_status = news_doc.get("status")
    set_fields = {"status": target_status, "updated_at": now}
    if target_status == "archived":
        set_fields["archived_at"] = now
        set_fields["archived_by_id"] = to_object_id(user.id)
        set_fields["archived_by_name"] = user.full_name
        set_fields["is_pinned"] = False
    elif target_status == "published":
        set_fields["archived_at"] = None
        if not news_doc.get("approved_at"):
            set_fields["approved_by_id"] = to_object_id(user.id)
            set_fields["approved_by_name"] = user.full_name
            set_fields["approved_at"] = now

    db.news.update_one({"news_id": news_id}, {"$set": set_fields})

    db.news_history.insert_one({
        "news_id": news_id,
        "action": f"status_{target_status}",
        "actor_id": to_object_id(user.id),
        "actor_name": user.full_name,
        "actor_role": user.role,
        "previous_status": prev_status,
        "new_status": target_status,
        "remarks": f"News status changed from {prev_status} to {target_status}.",
        "metadata": {},
        "timestamp": now
    })
    log_audit_event(
        action=f"news_{target_status}",
        resource_type="news",
        resource_id=news_id,
        user=user,
        previous_state=prev_status,
        new_state=target_status,
        remarks=news_doc.get("title", "")
    )
    return True, f"News '{news_doc.get('title')}' is now {target_status}."


def list_news_paginated(user, view_mode="active", category_filter="", dept_filter="", audience_filter="", status_filter="", search="", news_type_filter="", page=1, page_size=DEFAULT_PAGE_SIZE):
    """Backend-filtered, backend-sorted, backend-paginated news listing."""
    db = get_db()
    query = build_news_feed_query(
        user=user,
        view_mode=view_mode,
        category_filter=category_filter,
        dept_filter=dept_filter,
        audience_filter=audience_filter,
        status_filter=status_filter,
        search=search,
        news_type_filter=news_type_filter
    )
    sort_spec = [("is_pinned", DESCENDING), ("publish_date", DESCENDING), ("created_at", DESCENDING)]
    return paginate_cursor(db.news, query, sort_spec=sort_spec, page=page, page_size=page_size)


def get_news_history(news_id):
    db = get_db()
    return list(db.news_history.find({"news_id": news_id}).sort("timestamp", ASCENDING))


def count_visible_news(user, db=None):
    """Returns count of active Official News & Announcements visible to `user`."""
    if db is None:
        db = get_db()
    query = build_news_feed_query(user, view_mode="active")
    return db.news.count_documents(query)
