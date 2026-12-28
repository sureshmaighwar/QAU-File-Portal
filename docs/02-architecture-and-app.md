# 02 — Application Architecture & Core Files

Detailed breakdown of `config.py`, `app.py`, and `create_super_admin.py` — how the Flask application initializes, processes every request, injects template helpers, and handles errors.

---

## 1. High-Level Architecture

```mermaid
flowchart TB
    Browser["Browser (Bootstrap 5 + Vanilla JS)"]
    Flask["app.py (Flask App Factory + CSRFProtect)"]
    Hooks["before_request (Session & Status Check)<br/>after_request (Security & Cache Headers)"]
    Routes["routes/ (10 Blueprints)"]
    Auth["auth.py (Flask-Login User + RBAC Decorators)"]
    Services["services/ (15 Business Logic Modules)"]
    DB["database.py (PyMongo Singleton)"]
    Mongo[("MongoDB: file_tracking_system<br/>19 Collections")]
    FS[("Local Storage:<br/>static/uploads/{applications,news,official_notifications}")]

    Browser -->|HTTP + Cookie + X-CSRFToken| Flask
    Flask --> Hooks
    Hooks --> Routes
    Routes --> Auth
    Routes --> Services
    Services --> DB
    DB --> Mongo
    Routes -->|Validated Uploads & Authorized Streams| FS
```

---

## 2. `config.py` (60 lines)

Loads environment variables using `load_dotenv()` at import time and exposes a single `Config` class.

### Secret Key Helper (`_get_secret_key()`)
- Reads `SECRET_KEY` from the environment.
- Rejects empty values and the placeholder string `"replace_with_a_secure_random_secret"`.
- Falls back to `DEV_EPHEMERAL_KEY` env var or `secrets.token_hex(32)` per process (prevents hardcoding secrets in source control).

### Configuration Attributes

| Group | Attributes |
| :--- | :--- |
| **Core & Debug** | `SECRET_KEY`, `FLASK_DEBUG`, `DEBUG` |
| **MongoDB** | `MONGO_URI`, `DATABASE_NAME` |
| **Uploads** | `MAX_CONTENT_LENGTH` (env MB × 1024²), `MAX_APPLICATION_FILE_SIZE` (10 MB), `MAX_NEWS_IMAGE_SIZE` (5 MB), `MAX_NEWS_ATTACHMENT_SIZE` (10 MB), `MAX_OFFICIAL_NOTIFICATION_SIZE` (10 MB), `UPLOAD_FOLDER` (`<root>/uploads` — note: active routes actually use `UPLOAD_BASE_DIR` fallback `<root>/static/uploads`) |
| **Sessions** | `IDLE_TIMEOUT_MINUTES` (30), `ABSOLUTE_SESSION_HOURS` (12), `PERMANENT_SESSION_LIFETIME` (`timedelta(hours=ABSOLUTE_SESSION_HOURS)`), `SESSION_REFRESH_EACH_REQUEST = False`, `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_SAMESITE` (`Lax`), `SESSION_COOKIE_SECURE` (`False`) |
| **Rate Limiting** | `LOGIN_RATE_LIMIT_MAX` (10), `LOGIN_RATE_LIMIT_WINDOW_SECONDS` (300) |
| **CSRF** | `WTF_CSRF_ENABLED = True`, `WTF_CSRF_TIME_LIMIT = 7200` (2 hours) |

---

## 3. `app.py` (228 lines)

### Application Factory: `create_app(config_class=Config)`

1. **Creates Flask app** and loads `config_class`.
2. **Initializes extensions:**
   - `csrf = CSRFProtect()` → `csrf.init_app(app)` (protects all state-changing `POST` forms and AJAX endpoints globally).
   - `login_manager.init_app(app)` with `login_view = "auth.login"`, `login_message = "Please log in to access the system."`, `login_message_category = "info"`.
3. **Database startup verification (`with app.app_context()`):**
   - Calls `check_mongo_connection()`.
   - If connected, calls `init_db_indexes(get_db())`.
   - If disconnected, prints a `[CRITICAL]` Windows startup hint banner without crashing import.
4. **Registers all 10 Blueprints:**

| Blueprint | File | URL Prefix |
| :--- | :--- | :--- |
| `auth_bp` | `routes/auth_routes.py` | *(none — root)* |
| `super_admin_bp` | `routes/super_admin.py` | `/super-admin` |
| `department_admin_bp` | `routes/department_admin.py` | `/department-admin` |
| `hod_bp` | `routes/hod_routes.py` | `/hod` |
| `application_bp` | `routes/application_routes.py` | `/applications` |
| `news_bp` | `routes/news_routes.py` | `/news` |
| `official_notifications_bp` | `routes/official_notification_routes.py` | `/official-notifications` |
| `faculty_bp` | `routes/faculty_routes.py` | `/faculty` |
| `staff_bp` | `routes/staff_routes.py` | `/staff` |
| `student_bp` | `routes/student_routes.py` | `/student` |

### Request Lifecycle Hooks

```mermaid
sequenceDiagram
    participant C as Client
    participant B as before_request
    participant V as Blueprint View
    participant A as after_request

    C->>B: HTTP Request
    alt Static or public auth/landing endpoint
        B-->>V: Skip session enforcement
    else Authenticated request
        B->>B: Check user.is_active
        B->>B: Check dept.is_active (if role != super_admin)
        B->>B: validate_active_session() in db.user_sessions
        alt Invalid or expired
            B->>B: Audit log + invalidate + logout_user()
            B-->>C: 401 JSON (if API/AJAX) or redirect /login
        else Valid
            B->>B: Set g.session_remaining_seconds
            B-->>V: Proceed to route
        end
    end
    V->>A: Response
    A->>A: Add X-Content-Type-Options, X-Frame-Options,<br/>Referrer-Policy, Permissions-Policy
    A->>A: Set Cache-Control: no-store for auth pages
    A-->>C: HTTP Response
```

#### `@app.before_request — enforce_session_security()`
- Sets `g.session_remaining_seconds = None`.
- Skips `static` / `/static/` and public endpoints: `auth.login`, `auth.logout`, `auth.initial_setup`, `auth.access_denied`, `index`.
- For authenticated users:
  1. Deactivated user → invalidates session (`account_inactive`), logs out, flashes danger, redirects to `/login`.
  2. Non-`super_admin` with missing/inactive department → invalidates session (`department_inactive`), logs out, redirects to `/login`.
  3. Validates MongoDB server-side session token via `validate_active_session(current_user)`:
     - Checks token exists & `is_active: True`
     - Checks `expires_at` (absolute timeout)
     - Checks `last_activity_at` (idle timeout)
     - On failure: logs `session_expired` audit event, invalidates session, logs out, returns `401` JSON for `/api/` or `XMLHttpRequest` requests, or redirects HTML requests to `/login`.
  4. Stores `g.session_remaining_seconds` so `base.html` can render the `<meta name="session-remaining-seconds">` tag for the idle-timeout warning banner.

#### `@app.after_request — add_security_headers(response)`
Sets defense-in-depth headers on **every** response:
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: SAMEORIGIN`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Permissions-Policy: geolocation=(), microphone=(), camera=()`

For non-static responses when authenticated or on `auth.login`, `auth.logout`, `auth.initial_setup`, `auth.change_password`:
- `Cache-Control: no-store, no-cache, must-revalidate, private`
- `Pragma: no-cache`
- `Expires: 0`

### Direct Routes Defined on `app`

| Route | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /` | Public | Redirects authenticated users to their role dashboard; otherwise renders `landing.html` with `needs_initial_setup` flag. |
| `GET /api/designations` | `@login_required` | Returns JSON designations for `?category=...&dept_id=...` (falls back to `current_user.department_id`) or full category map. |

### Jinja Globals & Context Processor

- **Jinja globals (`app.jinja_env.globals`):** `str`, `int`, `len`, `bool`, and **`url_for_page(page_num, page_size=None)`** — builds a URL for the current endpoint preserving all active query filters and `view_args` while changing `page` (and optionally `page_size`).
- **Context processor (`inject_global_data`):** injects into every template:
  - `str`, `int`, `len`, `bool`
  - `current_year` (UTC year)
  - `app_title`: `"File Management And Tracking System"`
  - `session_remaining_seconds` (from `g`)
  - `can_create_official_notifications` (computed via `can_user_create_official_notification(current_user)`)

### Custom Error Handlers

| Error | Behavior |
| :--- | :--- |
| `CSRFError` | Flashes session/token expiry warning and redirects to `auth.login` |
| `403` | Renders `access_denied.html` with `error_message=e.description` (HTTP `403`) |
| `404` | Renders `errors/404.html` (HTTP `404`) |
| `413` | Flashes max upload size exceeded danger message and redirects to `request.referrer` or `index` |
| `429` | Renders `access_denied.html` with `"Too many requests. Please wait and try again."` (HTTP `429`) |
| `500` | Renders `errors/500.html` (HTTP `500`) |

### Module Entrypoint

- `app = create_app()` executes at module import time (so WSGI servers can import `app:app`).
- Running `python app.py` calls `app.run(host="127.0.0.1", port=5000, debug=Config.FLASK_DEBUG, use_reloader=False)`.

---

## 4. `create_super_admin.py` (248 lines)

Shared initialization logic used by **both** the `/setup` web route and CLI bootstrapping:

| Function | Purpose |
| :--- | :--- |
| `is_initial_setup_allowed(db=None)` | Returns `True` **only** when `db.users.count_documents({}) == 0`. |
| `_derive_unique_username(email, db)` | Builds a safe lowercase username from the email prefix (3–30 chars), appending a 6-char hex suffix on collision. |
| `register_first_super_admin(full_name, email, password, confirm_password, username=None, phone="")` | Initializes DB indexes, verifies setup lock (re-checked right before insert), validates name/email/password/optional username & phone, inserts `super_admin` user with `scrypt` hash, and writes `initial_super_admin_created` audit log. Returns `(success, user_doc_or_None, message)`. |
| `create_super_admin(full_name=None, username=None, email=None, phone=None, password=None)` | Interactive CLI wrapper using `getpass` and `argparse` (`--name`, `--username`, `--email`, `--phone`, `--password`). Exits if MongoDB unreachable; refuses execution if any user exists. |
