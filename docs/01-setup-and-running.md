# 01 — Environment Setup & Running Guide

Step-by-step guide to configuring `.env`, installing dependencies, running MongoDB, initializing the first Super Admin, running the Flask app, creating backups, and deploying securely.

---

## 1. Prerequisites

| Requirement | Details |
| :--- | :--- |
| **Python** | Python **3.10+** (root README notes tested on Python **3.12**) |
| **MongoDB** | **MongoDB Community Server** running locally on `mongodb://127.0.0.1:27017/` (or reachable URI) |
| **pip / venv** | Standard Python package manager & virtual environment module |
| **Browser** | Modern browser (Chrome / Edge / Firefox) — Bootstrap 5 & Icons load from CDN |
| **Optional Tool** | MongoDB Compass for inspecting `file_tracking_system` visually |

---

## 2. Clone / Open & Install Dependencies (Windows PowerShell)

```powershell
# Navigate to the project root
cd C:\Users\sures\Documents\Project\QUA\university-file-tracking-system

# Create virtual environment
python -m venv venv

# Activate virtual environment
.\venv\Scripts\Activate.ps1

# (If PowerShell blocks script activation, run once for current user:)
# Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned

# Install all dependencies
pip install -r requirements.txt
```

### Dependencies in `requirements.txt`

| Package | Version Constraint | Purpose |
| :--- | :--- | :--- |
| `Flask` | `>=3.0.0` | Web framework, app factory, blueprints, Jinja2 templates |
| `pymongo` | `>=4.6.0` | MongoDB driver & ObjectId/index/aggregation support |
| `Flask-Login` | `>=0.6.3` | Session user loading, `@login_required`, `current_user` |
| `Flask-WTF` | `>=1.2.1` | Global `CSRFProtect` for HTML forms & AJAX `POST` calls |
| `Werkzeug` | `>=3.0.0` | `scrypt` password hashing & `secure_filename()` |
| `python-dotenv` | `>=1.0.0` | Loads `.env` into `os.environ` inside `config.py` |
| `beautifulsoup4` | `>=4.11.0` | Allowlist-based HTML sanitization against Stored XSS |

---

## 3. `.env` Setup Guide (Every Variable Explained)

Copy the template file to create your local `.env`:

```powershell
Copy-Item .env.example .env
```

> **Security:** `.env` is ignored by `.gitignore`. Never commit `.env` or real secrets to Git.

### Variables from `.env.example`

```dotenv
# Environment Variables Configuration
SECRET_KEY=replace_with_a_secure_random_secret
MONGO_URI=mongodb://127.0.0.1:27017/
DATABASE_NAME=file_tracking_system
FLASK_DEBUG=False

# Session Security & Timeouts
SESSION_COOKIE_SECURE=False
SESSION_COOKIE_SAMESITE=Lax
IDLE_TIMEOUT_MINUTES=30
ABSOLUTE_SESSION_HOURS=12

# Rate Limiting & Uploads
LOGIN_RATE_LIMIT_MAX=10
LOGIN_RATE_LIMIT_WINDOW_SECONDS=300
MAX_CONTENT_LENGTH_MB=25
```

| Variable | Default in `config.py` | Type | Purpose & Recommendation |
| :--- | :--- | :--- | :--- |
| `SECRET_KEY` | Random per-process (`secrets.token_hex(32)`) | String | Signs Flask session cookies & CSRF tokens. **Must be set** to a strong static secret; otherwise every server restart logs out all users and invalidates CSRF tokens. |
| `MONGO_URI` | `mongodb://127.0.0.1:27017/` | String | PyMongo connection string. Add credentials / replica set options for remote or authenticated MongoDB. |
| `DATABASE_NAME` | `file_tracking_system` | String | Target MongoDB database name. Use a separate name (e.g. `file_tracking_system_test`) for testing. |
| `FLASK_DEBUG` | `False` | Bool (`1`/`true`/`yes`) | Enables Flask debug mode in `app.run(...)`. **Always keep `False` in production.** |
| `SESSION_COOKIE_SECURE` | `False` | Bool (`1`/`true`/`yes`) | Sends session cookie over HTTPS only. Keep `False` for `http://127.0.0.1:5000`; **set `True` behind HTTPS in production.** |
| `SESSION_COOKIE_SAMESITE` | `Lax` | String | Cookie `SameSite` policy (`Lax` or `Strict`). `Lax` is recommended for normal browser navigation. |
| `IDLE_TIMEOUT_MINUTES` | `30` | Int | Server-side inactivity timeout enforced on `db.user_sessions` by `@app.before_request`. UI warns 2 minutes before expiry. |
| `ABSOLUTE_SESSION_HOURS` | `12` | Int | Maximum total lifetime of a single login session (`PERMANENT_SESSION_LIFETIME` & `user_sessions.expires_at`). |
| `LOGIN_RATE_LIMIT_MAX` | `10` | Int | Maximum failed login attempts allowed per identifier or client IP inside the sliding window. |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `300` | Int | Rate-limit sliding window duration in seconds (`300` = 5 minutes). |
| `MAX_CONTENT_LENGTH_MB` | `25` | Int | Maximum total HTTP request upload size in MB (Flask returns `413` if exceeded). Individual file caps are hardcoded in `config.py`. |

### Additional Environment Variables Checked in Code

These are **not** listed in `.env.example`, but are read in source files:

| Variable | Where Read | Purpose |
| :--- | :--- | :--- |
| `DEV_EPHEMERAL_KEY` | `config.py` | Optional dev-only fallback secret when `SECRET_KEY` is unset or left as the placeholder string. |
| `FLASK_ENV` / `APP_ENV` | `database.py` (`enforce_demo_seed_safeguard`) | If set to `production`, blocks any script calling the demo-seed safeguard. |
| `ALLOW_DEMO_SEED` | `database.py` (`enforce_demo_seed_safeguard`) | Set to `1`/`true`/`yes` to allow demo seeding on non-production, non-test databases. |

### Hardcoded Upload Size Limits in `config.py`

| Constant | Limit | Used For |
| :--- | :--- | :--- |
| `MAX_APPLICATION_FILE_SIZE` | `10 MB` (`10 * 1024 * 1024`) | Each application attachment |
| `MAX_NEWS_IMAGE_SIZE` | `5 MB` (`5 * 1024 * 1024`) | Official News featured image |
| `MAX_NEWS_ATTACHMENT_SIZE` | `10 MB` (`10 * 1024 * 1024`) | Each Official News supporting document |
| `MAX_OFFICIAL_NOTIFICATION_SIZE` | `10 MB` (`10 * 1024 * 1024`) | Official Notification PDF circular |

### Generating a Secure `SECRET_KEY`

Run this in PowerShell and paste the output into `SECRET_KEY=` in `.env`:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

---

## 4. Start Local MongoDB Community Server

On Windows, verify or start the MongoDB service:

```powershell
# Check status
Get-Service MongoDB

# Start service (run PowerShell as Administrator if permission denied)
Start-Service MongoDB
```

Alternatively: press `Win + R`, type `services.msc`, locate **MongoDB Server**, and click **Start**.

> If MongoDB is not running when you start Flask, `app.py` prints a `[CRITICAL]` banner with startup instructions and continues starting routes, though DB-backed endpoints will fail until MongoDB is reachable.

---

## 5. Run the Application

```powershell
# Make sure your venv is active
.\venv\Scripts\Activate.ps1

# Start Flask server
python app.py
```

### Runtime Details (`app.py`)

- Binds to **`http://127.0.0.1:5000`**
- Runs with `debug=Config.FLASK_DEBUG`
- Runs with `use_reloader=False` (explicitly set to prevent Windows `OSError [WinError 10038]` socket teardown issues during reload cycles)
- On startup inside `app.app_context()`:
  1. Checks MongoDB connectivity via `check_mongo_connection()`
  2. Runs `init_db_indexes(db)` to create all unique/lookup/compound indexes and seed the default 12 `academic_sessions` (`Fall 2024` through `Spring 2030`) if empty
  3. Backfills `category: "application"` on any legacy `notifications` documents missing a `category` field

---

## 6. First-Time Super Admin Setup

A fresh database starts with **zero users and zero departments**. There are **no default credentials** and **no public registration route**.

You can create the first Super Admin in **either** of two ways (both call `register_first_super_admin()` in `create_super_admin.py`):

### Option A — Web Setup UI (Recommended)

1. Start the app with `python app.py`.
2. Open **`http://127.0.0.1:5000/`** (or **`http://127.0.0.1:5000/setup`**).
3. Fill in:
   - **Full Name** (letters/spaces/dots/hyphens/apostrophes, 2–100 chars)
   - **Email** (valid unique email; username is auto-derived from the local part)
   - **Password** & **Confirm Password** (min 8 chars, at least 1 uppercase, 1 lowercase, 1 digit)
4. Submit. The system hashes the password with `scrypt`, inserts the `super_admin` user, writes an `initial_super_admin_created` audit log, and **permanently disables `/setup` (`403 Forbidden`)**.
5. Log in at **`http://127.0.0.1:5000/login`** with your email or auto-generated `@username`.

### Option B — Interactive CLI Setup

```powershell
python create_super_admin.py
```

Or pass flags directly:

```powershell
python create_super_admin.py --name "Dr. Admin Name" --email "admin@qau.edu.pk" --username "superadmin" --phone "03001234567" --password "StrongPassword123"
```

> **Auto-Lock:** Once **any** document exists in `db.users` (`count_documents({}) > 0`), both `/setup` and `create_super_admin.py` refuse to create another Super Admin.

---

## 7. Initial University Onboarding Flow (After First Login)

1. **Super Admin** logs in → **Departments** → **Add Department** (create e.g., Computer Science `CS`, Chemistry `CHEM`).
2. **Super Admin** → **Heads of Department (HODs)** → **Add HOD** (designation must be `Professor`, or `Associate Professor` if the department has no active `Professor`).
3. **HOD** logs in → **Add Member** (add Faculty & Administrative Staff) → **Department Admin** (`/hod/appoint-admin`) to appoint a Department Admin (and optionally grant them **Official Notification** publishing permission).
4. **HOD / Department Admin** adds Students individually (`/department-admin/members/add`) or in bulk via CSV (`/department-admin/students/import-csv`). Sample CSV downloadable at `/department-admin/students/sample-csv`.

---

## 8. Maintenance Utilities (Included in Repo)

### Inspect Database Content

```powershell
python services/inspect_database.py
```

Prints records from `users`, `departments`, `faculty`, `students`, `staff`, `custom_designations`, and `hod_history`.

### Create a Timestamped JSON Backup

```powershell
python services/backup_service.py
```

- Creates `backups/mongodb_backup_YYYYMMDD_HHMMSS.json` using `bson.json_util` (preserves `ObjectId` and `datetime` types).
- The `backups/` directory is excluded in `.gitignore`.

### Restore from a Backup

```powershell
python -c "import json; from bson import json_util; from database import get_db; db=get_db(); data=json.load(open('backups/YOUR_BACKUP_FILE.json', encoding='utf-8')); [ (db[c].delete_many({}), db[c].insert_many(json_util.loads(json.dumps(docs)))) for c, docs in data['collections'].items() if docs ]"
```

> **Note on root README scripts:** The root `README.md` mentions `seed_database.py`, `seed_news_demo.py`, `seed_official_notifications_demo.py`, and `run_tests.py`. Those files are **not present** in this repository snapshot (see [09-notes-and-discrepancies.md](./09-notes-and-discrepancies.md)).

---

## 9. Production HTTPS Deployment Checklist

1. Set a high-entropy static `SECRET_KEY` in `.env` (never use the placeholder or ephemeral fallback).
2. Set `FLASK_DEBUG=False` and `SESSION_COOKIE_SECURE=True` in `.env`.
3. Terminate TLS/HTTPS in a reverse proxy (Nginx, Caddy, IIS, or Apache) forwarding `X-Forwarded-For` cleanly.
4. Serve Flask with a production WSGI server (e.g. **Waitress** on Windows or **Gunicorn** on Linux) pointing at `app:app` or `app:create_app()` — not `app.run()`.
5. Enable MongoDB authentication and restrict network binding to `127.0.0.1` or a private subnet.
6. Back up both MongoDB (`backups/`) **and** uploaded files under `static/uploads/` (`applications/`, `news/`, `official_notifications/`).
7. Schedule periodic backups of `backups/` and monitor `/super-admin/audit-logs`.

---

## 10. Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `[CRITICAL] Local MongoDB Community Server is not responding!` | MongoDB service is stopped or wrong `MONGO_URI` | Run `Start-Service MongoDB` as Admin or check `.env` `MONGO_URI` |
| Every restart logs users out / CSRF error | `SECRET_KEY` unset or still `replace_with_a_secure_random_secret` | Set a real random `SECRET_KEY` in `.env` |
| `/setup` returns `403 Forbidden` | At least one user already exists in `db.users` | Expected auto-lock behavior; log in at `/login` instead |
| `429 Too many failed login attempts` | Exceeded `LOGIN_RATE_LIMIT_MAX` in window | Wait for `LOGIN_RATE_LIMIT_WINDOW_SECONDS` or clear `db.login_attempts` in dev |
| `413` / upload rejected | Total request > `MAX_CONTENT_LENGTH_MB` or file exceeds module limit | Compress/split file (App/News doc/Official PDF max 10 MB; News image max 5 MB) |
| Uploaded file rejected as "failed content signature verification" | Renamed non-matching file (e.g., `.txt` renamed to `.pdf`) | Upload a genuine file whose header matches its extension |
| Session doesn't persist on HTTP | `SESSION_COOKIE_SECURE=True` on `http://127.0.0.1:5000` | Set `SESSION_COOKIE_SECURE=False` for local HTTP development |
| Bootstrap styling/icons missing | No internet access to `cdn.jsdelivr.net` | Ensure internet connectivity (Bootstrap 5.3.3 & Icons 1.11.3 load via CDN) |
