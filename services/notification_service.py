"""
Persistent MongoDB Notification Service.
Supports both Application workflow notifications and Official News notifications.
Features:
- Clear category separation (`application` vs `news`)
- Strict user ownership verification on every read/unread/open mutation
- Atomic MongoDB updates and backend-calculated unread counts
- Duplicate prevention window for identical events
- Server-side pagination independent of unread count
"""

from datetime import datetime, timezone, timedelta
from pymongo import DESCENDING
from database import get_db, to_object_id
from services.pagination_service import paginate_cursor, ALLOWED_PAGE_SIZES


def utc_now():
    return datetime.now(timezone.utc)


def create_notification(
    user_id,
    title,
    message,
    link=None,
    category="application",
    event_type="",
    resource_type="",
    resource_id="",
    priority="Normal",
    dedup_seconds=5
):
    """
    Creates a persistent in-app notification document in MongoDB.
    Prevents duplicate identical notifications within `dedup_seconds`.
    """
    db = get_db()
    uid = to_object_id(user_id)
    if not uid:
        return None

    clean_cat = "news" if category == "news" else "application"
    if not resource_type:
        resource_type = clean_cat

    now = utc_now()
    if dedup_seconds and dedup_seconds > 0:
        recent_dup = db.notifications.find_one({
            "user_id": uid,
            "category": clean_cat,
            "title": title,
            "link": link or "#",
            "created_at": {"$gte": now - timedelta(seconds=dedup_seconds)}
        })
        if recent_dup:
            return None

    doc = {
        "user_id": uid,
        "title": title,
        "message": message,
        "link": link or "#",
        "category": clean_cat,
        "event_type": event_type or clean_cat,
        "resource_type": resource_type,
        "resource_id": str(resource_id) if resource_id else "",
        "priority": priority or "Normal",
        "is_read": False,
        "read_at": None,
        "created_at": now
    }
    return db.notifications.insert_one(doc)


def get_user_notifications(user_id, unread_only=False, category_filter=None, limit=50):
    """Fetches persistent notifications for dropdown/quick view."""
    db = get_db()
    uid = to_object_id(user_id)
    if not uid:
        return []

    q = {"user_id": uid}
    if unread_only:
        q["is_read"] = False
    if category_filter in ("application", "news"):
        q["category"] = category_filter
    return list(db.notifications.find(q).sort("created_at", DESCENDING).limit(limit))


def get_user_notifications_paginated(user_id, read_filter="all", category_filter="all", page=1, page_size=10):
    """
    Fetches paginated notifications for a user alongside accurate overall unread count
    independent of the current page or filter.
    """
    db = get_db()
    uid = to_object_id(user_id)
    if not uid:
        return [], {"page": 1, "page_size": page_size, "total_count": 0, "total_pages": 1, "has_prev": False, "has_next": False, "start_index": 0, "end_index": 0, "page_numbers": [1], "allowed_sizes": list(ALLOWED_PAGE_SIZES)}, 0

    query = {"user_id": uid}
    if read_filter == "unread":
        query["is_read"] = False
    elif read_filter == "read":
        query["is_read"] = True

    if category_filter in ("application", "news"):
        query["category"] = category_filter

    items, meta = paginate_cursor(
        db.notifications,
        query,
        sort_spec=[("created_at", DESCENDING)],
        page=page,
        page_size=page_size
    )
    unread_count = get_unread_notification_count(uid)
    return items, meta, unread_count


def get_unread_notification_count(user_id, category_filter=None):
    """Returns exact unread notification count for a user from MongoDB."""
    db = get_db()
    uid = to_object_id(user_id)
    if not uid:
        return 0
    q = {"user_id": uid, "is_read": False}
    if category_filter in ("application", "news"):
        q["category"] = category_filter
    return db.notifications.count_documents(q)


def mark_notification_as_read(notif_id, user_id):
    """
    Marks a single notification as read in MongoDB.
    STRICT OWNERSHIP: `user_id` is mandatory; one user can never update another user's notification.
    """
    db = get_db()
    nid = to_object_id(notif_id)
    uid = to_object_id(user_id)
    if not nid or not uid:
        return False

    res = db.notifications.update_one(
        {"_id": nid, "user_id": uid},
        {"$set": {"is_read": True, "read_at": utc_now()}}
    )
    return res.matched_count > 0


def mark_notification_as_unread(notif_id, user_id):
    """Marks a single notification belonging to user_id back to unread."""
    db = get_db()
    nid = to_object_id(notif_id)
    uid = to_object_id(user_id)
    if not nid or not uid:
        return False

    res = db.notifications.update_one(
        {"_id": nid, "user_id": uid},
        {"$set": {"is_read": False, "read_at": None}}
    )
    return res.matched_count > 0


def mark_all_notifications_as_read(user_id, category_filter=None):
    """Marks all notifications belonging to user_id as read."""
    db = get_db()
    uid = to_object_id(user_id)
    if not uid:
        return False
    q = {"user_id": uid, "is_read": False}
    if category_filter in ("application", "news"):
        q["category"] = category_filter
    db.notifications.update_many(q, {"$set": {"is_read": True, "read_at": utc_now()}})
    return True
