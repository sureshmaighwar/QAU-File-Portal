# University File Management and Tracking System — Documentation

Complete technical and operational documentation for the **University File Management and Tracking System** (`Quaid-i-Azam University (QAU), Islamabad`), built with **Python 3**, **Flask**, **PyMongo**, **MongoDB Community Server**, **Bootstrap 5**, and **Jinja2**.

> **Scope:** Every Python module (`app.py`, `auth.py`, `config.py`, `create_super_admin.py`, `database.py`, `routes/*`, `services/*`), every HTML template (all 61 files), static assets (`static/css/style.css`, `static/js/main.js`), upload directories, `.env.example`, `.gitignore`, and `requirements.txt` are documented directly from source inspection.

---

## Documentation Index

| # | Document | What It Covers |
| :--- | :--- | :--- |
| 0 | **[README.md](./README.md)** | Project overview, tech stack, repository map, and quick start |
| 1 | **[01-setup-and-running.md](./01-setup-and-running.md)** | Prerequisites, `.env` variable-by-variable guide, MongoDB setup, first Super Admin setup, running the app, backup/restore, and troubleshooting |
| 2 | **[02-architecture-and-app.md](./02-architecture-and-app.md)** | `app.py` factory, blueprint registration, `before_request` / `after_request` hooks, `config.py`, `create_super_admin.py`, Jinja globals/context processor, error handlers |
| 3 | **[03-authentication-and-security.md](./03-authentication-and-security.md)** | `auth.py`, 6-role RBAC matrix, `scrypt` hashing, server-side sessions, login rate limiting, audit logs, HTML XSS sanitization, magic-byte upload checks, security headers |
| 4 | **[04-database-schema.md](./04-database-schema.md)** | `database.py`, ER diagram, all 19 MongoDB collections with fields, unique & compound indexes, atomic counters, academic sessions, backup & inspect tools |
| 5 | **[05-routes-reference.md](./05-routes-reference.md)** | Complete endpoint reference across all 10 blueprints + root/app routes (URLs, HTTP methods, decorators, parameters, responses, and `403` guard routes) |
| 6 | **[06-services-reference.md](./06-services-reference.md)** | Complete reference for all 15 service modules in `services/` (constants, function signatures, logic, return values) |
| 7 | **[07-workflows-and-roles.md](./07-workflows-and-roles.md)** | Visual Mermaid diagrams for application routing, HOD actions, reopen lock, Official News approval, Official Notifications (PDF), CSV import, and global search |
| 8 | **[08-templates-and-static.md](./08-templates-and-static.md)** | Complete inventory of all 61 Jinja2 templates (inheritance, includes, routes, legacy templates), `static/css/style.css`, `static/js/main.js`, inline scripts in `base.html`, and upload directories |
| 9 | **[09-notes-and-discrepancies.md](./09-notes-and-discrepancies.md)** | Codebase observations, doc mismatches (e.g., missing scripts mentioned in root `README.md`), `UPLOAD_FOLDER` vs `static/uploads`, legacy templates/helpers, and production notes |
| 10 | **[10-security-audit-and-attacks.md](./10-security-audit-and-attacks.md)** | Complete security audit & attack defense matrix (SQLi/NoSQLi, Phishing, Open Redirect, XSS, CSRF, IDOR, Clickjacking, Path Traversal, Uploads, Sessions, ReDoS, Info Disclosure) |
| 11 | **[11-url-encryption-and-deployment-fixes.md](./11-url-encryption-and-deployment-fixes.md)** | Local vs. Vercel UI root cause, authenticated URL encryption architecture, Vercel HTTP 500 file-upload fix (GridFS fallback), and automated test results |
| 10 | **[10-deployment-and-vercel-fix.md](./10-deployment-and-vercel-fix.md)** | Why Vercel returned `500` on file uploads, **MongoDB GridFS** fix, cloud-readiness updates (`dnspython`, `gunicorn`, `ProxyFix`, `/health`), and Vercel vs Render deployment guide |
| 11 | **[11-security-audit-and-protection.md](./11-security-audit-and-protection.md)** | Complete threat audit (NoSQL/SQL injection, phishing, clickjacking, XSS, CSRF, open redirect, session, IDOR), **Fernet encrypted URL tokens**, and vulnerabilities fixed |
| 12 | **[12-testing-and-test-cases.md](./12-testing-and-test-cases.md)** | 56 formal QA test cases, automated test suite (`tests/test_system.py`), Super Admin flow fix, and full `/p/<token>` URL path encryption guide |

---

## Project Snapshot

| Metric | Value |
| :--- | :--- |
| Backend Framework | Flask `>=3.0.0` (Application Factory + 10 Blueprints) |
| Database | MongoDB Community Server via PyMongo `>=4.6.0` |
| Auth & Forms | Flask-Login `>=0.6.3`, Flask-WTF `>=1.2.1`, Werkzeug `>=3.0.0` (`scrypt`) |
| HTML Sanitizer | BeautifulSoup4 `>=4.11.0` |
| Env Loader | python-dotenv `>=1.0.0` |
| Access Roles | 6 (`super_admin`, `hod`, `department_admin`, `faculty`, `staff`, `student`) |
| Member Categories | 3 (`Academic Staff`, `Administrative Staff`, `Student`) |
| Blueprints | 10 (`auth`, `super_admin`, `hod`, `department_admin`, `applications`, `news`, `official_notifications`, `faculty`, `staff`, `student`) |
| Service Modules | 17 active Python modules (+ `__init__.py`, including `storage_service.py` & `url_crypto.py`) |
| MongoDB Collections | 20 (19 indexed + `counters`) |
| HTML Templates | 61 Jinja2 templates (including 2 reusable partials & 4 unreferenced legacy templates) |
| Default Server URL | `http://127.0.0.1:5000` |

---

## Technology Stack

- **Backend:** Python 3 (tested on 3.12 per root README), Flask, PyMongo, Flask-Login, Flask-WTF, Werkzeug, python-dotenv, BeautifulSoup4.
- **Database:** MongoDB Community Server (`mongodb://127.0.0.1:27017/`, database `file_tracking_system`).
- **Frontend:** HTML5, CSS3, Bootstrap `5.3.3` (CDN), Bootstrap Icons `1.11.3` (CDN), Jinja2, Vanilla JS (`static/js/main.js` + inline JS in `templates/base.html`).

---

## Complete Repository Structure

```text
university-file-tracking-system/
├── .env.example                           # Environment variables template
├── .gitignore                             # Excludes secrets, venv, backups, uploads, logs
├── README.md                              # Root project overview
├── requirements.txt                       # Python dependencies
├── app.py                                 # Flask app factory, hooks, global APIs, error handlers (228 lines)
├── auth.py                                # Flask-Login User model, RBAC decorators, scrypt helpers (185 lines)
├── config.py                              # Environment-backed Config class (60 lines)
├── create_super_admin.py                  # Shared first-time Super Admin logic + CLI tool (248 lines)
├── database.py                            # MongoDB singleton, indexes, academic sessions, safeguard (308 lines)
├── routes/                                # Modular Flask Blueprints (10 blueprints + __init__.py)
│   ├── __init__.py
│   ├── application_routes.py              # /applications/* — file tracking, notifications, search, member profile (726 lines)
│   ├── auth_routes.py                     # /setup, /login, /logout, /api/session/keepalive, /change-password, /access-denied (272 lines)
│   ├── department_admin.py                # /department-admin/* — members, designations, CSV import, app ops (947 lines)
│   ├── faculty_routes.py                  # /faculty/* — dashboard & profile (91 lines)
│   ├── hod_routes.py                      # /hod/* — approvals, decisions, reopen, appoint/revoke admin, notif perm (396 lines)
│   ├── news_routes.py                     # /news/* — Official News feed, archive, approvals, manage, CRUD, API (683 lines)
│   ├── official_notification_routes.py    # /official-notifications/* — formal PDF circulars (397 lines)
│   ├── staff_routes.py                    # /staff/* — dashboard & profile (86 lines)
│   ├── student_routes.py                  # /student/* — dashboard & profile (88 lines)
│   └── super_admin.py                     # /super-admin/* — depts, HODs, read-only dirs/apps, audit logs (1067 lines)
├── services/                              # Business logic & utilities (15 modules + __init__.py)
│   ├── __init__.py
│   ├── account_service.py                 # Accounts, HOD/Dept Admin lifecycle, password reset, status toggles (1256 lines)
│   ├── application_service.py             # FTR IDs, routing, HOD actions, reopen, comments, history (1502 lines)
│   ├── audit_service.py                   # Immutable audit_logs + sliding-window login rate limiter (147 lines)
│   ├── backup_service.py                  # Timestamped JSON MongoDB backup CLI (44 lines)
│   ├── designation_service.py             # Categories, standard & custom department designations (239 lines)
│   ├── inspect_database.py                # CLI database inspection helper (42 lines)
│   ├── news_service.py                    # NEWS IDs, scoped queries, approval workflow, pin/archive, HTML sanitize (1193 lines)
│   ├── notification_service.py            # Personal persistent notifications with ownership checks (176 lines)
│   ├── official_notification_service.py   # NOT IDs, PDF circular permissions, visibility, pagination (556 lines)
│   ├── pagination_service.py              # MongoDB skip/limit, $facet aggregation, sequence pagination (138 lines)
│   ├── search_service.py                  # Global role-filtered 6-entity search & profile authorization (423 lines)
│   ├── security_utils.py                  # BeautifulSoup XSS sanitizer, regex escape, magic bytes, realpath checks (211 lines)
│   ├── session_service.py                 # Server-side MongoDB session tracking & timeouts (163 lines)
│   ├── student_import.py                  # Bulk CSV student validation, temp passwords, import report (339 lines)
│   └── validation.py                      # Name, email, phone, password, username, code, HOD eligibility, session (294 lines)
├── static/
│   ├── css/
│   │   └── style.css                      # Theme CSS (sidebar, navbar, cards, tables, badges, PDF viewer, mobile) (321 lines)
│   ├── js/
│   │   └── main.js                        # Sidebar toggle, alert auto-dismiss, table filter, confirm, pwd toggle (80 lines)
│   └── uploads/                           # Active runtime upload root (gitignored except .gitkeep)
│       └── .gitkeep                       # Subfolders created at runtime: applications/, news/, official_notifications/
├── templates/                             # 61 Jinja2 HTML templates (see 08-templates-and-static.md)
│   ├── base.html                          # Master layout + sidebar + global search + bell + session warning
│   ├── _pagination.html                   # Shared server-side pagination partial
│   ├── _dashboard_official_comms.html     # Shared dashboard KPI/recent PDF widget
│   ├── landing.html, login.html, setup_super_admin.html, change_password.html, access_denied.html
│   ├── notifications.html, search_results.html, member_profile.html
│   ├── errors/ (404.html, 500.html)
│   ├── applications/ (4 files)
│   ├── department_admin/ (12 files; 4 legacy unreferenced)
│   ├── faculty/ (2 files)
│   ├── hod/ (5 files)
│   ├── news/ (4 files)
│   ├── official_notifications/ (4 files)
│   ├── staff/ (2 files)
│   ├── student/ (2 files)
│   └── super_admin/ (13 files)
├── uploads/
│   └── .gitkeep                           # Configured in Config.UPLOAD_FOLDER but unused by active routes
└── docs/                                  # This documentation folder
```

---

## Quick Start (TL;DR)

```powershell
# 1. Virtual environment & dependencies
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Environment file (set a strong SECRET_KEY!)
Copy-Item .env.example .env

# 3. Ensure MongoDB is running (Admin PowerShell if needed)
Start-Service MongoDB

# 4. Run Flask app
python app.py

# 5. Open http://127.0.0.1:5000/setup to create the first Super Admin
#    (or run `python create_super_admin.py` before logging in)
```

For full details, see **[01-setup-and-running.md](./01-setup-and-running.md)**.
