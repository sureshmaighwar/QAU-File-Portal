"""
Server-Side Session Management & Security Service.
Provides:
- Session fixation protection (session regeneration + fresh token on login)
- MongoDB-persisted session tracking (`user_sessions` collection)
- Backend enforcement of Idle Timeout and Absolute Session Lifetime
- Explicit server-side session invalidation on logout, deactivation, and password change
"""

import secrets
from datetime import datetime, timezone, timedelta
from flask import session, request, has_request_context
from config import Config
from database import get_db, to_object_id


def utc_now():
    return datetime.now(timezone.utc)


def _ensure_aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def create_user_session(user_id):
    """
    Creates a new server-side session record in MongoDB after clearing prior Flask session state
    to completely prevent session fixation attacks.
    Returns the generated `session_token`.
    """
    db = get_db()
    uid = to_object_id(user_id)
    now = utc_now()
    abs_hours = getattr(Config, "ABSOLUTE_SESSION_HOURS", 12)
    expires_at = now + timedelta(hours=abs_hours)
    token = secrets.token_urlsafe(32)

    ip_addr = "unknown"
    ua = ""
    if has_request_context():
        forwarded_for = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        ip_addr = forwarded_for or request.remote_addr or "unknown"
        ua = (request.headers.get("User-Agent") or "")[:200]

    db.user_sessions.insert_one({
        "user_id": uid,
        "session_token": token,
        "is_active": True,
        "created_at": now,
        "last_activity_at": now,
        "expires_at": expires_at,
        "ip_address": ip_addr,
        "user_agent": ua,
        "revoked_at": None,
        "revoked_reason": None
    })

    # Regenerate Flask cookie session data cleanly
    session.clear()
    session["session_token"] = token
    session["login_at"] = now.isoformat()
    session["last_activity_ts"] = int(now.timestamp())
    session.permanent = True
    return token


def validate_active_session(user):
    """
    Validates the current authenticated user's session on the backend:
    1. Verifies `session_token` exists in Flask session and matches an active record in `db.user_sessions`.
    2. Verifies Absolute Session Lifetime has not been exceeded.
    3. Verifies Idle Timeout has not been exceeded.
    4. Updates `last_activity_at` so active users are not logged out while working.
    Returns: (is_valid: bool, reason: str or None, remaining_idle_seconds: int)
    """
    token = session.get("session_token")
    if not token:
        return False, "Missing server session token.", 0

    db = get_db()
    uid = to_object_id(getattr(user, "id", None))
    if not uid:
        return False, "Invalid user session.", 0

    sess_doc = db.user_sessions.find_one({
        "session_token": token,
        "user_id": uid,
        "is_active": True
    })
    if not sess_doc:
        return False, "Your session has ended or been invalidated. Please log in again.", 0

    now = utc_now()
    expires_at = _ensure_aware(sess_doc.get("expires_at"))
    last_activity = _ensure_aware(sess_doc.get("last_activity_at") or sess_doc.get("created_at"))
    idle_minutes = getattr(Config, "IDLE_TIMEOUT_MINUTES", 30)
    idle_limit = timedelta(minutes=idle_minutes)

    if expires_at and now > expires_at:
        db.user_sessions.update_one(
            {"_id": sess_doc["_id"]},
            {"$set": {"is_active": False, "revoked_at": now, "revoked_reason": "absolute_timeout"}}
        )
        return False, "Your session exceeded the maximum lifetime. Please log in again.", 0

    if last_activity and (now - last_activity) > idle_limit:
        db.user_sessions.update_one(
            {"_id": sess_doc["_id"]},
            {"$set": {"is_active": False, "revoked_at": now, "revoked_reason": "idle_timeout"}}
        )
        return False, "Your session expired due to inactivity. Please log in again.", 0

    # Active user: extend idle window cleanly (skip excessive DB writes if updated within last 15s,
    # unless request is an explicit keep-alive ping)
    is_keepalive = has_request_context() and request.path == "/api/session/keepalive"
    elapsed_since_update = (now - last_activity).total_seconds() if last_activity else 999
    if is_keepalive or elapsed_since_update >= 15:
        db.user_sessions.update_one(
            {"_id": sess_doc["_id"]},
            {"$set": {"last_activity_at": now}}
        )
        session["last_activity_ts"] = int(now.timestamp())

    remaining_idle = int(idle_limit.total_seconds())
    if expires_at:
        remaining_abs = int((expires_at - now).total_seconds())
        remaining_idle = min(remaining_idle, max(0, remaining_abs))

    return True, None, remaining_idle


def invalidate_current_session(reason="logout"):
    """Marks the current session token as inactive in MongoDB and clears Flask session."""
    token = session.get("session_token")
    if token:
        try:
            db = get_db()
            db.user_sessions.update_one(
                {"session_token": token, "is_active": True},
                {"$set": {"is_active": False, "revoked_at": utc_now(), "revoked_reason": reason}}
            )
        except Exception:
            pass
    session.clear()


def revoke_user_sessions(user_id, exclude_token=None, reason="security_revocation"):
    """Revokes all active sessions for a user (e.g., deactivation or password change)."""
    db = get_db()
    uid = to_object_id(user_id)
    if not uid:
        return
    query = {"user_id": uid, "is_active": True}
    if exclude_token:
        query["session_token"] = {"$ne": exclude_token}
    db.user_sessions.update_many(
        query,
        {"$set": {"is_active": False, "revoked_at": utc_now(), "revoked_reason": reason}}
    )
