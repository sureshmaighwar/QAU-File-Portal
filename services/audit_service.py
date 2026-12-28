"""
Immutable System Audit Logging & Rate Limiting Service.
Records system-wide security, user, role, application, news, notification, and session events
in MongoDB (`audit_logs` collection) and tracks login attempts (`login_attempts` collection).
Audit records are strictly append-only and never expose passwords or secret tokens.
"""

from datetime import datetime, timezone, timedelta
from flask import request, has_request_context
from database import get_db, to_object_id


def utc_now():
    return datetime.now(timezone.utc)


def _get_request_meta():
    """Safely extracts client IP and User-Agent when inside a Flask request context."""
    if not has_request_context():
        return "system", "internal"
    forwarded_for = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    ip_addr = forwarded_for or request.remote_addr or "unknown"
    ua = (request.headers.get("User-Agent") or "")[:200]
    return ip_addr, ua


def log_audit_event(
    action,
    resource_type,
    resource_id="",
    user=None,
    user_id=None,
    user_name=None,
    system_role=None,
    department_id=None,
    department_name=None,
    previous_state=None,
    new_state=None,
    remarks=""
):
    """
    Appends an immutable audit entry to `db.audit_logs`.
    Never stores passwords, hashes, session secrets, or tokens.
    """
    try:
        db = get_db()
        uid = to_object_id(user_id)
        uname = user_name
        urole = system_role
        dept_oid = to_object_id(department_id)
        dname = department_name

        if user is not None:
            if isinstance(user, dict):
                uid = uid or to_object_id(user.get("_id") or user.get("id"))
                uname = uname or user.get("full_name") or user.get("username")
                urole = urole or user.get("role")
                dept_oid = dept_oid or to_object_id(user.get("department_id"))
                dname = dname or user.get("department_name")
            else:
                uid = uid or to_object_id(getattr(user, "id", None))
                uname = uname or getattr(user, "full_name", None) or getattr(user, "username", None)
                urole = urole or getattr(user, "role", None)
                dept_oid = dept_oid or to_object_id(getattr(user, "department_id", None))

        if dept_oid and not dname:
            dept_doc = db.departments.find_one({"_id": dept_oid}, {"name": 1})
            if dept_doc:
                dname = dept_doc.get("name", "")

        ip_addr, ua = _get_request_meta()
        doc = {
            "user_id": uid,
            "user_name": uname or "System / Anonymous",
            "system_role": urole or "anonymous",
            "department_id": dept_oid,
            "department_name": dname or ("University Administration" if urole == "super_admin" else ""),
            "action": str(action).strip(),
            "resource_type": str(resource_type).strip(),
            "resource_id": str(resource_id) if resource_id is not None else "",
            "previous_state": str(previous_state) if previous_state is not None else "",
            "new_state": str(new_state) if new_state is not None else "",
            "remarks": (remarks or "")[:500],
            "ip_address": ip_addr,
            "user_agent": ua,
            "timestamp": utc_now()
        }
        db.audit_logs.insert_one(doc)
    except Exception:
        # Audit failures must never crash user workflows silently without breaking atomicity
        pass


def check_login_rate_limit(identifier, max_attempts=10, window_seconds=300):
    """
    Sliding-window rate limiter against brute-force login attempts.
    Checks failed login attempts by identifier OR client IP within the configured window.
    Returns: (allowed: bool, remaining_wait_seconds: int)
    """
    db = get_db()
    ip_addr, _ = _get_request_meta()
    cutoff = utc_now() - timedelta(seconds=window_seconds)

    clean_ident = (identifier or "").strip().lower()
    query = {
        "attempted_at": {"$gte": cutoff},
        "success": False,
        "$or": [{"ip_address": ip_addr}]
    }
    if clean_ident:
        query["$or"].append({"identifier": clean_ident})

    recent_failures = db.login_attempts.count_documents(query)
    if recent_failures >= max_attempts:
        oldest = db.login_attempts.find_one(query, sort=[("attempted_at", 1)])
        if oldest and oldest.get("attempted_at"):
            dt = oldest["attempted_at"]
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            wait = max(1, int(window_seconds - (utc_now() - dt).total_seconds()))
        else:
            wait = window_seconds
        return False, wait
    return True, 0


def record_login_attempt(identifier, success):
    """Records a login attempt outcome for sliding-window rate limiting."""
    try:
        db = get_db()
        ip_addr, _ = _get_request_meta()
        clean_ident = (identifier or "").strip().lower()[:120]
        if success:
            # Clear prior failed attempts for this identifier/IP upon successful login
            db.login_attempts.delete_many({
                "success": False,
                "$or": [{"identifier": clean_ident}, {"ip_address": ip_addr}]
            })
        else:
            db.login_attempts.insert_one({
                "identifier": clean_ident,
                "ip_address": ip_addr,
                "success": False,
                "attempted_at": utc_now()
            })
    except Exception:
        pass
