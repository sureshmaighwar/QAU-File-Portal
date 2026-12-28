# 03 — Authentication, RBAC & Security

Complete breakdown of `auth.py`, `services/session_service.py`, `services/audit_service.py`, `services/security_utils.py`, role permissions, and defense-in-depth protections.

---

## 1. `auth.py` (185 lines)

### `User(UserMixin)` Class
Wraps a MongoDB document from `db.users`:
- **Attributes:** `_doc`, `id` (str), `username`, `email`, `full_name`, `phone`, `role`, `member_category`, `designation`, `department_id`, `linked_record_id`, `active_status`, `must_change_password`.
- **Property:** `is_active` overrides Flask-Login to return `self.active_status`.
- **Role helpers:** `is_super_admin()`, `is_hod()`, `is_department_admin()`, `is_faculty()`, `is_staff()`, `is_student()`.
- **Linked record helpers:**
  - `get_department()` → `db.departments` lookup by `department_id`
  - `get_faculty_record()` → `db.faculty` by `linked_record_id`, fallback `user_id`
  - `get_staff_record()` → `db.staff` by `linked_record_id`, fallback `user_id`
  - `get_student_record()` → `db.students` by `linked_record_id`, fallback `user_id`

### User Loader & Password Hashing
- `@login_manager.user_loader def load_user(user_id)` — safely converts via `to_object_id`, queries `db.users`, returns `User(doc)` or `None`.
- `hash_password(password)` — `generate_password_hash(password, method="scrypt")`.
- `verify_password(hash_val, password)` — `check_password_hash(hash_val, password)` (returns `False` if empty).

### `role_required(*roles)` Decorator
Runs these checks in strict order:
1. Must be `current_user.is_authenticated` → else flashes warning and redirects to `auth.login?next=<url>`.
2. `current_user.is_active` must be `True` → else redirects to `auth.logout`.
3. Non-`super_admin` users must belong to an active department → else redirects to `auth.logout`.
4. If `current_user.must_change_password` is `True` and endpoint is not `auth.change_password` or `auth.logout` → forces redirect to `/change-password`.
5. **HOD inherits faculty access:** `if current_user.role == "hod": user_roles.append("faculty")` so HODs can access `@faculty_required` endpoints.
6. If none of `user_roles` match `roles` → renders `access_denied.html` with HTTP `403`.

### Convenience Decorators
- `super_admin_required` → `role_required("super_admin")`
- `hod_required` → `role_required("hod")`
- `department_admin_required` → `role_required("department_admin")`
- `department_admin_or_hod_required` → `role_required("department_admin", "hod")`
- `faculty_required` → `role_required("faculty")` *(also admits `hod`)*
- `staff_required` → `role_required("staff")`
- `student_required` → `role_required("student")`

---

## 2. Six-Role RBAC Permissions Matrix

| Capability | Super Admin | HOD | Dept Admin | Faculty | Staff | Student |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Create / edit / toggle Departments | Yes | No | No | No | No | No |
| Create / edit / replace / toggle HODs | Yes | No | No | No | No | No |
| View HOD History & Audit Logs | Yes | No | No | No | No | No |
| Appoint / revoke Department Admin | No (`403`) | Own Dept | No | No | No | No |
| Toggle Dept Admin Official PDF permission | No | Own Dept | No | No | No | No |
| Add / edit / toggle / reset Dept Members | No (`403`) | Own Dept | Own Dept (not HOD/SA) | No | No | No |
| Manage Custom Designations | No | Own Dept | Own Dept | No | No | No |
| Bulk Student CSV Import | No (`403`) | Own Dept | Own Dept | No | No | No |
| Create Application | No (blocked) | Yes | Yes | Yes | Yes | Yes |
| View All Applications (Monitoring) | All (Read-only) | Own/Involved Dept | Current Dept | Own/Assigned/Dept | Own/Assigned/Dept | Own only |
| Assign / Reassign File to Faculty/Staff | No | Own Dept | Own Dept | No | No | No |
| Forward Colleague-to-Colleague (same dept) | No | If current | If current | If responsible | If responsible | No |
| Send File Directly to HOD | No | N/A | Own Dept | If responsible | If responsible | No |
| Approve / Reject / Return / Forward Cross-Dept | No | Own Dept | No (warning) | No | No | No |
| Reopen Closed Application | No | Concerned Dept | No | No | No | No |
| View Confidential Comments | **No** | Own Dept only | **No** | **No** | **No** | **No** |
| View Internal Comments | Yes (non-conf) | Own Dept | Own Dept | Own Dept | Own Dept | **No** |
| Create Official News (Direct Publish) | Univ / Selected | Own / Selected | Own Dept* | **No** (Draft/Submit) | **No** (Draft/Submit) | **No** (`403`) |
| Approve / Reject / Request Changes (News) | Yes | Own Dept | No | No | No | No |
| Publish Official Notification (PDF) | Univ / Selected | Own Dept | Own Dept (if HOD allowed) | **No** (`403`) | **No** (`403`) | **No** (`403`) |
| View Other Students' Profiles (Global Search) | Yes | Own Dept | Own Dept | Own Dept (no phone) | Own Dept (no phone) | **No** (`403`) |

*\*Department Admin can only target multiple/other departments in Official News if `users.allow_cross_dept_news` is truthy.*

---

## 3. Server-Side Session Lifecycle (`services/session_service.py`)

Session security does **not** rely solely on client cookies:

- **Session Fixation Protection:** `create_user_session(user_id)` calls `session.clear()`, generates a fresh `secrets.token_urlsafe(32)` token, persists it in `db.user_sessions`, and sets `session["session_token"]`, `session["login_at"]`, `session["last_activity_ts"]`, and `session.permanent = True`.
- **Two Backend Timeouts:**
  - **Idle Timeout:** `IDLE_TIMEOUT_MINUTES` (default `30` min) measured from `last_activity_at` (`revoked_reason = "idle_timeout"`).
  - **Absolute Lifetime:** `ABSOLUTE_SESSION_HOURS` (default `12` hrs) measured from `created_at` (`revoked_reason = "absolute_timeout"`).
- **Write Throttling:** `last_activity_at` is updated in MongoDB only if ≥15 seconds elapsed since the last update **or** the request is `POST /api/session/keepalive`.
- **Keepalive & UI Warning:** `base.html` checks `remainingSec` every 15 seconds. At `<= 120` seconds remaining, it displays a toast banner with **Keep Session Active**, calling `POST /api/session/keepalive` with `X-CSRFToken`.
- **Immediate Revocation Triggers:**
  - Logout (`/logout`) → `reason = "logout"`
  - Password change (`/change-password`) → revokes **other** sessions (`exclude_token=current`, `reason = "password_changed"`)
  - Admin password reset → revokes **all** sessions (`reason = "password_reset"`)
  - Account deactivation → revokes **all** sessions (`reason = "account_deactivated"`)
  - Department deactivation → detected on next request (`reason = "department_inactive"`)

---

## 4. Login Rate Limiting & Immutable Audit Logs (`services/audit_service.py`)

### Sliding-Window Login Rate Limiting (`db.login_attempts`)
- Triggered on `POST /login` before password verification.
- Checks failed attempts in the past `LOGIN_RATE_LIMIT_WINDOW_SECONDS` matching **either** `identifier` **or** client IP (`X-Forwarded-For` first entry or `remote_addr`).
- When count ≥ `LOGIN_RATE_LIMIT_MAX` (default `10`), logs `login_rate_limited`, flashes wait time, and returns HTTP `429`.
- **Uniform Failure Response:** Wrong username/email and wrong password produce the exact same error message to prevent account enumeration.
- Successful login clears prior failed attempts for that identifier/IP.

### Immutable System Audit Trail (`db.audit_logs`)
- Append-only entries written via `log_audit_event(...)` (never stores passwords, hashes, secrets, or session tokens).
- Captures: `user_id`, `user_name`, `system_role`, `department_id`, `department_name`, `action`, `resource_type`, `resource_id`, `previous_state`, `new_state`, `remarks` (truncated to 500 chars), `ip_address`, `user_agent` (truncated to 200 chars), `timestamp` (UTC).
- Failures inside `log_audit_event` are safely swallowed so auditing never crashes a user workflow.
- Key logged actions include: `initial_super_admin_created`, `blocked_initial_setup_attempt`, `login`, `login_failed`, `login_blocked_inactive`, `login_rate_limited`, `logout`, `session_expired`, `password_changed`, `password_reset`, `user_created`, `user_updated`, `user_status_toggled`, `role_changed`, `dept_admin_appointed`, `dept_admin_revoked`, `dept_admin_official_notif_permission_changed`, `blocked_dept_admin_appointment`, `blocked_cross_department_member_creation`, `blocked_unauthorized_role_assignment`, `application_*`, `news_*`, `official_notification_*`, `notification_marked_read`, `notification_marked_unread`, `notifications_marked_all_read`, `unauthorized_access_attempt`, `unauthorized_profile_access`.

---

## 5. Input, HTML & File Security (`services/security_utils.py`)

### XSS Prevention (`sanitize_html`)
- Uses BeautifulSoup4 (`html.parser`) with a strict allowlist:
  - **Allowed tags:** `p`, `br`, `b`, `strong`, `i`, `em`, `u`, `s`, `strike`, `ul`, `ol`, `li`, `blockquote`, `h4`, `h5`, `h6`, `hr`, `a`, `span`.
  - **Decomposed completely** (with inner content): `script`, `style`, `iframe`, `object`, `embed`, `form`, `input`, `meta`, `link`, `svg`.
  - **Disallowed tags:** unwrapped safely (`tag.unwrap()`).
  - **Event handlers:** any `on*` attribute is stripped.
  - **Links (`<a>`):** `href` must start with `http://`, `https://`, or `/`; forces `rel="noopener noreferrer"` and `target="_blank"`.
  - **Spans (`<span>`):** `class` restricted to `[a-zA-Z0-9_\-\s]+`.
- Frontend global search & notifications JS in `base.html` also escapes strings via `escapeHtml()` (DOM `textContent` → `innerHTML`).

### ReDoS / Regex Injection Prevention (`escape_regex`)
- Strips, truncates to **120 chars**, and applies `re.escape()` before any user search string is embedded in a MongoDB `$regex`.

### File Upload Security (`validate_and_save_upload`)
Every uploaded file passes **all** checks before hitting disk:
1. **Extension allowlist:**
   - Applications: `pdf`, `docx`, `doc`, `xlsx`, `xls`, `png`, `jpg`, `jpeg`, `txt`
   - News images: `png`, `jpg`, `jpeg`, `webp`
   - News docs: `pdf`, `docx`, `doc`, `xlsx`, `xls`, `png`, `jpg`, `jpeg`, `txt`
   - Official Notifications: `pdf` **only**
2. **Filename normalization:** `werkzeug.utils.secure_filename()`, prefixed with 12-char UUID hex (`{uuid12}_{safe_orig}`).
3. **Exact byte size check:** rejects `0`-byte files and files exceeding the per-module max size.
4. **Magic-byte header verification (`validate_magic_bytes`):**
   - `pdf` → `%PDF-`
   - `png` → `\x89PNG\r\n\x1a\n`
   - `jpg`/`jpeg` → `\xff\xd8\xff`
   - `webp` → `RIFF` + `WEBP` in first 16 bytes
   - `docx`/`xlsx` → `PK\x03\x04` or `PK\x05\x06`
   - `doc`/`xls` → OLE2 (`\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1`), `{\rtf`, or `PK\x03\x04`
   - `txt` → rejects `\x00`, `MZ` (PE), and `\x7fELF` headers
5. **Path traversal protection:** canonical `os.path.realpath()` check confirms target resides strictly inside `upload_dir + os.sep`.

### Download / Stream Authorization (`safe_resolve_upload_path` + Object Checks)
- Rejects filenames containing `/`, `\`, `..`, or mismatching `os.path.basename`.
- Verifies target file belongs to the parent MongoDB record **and** verifies user authorization on every request:
  - `/applications/download/<app_id>/<filename>` → `can_access_application()`
  - `/news/download/<news_id>/<filename>` → `can_user_view_news()`
  - `/official-notifications/file/<id>` & `/download/<id>` → `can_user_view_official_notification()`
  - `/applications/notifications/open/<notif_id>` → checks notification ownership **plus** target application/news authorization before marking read and redirecting.

### Open-Redirect Protection
- On login, `?next=` is honored **only** if `next_page.startswith("/") and not next_page.startswith("//")`.
- Same check guards notification redirects in `open_notification()`.
- All state-changing forms & AJAX `POST` calls require a valid Flask-WTF CSRF token (`X-CSRFToken` header from `<meta name="csrf-token">`).
