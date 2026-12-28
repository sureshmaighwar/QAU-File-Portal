# University File Management and Tracking System

A secure, centralized, and full-featured **University File Management and Tracking System** built with **Python 3**, **Flask**, **PyMongo**, and local **MongoDB Community Server** for **Quaid-i-Azam University (QAU), Islamabad**.

The system establishes institutional organizational governance, user roles, department directories, physical/electronic file routing across university academic units, university-wide & department-level Official News & Announcements, persistent categorized notifications, server-side pagination across all lists, server-tracked session lifecycle management, immutable audit logging, and strict backend RBAC/object-level security.

---

## 1. Technology Stack

- **Backend:**
  - Python 3 (Tested on Python 3.12)
  - Flask (Application Factory & Modular Blueprints)
  - PyMongo (Official MongoDB Driver)
  - Flask-Login (Session & Role-based authentication)
  - Flask-WTF (Form validation & CSRF security tokens on forms and AJAX POST endpoints)
  - Werkzeug (Scrypt password hashing & secure filename normalization)
  - BeautifulSoup4 (Allowlist-based HTML sanitization against Stored XSS)
  - python-dotenv (Environment configuration)
- **Database:**
  - MongoDB Community Server (`mongodb://127.0.0.1:27017/`)
  - Database Name: `file_tracking_system`
  - Fully compatible with MongoDB Compass
- **Frontend:**
  - HTML5 & CSS3
  - Bootstrap 5 (Responsive desktop & mobile layouts)
  - Bootstrap Icons
  - Jinja2 (Templating engine with reusable `_pagination.html` component)
  - Vanilla JavaScript (Global search with debounce, multi-file preview with removal, CSRF-protected notification actions, session keepalive & expiry warning)

---

## 2. Six Distinct System Access Roles

The system strictly enforces **6 distinct system access roles** with clear backend role and department boundaries:

```
[Super Administrator]  (University-wide governance, departments, HOD appointments, University News, Audit Logs)
         │
         ├──> [Head of Department (HOD)]  (Sole app approval/forward/return/reject/reopen authority, appoints Dept Admin, Dept News & Approvals)
         │           │
         │           └──> [Department Admin]  (File ingestion, assign Faculty/Staff, Direct-to-HOD, Authorized Dept News)
         │                      │
         │                      ├──> [Faculty Member]  (Technical verification, member-to-member forward, Direct-to-HOD, News Submissions)
         │                      ├──> [Staff Member]    (Physical file handling, member-to-member forward, Direct-to-HOD, News Submissions)
         │                      └──> [Student]         (Initiates academic/clearance requests, views scoped Official News)
```

1. **Super Admin (`super_admin`):** University-wide governance. Creates departments, manages HOD appointments, tracks HOD succession history, views departmental rosters, monitors all applications university-wide in read-only mode (never sees confidential HOD notes), publishes/manages University-wide Official News, and inspects immutable System Audit Logs (`/super-admin/audit-logs`).
2. **Head of Department (`hod`):** Executive academic authority. Holds **sole decision authority** to approve, reject (mandatory reason), return to a selected member (mandatory instructions), or forward applications sequentially to another department; appoints/replaces the Department Admin; solely authorized to reopen closed applications with mandatory justification; views confidential notes; publishes Department Official News and reviews/approves/rejects/requests changes on Faculty & Staff news submissions.
3. **Department Admin (`department_admin`):** Appointed by HOD from Administrative Staff. Manages departmental members and custom designations, ingests incoming files, assigns/reassigns files to Faculty or Administrative Staff, or sends routine files directly to HOD. **Cannot** approve/reject applications, manually mark files completed, or forward files to other departments. Can manage Department Official News (cross-department targeting only if enabled by university configuration).
4. **Faculty Member (`faculty`):** Academic staff member who initiates requests, adds technical processing remarks, forwards files to department colleagues, and **submits processed files directly to the HOD for approval** (bypassing Department Admin). Can create and submit Department News proposals for HOD approval.
5. **Staff Member (`staff`):** Administrative staff member who initiates requests, manages physical file coordination, adds processing remarks, forwards files to department colleagues, and **submits processed files directly to the HOD for approval**. Can create and submit Department News proposals for HOD approval.
6. **Student (`student`):** Enrolled university student who initiates applications, tracks progress in real-time, downloads authorized endorsements, and views scoped University and Department Official News.

---

## 3. Department Member Management Architecture

### A. Three Clean Member Categories
1. **Academic Staff:** Lecturers, Assistant Professors, Associate Professors, Professors, Visiting Faculty.
2. **Administrative Staff:** Department Coordinators, Office Assistants, Clerks, Office Superintendents.
3. **Student:** BS Students, MS Students, MPhil Students, PhD Students.

*Non-essential staff (cleaners, security guards, gatekeepers, peons, office boys) are excluded.*

### B. Category-Dependent Dynamic Designations

| Member Category | Standard Designations |
| :--- | :--- |
| **Academic Staff** | Lecturer, Assistant Professor, Associate Professor, Professor, Visiting Faculty |
| **Administrative Staff** | Department Coordinator, Office Assistant, Clerk, Office Superintendent |
| **Student** | BS Student, MS Student, MPhil Student, PhD Student |

### C. Custom Department Designations
- Department Admins can register custom designations specific to their department (e.g., *Senior Network Engineer* for Computer Science, *Data Center Manager* for IT).
- Stored in `custom_designations` in MongoDB and linked strictly to that department.
- Custom designations never grant elevated permissions: security is governed strictly by the 6 system roles.

---

## 4. Confirmed Application Workflows

### A. Department Admin Workflow
When an incoming application arrives at a department desk, the Department Admin has clear, authorized actions:
1. **Assign to Academic Faculty:** Selects a faculty member from the department roster to perform academic or technical review.
2. **Assign to Administrative Staff:** Selects an administrative staff member for operational, physical file, or clearance processing.
3. **Send Directly to HOD:** Routes routine applications directly to the Head of Department.
4. **Authorized Reassignment:** Reassigns an already-assigned file to another department member; previous responsible person is archived in history and transitioned to read-only access.
- *Strict Boundary Enforcement:* Department Admin cannot manually mark a file as completed/closed and cannot initiate cross-department forwarding (both enforced on backend routes/services).

### B. Faculty and Staff Workflow
Assigned Faculty and Staff members perform active processing tasks on their designated files:
1. **Record Processing Remarks:** Records technical, laboratory, or clearance verification notes in the file's permanent record.
2. **Forward to Colleague in Same Department (Member-to-Member Forwarding):**
   - Transfers active responsibility directly to another Faculty or Staff member within the same department.
   - Previous member transitions to read-only access while preserving remarks and audit history.
3. **Send Directly to HOD:** Once verification is complete, submits the file directly to the Head of Department for formal decision (bypassing Department Admin).

### C. Head of Department (HOD) Four Distinct Actions
1. **Approve Application:** If the current department is the final destination department (or same-department application), approval **automatically completes and closes** the application (`status = "closed"`, `is_closed = True`, `final_decision = "approved"`).
2. **Forward to Next Department:** For sequential cross-department requests, the HOD approves for the current department, updates `current_department_id` to the target department, clears existing member assignments, sets `status = "forwarded"`, and notifies the receiving Department Admin and HOD.
3. **Return for Revision:** Selects any Faculty or Administrative Staff member from the concerned department (or original applicant) with **mandatory revision instructions**. Application remains open (`status = "returned"`, `is_closed = False`).
4. **Reject Application:** Requires a **mandatory rejection reason** and immediately **closes and locks** the application (`status = "closed"`, `is_closed = True`, `final_decision = "rejected"`).

### D. Sequential Cross-Department Routing & Reopen Lock
- **Strictly Sequential Routing:** Applications route department-by-department (`FTR-YYYY-XXXXX` preserved across all hops). Parallel forwarding is disallowed.
- **Automatic Read-Only Lock:** Closed files block all mutations (editing, comments, assignments, forwarding, decisions) on both backend and frontend.
- **HOD-Only Reopen:** Only an authorized HOD can reopen a closed file with mandatory justification stored in `application_history` and internal comments.

---

## 5. Official News & Announcements Module

A complete role-scoped Official News system (`/news/`) integrated into the main sidebar and top notification workflow.

### A. Two News Types & Sequential IDs
- **University News (`news_type = "university"`):** Published directly university-wide by **Super Admin** (target scope: `entire_university`, or specific `selected_departments`).
- **Department News (`news_type = "department"`):** Scoped to a specific origin department (`own_department`) or multi-department selection (`selected_departments`), published directly by **HOD** or authorized **Department Admin**, or proposed by **Faculty / Staff** for HOD review.
- Every news record receives a sequential unique identifier (`NEWS-YYYY-XXXXX`).

### B. Categories, Priorities & Metadata
- **Categories:** `General Announcement`, `Examination`, `Admissions`, `Academic Notice`, `Events`, `Holidays`, `Faculty Notice`, `Student Notice`, `Administrative Notice`, `Workshops and Seminars`, `Other`.
- **Priority Levels:** `Normal`, `Important`, `Urgent`.
- **Status Lifecycle:** `draft`, `pending_approval`, `changes_requested`, `published`, `rejected`, `archived`.
- **Supports:** Featured image (`JPG/PNG/GIF/WEBP`, max 5 MB), supporting attachments (`PDF/DOC/DOCX/XLSX/TXT/JPG/PNG`, max 10 MB per file), optional publish date, optional expiry date (auto-archives expired published notices cleanly from the live feed), and **Pin** support (`is_pinned` keeps important notices first in feeds).

### C. Target Audience & Designation Filtering (Backend Enforced)
News visibility is enforced directly in MongoDB backend queries—never merely hidden in templates:
- `All Department Members`
- Category targeting: `Student`, `Academic Staff`, `Administrative Staff`
- Optional **Target Designations** filter (e.g., `BS Student`, `Assistant Professor`, `Office Assistant`) so only matching members within target departments can see or open the announcement.

### D. Faculty / Staff Submission -> HOD Approval Workflow
1. Faculty or Staff creates a Department News proposal as `draft` or submits directly (`pending_approval`) via `/news/create` or `/news/submit/<news_id>`.
2. Only `draft`, `pending_approval` notifications go to the concerned Department HOD (`news` category notification).
3. In `/news/approvals`, the Department HOD can inspect proposals and take one of three actions (`/news/review/<news_id>`):
   - **Approve & Publish** (HOD may optionally refine category, priority, target scope, or target audiences before publishing)
   - **Request Changes** (mandatory review remarks; author edits via `/news/edit/<news_id>` and resubmits)
   - **Reject** (mandatory rejection reason; archived in immutable `news_history`)
4. Once `published`, scoped notifications are dispatched **only** to users matching both the target department scope and target audience/designations.

### E. Rich Description XSS Sanitization
- Descriptions accept basic formatting HTML tags (`p`, `br`, `b`, `strong`, `i`, `em`, `u`, `s`, `strike`, `ul`, `ol`, `li`, `blockquote`, `h4`-`h6`, `hr`, `a`, `span`).
- `services/security_utils.py` sanitizes all HTML with **BeautifulSoup** using an allowlist of tags/attributes, stripping `<script>`, `<iframe>`, `on*` event handlers, and `javascript:`/`data:` URLs before saving to MongoDB.

---

## 6. Persistent Categorized Notification System

Stored permanently in MongoDB (`notifications` collection) with strict `user_id` ownership checks.

### A. Categories & Persistence
- **`application`:** File tracking lifecycle events (received, assigned, reassigned, forwarded, HOD approval needed, HOD decision, returned, closed, reopened).
- **`news`:** Official News lifecycle events (submission pending HOD review, HOD review decision, newly published scoped news).
- **Unread Counter & Dropdown:** Top navbar badge displays exact live unread count from MongoDB (`GET /applications/api/notifications`), with interactive dropdown category badges (`Application` / `Official News`), loading/error states, and CSRF-protected **Mark All as Read**.
- **Dedicated Notifications Center (`/applications/notifications`):**
  - Server-side paginated list with **Status filters** (`All` / `Unread` / `Read`) and **Category filters** (`All Categories` / `Applications` / `Official News`).
  - Individual **Mark Read** (`POST /applications/api/notifications/read/<notif_id>`) and **Mark Unread** (`POST /applications/api/notifications/unread/<notif_id>`) actions.
- **Authorized Redirect Guard (`/applications/notifications/open/<notif_id>`):** Verifies both notification ownership (`user_id == current_user`) AND current access eligibility on the referenced application or news document before marking read and redirecting.

---

## 6B. Official Notifications Module (Formal PDF Circulars)

Completely separate from **Official News & Announcements** and **Personal Notifications**, providing formal university and departmental PDF notification documents (`NOT-YYYY-XXXXX`):

- **Creation & Publishing Permissions:**
  - **Super Admin:** Publishes **University-Wide** or **Selected Departments** notifications directly and manages those documents.
  - **HOD:** Publishes **Department** notifications for their own department only (blocked from university-wide scope).
  - **Department Admin:** Can create and directly publish departmental notifications **only after prior HOD authorization** on the department record (`/hod/official-notification-permission`). Replacing a Department Admin automatically resets delegated permission.
  - **Faculty, Staff & Students:** View and download authorized documents only (creating/editing/archiving returns `403`).
- **Simple PDF Creation & Security:**
  - Creation form (`/official-notifications/create`) requires only **Subject** and **Upload Notification (PDF)** (plus target scope for Super Admin).
  - Enforces `.pdf` extension, `%PDF-` magic-byte header verification, and **10 MB max file size** (`Config.MAX_OFFICIAL_NOTIFICATION_SIZE`), storing files safely under `static/uploads/official_notifications` with UUID filenames and canonical `realpath` validation.
  - Metadata edits (`/official-notifications/edit/<notification_id>`) preserve the existing uploaded PDF if no replacement PDF is supplied.
- **Embedded PDF Viewer, Print & Download:**
  - Opening `/official-notifications/view/<notification_id>` renders the authentic original PDF inline via `/official-notifications/file/<notification_id>` preserving letterhead, stamps, and signatures, with **Print PDF**, **Download PDF**, **Open Raw PDF**, and browser fallback options.
  - Backend authorization checks run independently on list queries, detail pages, inline PDF streams, and attachment downloads.
- **Archiving & Global Search:**
  - Managers archive/restore historical documents via CSRF-protected `POST /official-notifications/archive/<notification_id>`.
  - **Global Search (`/applications/api/search` & `/applications/search`)** searches across all **6 categories** (`Applications`, `Official Notifications`, `Official News`, `Students`, `Faculty`, `Administrative Staff`), with clickable authorized member profiles (`/applications/member/<user_id>`), strict student privacy enforcement, and escaped ReDoS-safe regex matching.

---

## 7. Server-Side Backend Pagination

All major listings across the entire application use real MongoDB `skip()` / `limit()` pagination via `services/pagination_service.py` and shared template `templates/_pagination.html`:
- **Query Parameters:** `?page=1&page_size=10&sort=...&q=...` (allowed `page_size`: `10`, `20`, `50`, `100`)
- **Clamping & Safety:** Out-of-range, zero, negative, or non-integer page numbers safely clamp between `1` and `total_pages`. Existing query parameters (search, department, status, category, sort) are preserved across page changes.
- **Paginated Modules:**
  - Applications (`My Requests`, `Assigned to Me`, `Department Applications`, `HOD Applications`, `HOD Pending Approvals`, `Super Admin Applications`)
  - Directories (`Departments`, `HODs`, `HOD History`, `Faculty`, `Students`, `All Members`, `Department Members`)
  - Official News (`Live Feed`, `Archive`, `My Submissions`, `Pending Approvals`, `Manage News`)
  - Official Notifications (`/official-notifications/`)
  - Notifications Center (`/applications/notifications`)
  - Global Search Results (`/applications/search`)
  - System Audit Logs (`/super-admin/audit-logs`)

---

## 8. Session Management, Rate Limiting & Security Architecture

### A. Server-Side Session Lifecycle (`db.user_sessions`)
- **Session Fixation Prevention:** On every successful login, any existing Flask session is cleared (`session.clear()`) and a fresh cryptographic `session_token` is issued and persisted in MongoDB `user_sessions`.
- **Enforced Backend Timeouts:** Every authenticated request validates the token in `@app.before_request`:
  - **Idle Timeout:** `IDLE_TIMEOUT_MINUTES` (default `30` minutes) since `last_activity_at`.
  - **Absolute Session Lifetime:** `ABSOLUTE_SESSION_HOURS` (default `12` hours) since `created_at`.
  - Expired or revoked sessions are immediately logged out and redirected to `/login`.
- **Keepalive & UI Warning Banner:** Logged-in pages warn 2 minutes prior to idle timeout and offer an interactive **Stay Logged In** button (`POST /api/session/keepalive`).
- **Immediate Revocation:** Logout (`/logout`), password change (`/change-password`), admin password reset, and user deactivation immediately revoke active tokens in `user_sessions`.

### B. Security Hardening & Audit Trail
- **Cookie Security:** `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE=Lax`, configurable `SESSION_COOKIE_SECURE` (`True` recommended behind HTTPS).
- **Cache Control & Security Headers:** Responses for authenticated users and `/login` / `/change-password` / `/logout` set `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`, `Pragma: no-cache`, `Expires: 0` (prevents browser Back button showing protected pages after logout), plus `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy`.
- **Login Rate Limiting (`db.login_attempts`):** Configurable window & attempt limit (`LOGIN_RATE_LIMIT_MAX=10`, `LOGIN_RATE_LIMIT_WINDOW_SECONDS=300`), tracking username + client IP and returning HTTP `429` when exceeded.
- **File Upload & Download Security:** Extension allowlists, magic-byte file signature checks (`validate_magic_bytes`), per-type size limits (`10 MB` app files / news docs, `5 MB` news images), UUID filename prefixes, canonical `realpath` traversal prevention, and **strict object-level IDOR authorization** on `/applications/download/...` and `/news/download/...`.
- **ReDoS Prevention:** All user search queries passed into MongoDB `$regex` are sanitized with `re.escape()` (`escape_regex`).
- **Comment Privacy:** Public vs Internal (department-only) vs Confidential (HOD-only of current/concerned department) enforced at backend query and submission levels.
- **Immutable System Audit Logs (`db.audit_logs`):** Logs authentication events, password changes, user/HOD/department management, application workflow actions, news approvals/status changes, unauthorized attempts, and rate-limit blocks. Inspectable by Super Admin at `/super-admin/audit-logs`.

### C. Production HTTPS Deployment Notes
Before deploying to production:
1. Generate a high-entropy `SECRET_KEY` (never use the development fallback) in `.env`.
2. Run behind a reverse proxy (Nginx / IIS / Caddy) terminating TLS/HTTPS.
3. Set `FLASK_DEBUG=False` and `SESSION_COOKIE_SECURE=True` in `.env`.
4. Ensure MongoDB authentication and network binding (`127.0.0.1` or private subnet) are locked down.

---

## 9. Key New & Updated Routes / APIs

| Module | Endpoint | Methods | Purpose |
| :--- | :--- | :--- | :--- |
| **Auth** | `/setup` | `GET, POST` | First-time Super Admin creation (auto-locks permanently after 1st user) |
| **Auth** | `/api/session/keepalive` | `POST` | Refreshes active server-side session idle timer |
| **News** | `/news/` | `GET` | Scoped Official News feed (search, category, priority, pagination) |
| **News** | `/news/archive` | `GET` | Scoped archived & expired notices feed |
| **News** | `/news/my-submissions` | `GET` | Author's drafts, pending, changes requested & reviewed submissions |
| **News** | `/news/approvals` | `GET` | HOD queue for pending Faculty/Staff news submissions |
| **News** | `/news/manage` | `GET` | Management view for Super Admin / HOD / Dept Admin |
| **News** | `/news/create` | `GET, POST` | Create & publish directly (authorized roles) or submit for approval |
| **News** | `/news/view/<news_id>` | `GET` | Detailed news view + attachments + audit timeline (scoped access) |
| **News** | `/news/edit/<news_id>` | `GET, POST` | Edit draft/changes requested/permitted active news |
| **News** | `/news/submit/<news_id>` | `POST` | Submit draft or revised proposal to HOD |
| **News** | `/news/review/<news_id>` | `POST` | HOD Approve & Publish / Request Changes / Reject |
| **News** | `/news/pin/<news_id>` | `POST` | Toggle pin priority on feed |
| **News** | `/news/status/<news_id>` | `POST` | Archive or Republish news item |
| **News** | `/news/download/<news_id>/<filename>` | `GET` | Authorized download for news attachment or image |
| **News** | `/news/api/feed` | `GET` | JSON paginated news feed endpoint |
| **Notifications** | `/applications/api/notifications` | `GET` | JSON recent notifications + backend unread count |
| **Notifications** | `/applications/notifications` | `GET` | Paginated Notifications Center with status & category filters |
| **Notifications** | `/applications/notifications/open/<notif_id>` | `GET` | Ownership & target auth check, mark read, safe redirect |
| **Notifications** | `/applications/api/notifications/read/<notif_id>` | `POST` | Mark single owned notification read |
| **Notifications** | `/applications/api/notifications/unread/<notif_id>` | `POST` | Mark single owned notification unread |
| **Notifications** | `/applications/api/notifications/read-all` | `POST` | Mark all owned notifications read |
| **Official Notifications** | `/official-notifications/` | `GET` | Scoped Official Notifications list (search, scope, dept, date, pagination) |
| **Official Notifications** | `/official-notifications/create` | `GET, POST` | Publish PDF notification (Super Admin / HOD / HOD-authorized Dept Admin) |
| **Official Notifications** | `/official-notifications/view/<id>` | `GET` | Dedicated original PDF viewer with Print & Download controls |
| **Official Notifications** | `/official-notifications/file/<id>` | `GET` | Authorized inline PDF stream (`application/pdf`) |
| **Official Notifications** | `/official-notifications/download/<id>` | `GET` | Authorized original PDF download with audit log |
| **Official Notifications** | `/official-notifications/edit/<id>` | `GET, POST` | Edit metadata while preserving uploaded PDF |
| **Official Notifications** | `/official-notifications/archive/<id>` | `POST` | Archive or restore official notification |
| **HOD Governance** | `/hod/official-notification-permission` | `POST` | Grant or revoke Dept Admin Official Notification publishing permission |
| **Directory Profiles** | `/applications/member/<user_id>` | `GET` | Role-authorized member profile detail page from Global Search |
| **Super Admin** | `/super-admin/audit-logs` | `GET` | Paginated & filterable immutable System Audit Log viewer |

---

## 10. MongoDB Collections

- Core Collections: `departments`, `users`, `hod_history`, `custom_designations`, `applications`, `application_history`, `application_comments`, `counters`
- Enhanced / New Collections:
  - `notifications` — personal alerts (`user_id`, `category` (`application` | `news`), `event_type`, `reference_id`, `is_read`, `read_at`, `created_at`)
  - `official_notifications` — formal PDF circulars (`notification_id`, `subject`, `pdf_file`, `scope`, `department_id`, `target_department_ids`, `uploaded_by_id`, `publisher_role`, `status`, `upload_date`)
  - `news` — Official News records (`news_id`, `news_type`, `target_scope`, `target_department_ids`, `target_audiences`, `target_designations`, `status`, `is_pinned`, `publish_date`, `expiry_date`, `featured_image`, `attachments`)
  - `news_history` — Audit trail of news creations, edits, submissions, HOD reviews, pins, and status changes
  - `user_sessions` — Server-side active/revoked session registry (`session_token`, `user_id`, `created_at`, `last_activity_at`, `expires_at`, `is_active`, `revoked_reason`)
  - `login_attempts` — Login throttling records by username and IP
  - `audit_logs` — Immutable university-wide security & operational audit trail

---

## 11. Setup & Execution Instructions

### A. Prerequisites
1. **Python 3.10+** (Tested on Python 3.12).
2. **Local MongoDB Community Server** running on `mongodb://127.0.0.1:27017/`.
   - Windows Service: `Start-Service MongoDB` in PowerShell.

### B. Environment & Dependencies
```powershell
# Create & activate virtual environment (optional)
python -m venv venv
.\venv\Scripts\Activate.ps1

# Install requirements
pip install -r requirements.txt

# Configure environment variables (copy .env.example to .env and set SECRET_KEY)
Copy-Item .env.example .env
```

Key `.env` configuration options (see `.env.example`):
- `SECRET_KEY` — cryptographic Flask session secret
- `MONGO_URI` / `DATABASE_NAME` — MongoDB connection string and database name
- `FLASK_DEBUG` — keep `False` in production
- `SESSION_COOKIE_SECURE` — set `True` behind HTTPS
- `IDLE_TIMEOUT_MINUTES` (`30`) & `ABSOLUTE_SESSION_HOURS` (`12`)
- `LOGIN_RATE_LIMIT_MAX` (`10`) & `LOGIN_RATE_LIMIT_WINDOW_SECONDS` (`300`)
- `MAX_CONTENT_LENGTH_MB` (`25`)

### C. Start Application & First Super Admin Setup (Clean Production Ready)
> The active MongoDB database starts with **zero users and zero departments**—no hardcoded or default Super Admin accounts exist, and **public registration (`/register`) is disabled**. Demo seeders **never** run automatically when Flask starts.

1. Start the Flask application:
```powershell
python app.py
```
2. Open **`http://127.0.0.1:5000/`** (or **`http://127.0.0.1:5000/setup`**) in your browser and fill in:
   - **Full Name**
   - **Email**
   - **Password** & **Confirm Password** (min 8 chars with uppercase, lowercase, and a number)
   *(Alternatively, run the CLI setup before starting Flask: `python create_super_admin.py`)*
3. Once the first Super Admin is saved (hashed via `scrypt`), **`/setup` and `create_super_admin.py` automatically disable themselves (`403 Forbidden`)**.
4. Log in normally at **`http://127.0.0.1:5000/login`** using your newly created email (or username) and password.

### D. Create Departments & Real University Members
1. Sign in as **Super Admin** -> open **Departments** -> click **Add Department** to create your university departments (e.g., Computer Science, Chemistry, etc.).
2. Open **Heads of Department (HODs)** -> create or assign an HOD account for each department.
3. Log in as a department's **HOD** -> open **Department Admin** (`/hod/appoint-admin`) to appoint an Administrative Staff member as Department Admin (and optionally authorize them to publish **Official Notifications** directly).
4. **HOD / Department Admin** can now add real Faculty (`Academic Staff`), Administrative Staff, and Students (individually or via CSV import at `/department-admin/students/import-csv`).

### E. Optional Demo Seed Scripts (Manual Only, Safeguarded)
None of the demo seeders execute automatically on startup, and all three refuse to run against `FLASK_ENV=production` or the live database unless `--allow-demo-seed` (or `ALLOW_DEMO_SEED=true`) is explicitly passed:

| Script | Behavior & Scope | Data Created |
| :--- | :--- | :--- |
| `seed_database.py` | **DESTRUCTIVE** — clears non-lookup collections and inserts a full dummy university dataset (blocked on live DB unless `--allow-demo-seed` is passed) | 5 QAU Departments, 81 demo users (Super Admin, HODs, Admins, Faculty, Staff, Students), 2 sample applications (`FTR-2026-00001`, `FTR-2026-00002`), and 5 demo news items |
| `seed_news_demo.py` | **INCREMENTAL** — adds missing demo Official News records without deleting users or apps (safeguarded by `--allow-demo-seed`) | 5 sample Official News & Announcements |
| `seed_official_notifications_demo.py` | **INCREMENTAL** — generates 4 sample PDF circulars in `static/uploads/official_notifications/` (safeguarded by `--allow-demo-seed`) | 4 sample Official Notifications |

```powershell
# Example: Only if you explicitly want to populate a non-production dev database with demo data:
python seed_database.py --allow-demo-seed
```

### F. Run Automated Test Suite Safely
```powershell
python run_tests.py
```
### G. Database Backup & Restoration (Windows PowerShell)
- **Create a Timestamped JSON Backup:**
```powershell
python services/backup_service.py
```
Creates `backups/mongodb_backup_YYYYMMDD_HHMMSS.json` preserving all collections, ObjectIds, and datetimes via `bson.json_util`. Backups are excluded from Git via `.gitignore`.
- **Restore from Backup:**
```powershell
python -c "import json; from bson import json_util; from database import get_db; db=get_db(); data=json.load(open('backups/YOUR_BACKUP_FILE.json', encoding='utf-8')); [ (db[c].delete_many({}), db[c].insert_many(json_util.loads(json.dumps(docs)))) for c, docs in data['collections'].items() if docs ]"
```

### H. Git Configuration & `.gitignore`
The project includes a production-ready [`.gitignore`](.gitignore) protecting secrets and local files without ignoring source code, templates, or `static/css/` & `static/js/` assets:
- Ignored: `.env`, `.env.*` (keeping `.env.example`), `__pycache__/`, `*.py[cod]`, `venv/`, `.venv/`, `*.log`, `backups/`, `uploads/*`, `static/uploads/**` (keeping `.gitkeep`), `htmlcov/`, `.coverage`, OS/IDE metadata.
- Initialize & review before committing:
```powershell
git init
git status
```
- **If sensitive or local files were ever accidentally tracked in Git**, untrack them safely without deleting your local files on disk:
```powershell
git rm --cached .env
git rm -r --cached backups/ static/uploads/
git commit -m "chore: untrack local secrets, backups, and uploaded files"
```
