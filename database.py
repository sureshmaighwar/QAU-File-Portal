import os
import re
from pymongo import MongoClient, ASCENDING, DESCENDING
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson.objectid import ObjectId
from config import Config

_client = None
_db = None

def mask_mongo_uri(uri):
    """Masks embedded username:password credentials before logging MongoDB URIs."""
    if not uri or not isinstance(uri, str):
        return ""
    return re.sub(r"(mongodb(?:\+srv)?://)([^:@/]+):([^@/]+)@", r"\1***:***@", uri)


def get_client():
    """Returns a singleton PyMongo MongoClient instance."""
    global _client
    if _client is None:
        try:
            _client = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=10000)
            # Ping database to verify connection
            _client.admin.command('ping')
        except (ConnectionFailure, ServerSelectionTimeoutError) as err:
            print("\n" + "=" * 70)
            print("[ERROR] Cannot connect to MongoDB Server!")
            print(f"Connection URI: {mask_mongo_uri(Config.MONGO_URI)}")
            print("Please ensure MongoDB Server is running and credentials/IP allowlist are valid.")
            print("Windows Tip: Open PowerShell as Admin and run: Start-Service MongoDB")
            print("Or check Windows Services (services.msc) -> MongoDB Server")
            print("=" * 70 + "\n")
            raise err
    return _client

def get_db():
    """Returns the application MongoDB database instance."""
    global _db
    if _db is None:
        client = get_client()
        _db = client[Config.DATABASE_NAME]
    return _db

def check_mongo_connection():
    """Checks if the local MongoDB server is responding."""
    try:
        with MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=8000) as client:
            client.admin.command('ping')
        return True, "Connected successfully to local MongoDB."
    except Exception as e:
        return False, str(e)

def to_object_id(val):
    """
    Safely converts a string to an ObjectId.
    Returns None if the value is invalid or empty.
    """
    if not val:
        return None
    if isinstance(val, ObjectId):
        return val
    try:
        return ObjectId(str(val))
    except Exception:
        return None

def init_db_indexes(db=None):
    """
    Ensures all required unique and lookup indexes exist in MongoDB.
    This prevents duplicate records at the database level.
    """
    if db is None:
        db = get_db()
    
    try:
        # Users indexes
        db.users.create_index("username", unique=True)
        db.users.create_index("email", unique=True)
        db.users.create_index("role")
        db.users.create_index("member_category")
        db.users.create_index("designation")
        db.users.create_index("department_id")
        
        # Departments indexes
        db.departments.create_index("code", unique=True)
        db.departments.create_index("name")
        
        # Faculty (Academic Staff) indexes
        db.faculty.create_index("faculty_id", unique=True)
        db.faculty.create_index("email", unique=True)
        db.faculty.create_index("user_id")
        db.faculty.create_index("department_id")
        db.faculty.create_index("designation")

        # Staff (Technical & Office Staff) indexes
        db.staff.create_index("employee_id", unique=True)
        db.staff.create_index("email", unique=True)
        db.staff.create_index("user_id")
        db.staff.create_index("department_id")
        db.staff.create_index("member_category")
        db.staff.create_index("designation")
        
        # Students indexes
        db.students.create_index("registration_number", unique=True)
        db.students.create_index("email", unique=True)
        db.students.create_index("user_id")
        db.students.create_index("department_id")
        db.students.create_index("academic_semester")
        db.students.create_index([("department_id", ASCENDING), ("program", ASCENDING), ("academic_semester", ASCENDING)])
        
        # Custom Designations indexes (department-specific & unique per category)
        db.custom_designations.create_index([
            ("department_id", ASCENDING),
            ("category", ASCENDING),
            ("designation_name", ASCENDING)
        ], unique=True)
        db.custom_designations.create_index("department_id")

        # HOD & Dept Admin History indexes
        db.hod_history.create_index("department_id")
        db.hod_history.create_index("appointment_date")
        db.dept_admin_history.create_index("department_id")
        db.dept_admin_history.create_index("appointment_date")

        # Applications indexes
        db.applications.create_index("application_id", unique=True)
        db.applications.create_index("sender_id")
        db.applications.create_index("origin_department_id")
        db.applications.create_index("destination_department_id")
        db.applications.create_index("current_department_id")
        db.applications.create_index("current_assigned_to_id")
        db.applications.create_index("current_responsible_user_id")
        db.applications.create_index("is_closed")
        db.applications.create_index("status")
        db.applications.create_index("created_at")

        # Application History (Audit Trail) indexes
        db.application_history.create_index("application_id")
        db.application_history.create_index("timestamp")

        # Application Comments indexes
        db.application_comments.create_index("application_id")
        db.application_comments.create_index("department_id")
        db.application_comments.create_index("visibility")
        db.application_comments.create_index("created_at")

        # Notifications indexes (compound indexes for unread badge & paginated queries)
        db.notifications.create_index("user_id")
        db.notifications.create_index("is_read")
        db.notifications.create_index("category")
        db.notifications.create_index([("user_id", ASCENDING), ("is_read", ASCENDING)])
        db.notifications.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
        db.notifications.create_index([("user_id", ASCENDING), ("is_read", ASCENDING), ("created_at", DESCENDING)])
        db.notifications.create_index([("user_id", ASCENDING), ("category", ASCENDING), ("created_at", DESCENDING)])
        db.notifications.create_index("created_at")

        # Official News & Announcements indexes
        db.news.create_index("news_id", unique=True)
        db.news.create_index("status")
        db.news.create_index("news_type")
        db.news.create_index("category")
        db.news.create_index("publisher_id")
        db.news.create_index("department_id")
        db.news.create_index("target_department_ids")
        db.news.create_index("target_audiences")
        db.news.create_index("publish_date")
        db.news.create_index("expiry_date")
        db.news.create_index("is_pinned")
        db.news.create_index([("status", ASCENDING), ("is_pinned", DESCENDING), ("publish_date", DESCENDING)])
        db.news.create_index([("status", ASCENDING), ("target_department_ids", ASCENDING), ("publish_date", DESCENDING)])

        # News History (Approval & Change Audit) indexes
        db.news_history.create_index("news_id")
        db.news_history.create_index([("news_id", ASCENDING), ("timestamp", ASCENDING)])
        db.news_history.create_index("timestamp")

        # Immutable System Audit Logs indexes
        db.audit_logs.create_index("timestamp")
        db.audit_logs.create_index("user_id")
        db.audit_logs.create_index("action")
        db.audit_logs.create_index("resource_type")
        db.audit_logs.create_index([("resource_type", ASCENDING), ("resource_id", ASCENDING), ("timestamp", DESCENDING)])
        db.audit_logs.create_index([("action", ASCENDING), ("timestamp", DESCENDING)])

        # Official Notifications (Formal PDF Documents) indexes
        db.official_notifications.create_index("notification_id", unique=True)
        db.official_notifications.create_index("status")
        db.official_notifications.create_index("scope")
        db.official_notifications.create_index("department_id")
        db.official_notifications.create_index("target_department_ids")
        db.official_notifications.create_index("uploaded_by_id")
        db.official_notifications.create_index("upload_date")
        db.official_notifications.create_index([("status", ASCENDING), ("scope", ASCENDING), ("upload_date", DESCENDING)])
        db.official_notifications.create_index([("status", ASCENDING), ("target_department_ids", ASCENDING), ("upload_date", DESCENDING)])

        # Server-Side User Sessions indexes
        db.user_sessions.create_index("session_token", unique=True)
        db.user_sessions.create_index("user_id")
        db.user_sessions.create_index([("user_id", ASCENDING), ("is_active", ASCENDING)])
        db.user_sessions.create_index("expires_at")

        # Login Rate Limit tracking indexes
        db.login_attempts.create_index([("identifier", ASCENDING), ("attempted_at", DESCENDING)])
        db.login_attempts.create_index([("ip_address", ASCENDING), ("attempted_at", DESCENDING)])

        # Backfill non-destructively: ensure legacy notifications have category field
        db.notifications.update_many(
            {"category": {"$exists": False}},
            {"$set": {"category": "application"}}
        )

        # Academic Sessions indexes
        db.academic_sessions.create_index("session_name", unique=True)
        db.academic_sessions.create_index("order")
        
        # Seed default academic sessions if collection is empty
        if db.academic_sessions.count_documents({}) == 0:
            seed_sessions = [
                {"session_name": "Fall 2024", "order": 1, "is_active": True},
                {"session_name": "Spring 2025", "order": 2, "is_active": True},
                {"session_name": "Fall 2025", "order": 3, "is_active": True},
                {"session_name": "Spring 2026", "order": 4, "is_active": True},
                {"session_name": "Fall 2026", "order": 5, "is_active": True},
                {"session_name": "Spring 2027", "order": 6, "is_active": True},
                {"session_name": "Fall 2027", "order": 7, "is_active": True},
                {"session_name": "Spring 2028", "order": 8, "is_active": True},
                {"session_name": "Fall 2028", "order": 9, "is_active": True},
                {"session_name": "Spring 2029", "order": 10, "is_active": True},
                {"session_name": "Fall 2029", "order": 11, "is_active": True},
                {"session_name": "Spring 2030", "order": 12, "is_active": True},
            ]
            db.academic_sessions.insert_many(seed_sessions)
        
        return True
    except Exception as e:
        print(f"[WARNING] Index initialization encountered: {e}")
        return False

def get_academic_sessions(active_only=True):
    """
    Returns available academic semester/sessions from MongoDB.
    Provides standard fallback list if database is initializing.
    """
    try:
        db = get_db()
        query = {"is_active": True} if active_only else {}
        sessions = list(db.academic_sessions.find(query).sort("order", ASCENDING))
        if sessions:
            return [s["session_name"] for s in sessions]
    except Exception:
        pass
    
    # Fallback default sessions
    return [
        "Fall 2024", "Spring 2025", "Fall 2025",
        "Spring 2026", "Fall 2026", "Spring 2027",
        "Fall 2027", "Spring 2028", "Fall 2028",
        "Spring 2029", "Fall 2029", "Spring 2030"
    ]

def add_academic_session(session_name):
    """
    Adds a new academic session to MongoDB for future terms.
    Returns: (success: bool, message: str)
    """
    if not session_name or not isinstance(session_name, str):
        return False, "Session name is required."
    cleaned = " ".join(session_name.strip().split())
    if len(cleaned) < 4:
        return False, "Invalid session name."
    
    db = get_db()
    if db.academic_sessions.find_one({"session_name": {"$regex": f"^{re.escape(cleaned)}$", "$options": "i"}}):
        return False, f"Academic session '{cleaned}' already exists."
    
    max_order = 0
    last_session = db.academic_sessions.find_one(sort=[("order", -1)])
    if last_session and "order" in last_session:
        max_order = last_session["order"]
    
    db.academic_sessions.insert_one({
        "session_name": cleaned,
        "order": max_order + 1,
        "is_active": True
    })
    return True, f"Academic session '{cleaned}' added successfully."


def enforce_demo_seed_safeguard(script_name, allow_flag=False):
    """
    Prevents accidental execution of demo seed scripts on the real/production database.
    Automatically permitted ONLY when targeting an isolated test database (`*test*`).
    For any other database, refuses unless `ALLOW_DEMO_SEED=true` or `--allow-demo-seed`
    is explicitly provided AND FLASK_ENV/APP_ENV is not 'production'.
    """
    db = get_db()
    if "test" in db.name.lower():
        return True

    env_mode = (os.getenv("FLASK_ENV", "") or os.getenv("APP_ENV", "")).strip().lower()
    if env_mode == "production":
        print(f"[SAFEGUARD] {script_name} BLOCKED: Demo seeding is disabled when environment is set to production.")
        return False

    env_allow = os.getenv("ALLOW_DEMO_SEED", "").strip().lower() in ("1", "true", "yes")
    if allow_flag or env_allow:
        return True

    print(
        f"[SAFEGUARD] {script_name} refused to modify live database '{db.name}'.\n"
        f"Demo seeders are disabled by default to protect real university data.\n"
        f"To intentionally populate demo data on a non-production database, run with `--allow-demo-seed`\n"
        f"or target an isolated test database (`DATABASE_NAME=file_tracking_system_test`)."
    )
    return False
