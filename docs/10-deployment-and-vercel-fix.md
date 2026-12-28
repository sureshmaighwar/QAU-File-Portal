# 10 — Cloud Deployment Guide & Vercel 500 File-Upload Fix

Complete guide covering why `https://university-file-tracking-system.vercel.app/` throws **HTTP 500** when sharing/uploading files, how the **MongoDB GridFS** fix resolves it across **Vercel**, **Render**, and **local development**, and step-by-step deployment checklists.

---

## 1. Root Cause Analysis — Why Vercel Returns `500` on File Upload / Share

When uploading an attachment in `/applications/create`, `/news/create`, or `/official-notifications/create` on **Vercel**:

1. **Read-Only Serverless Filesystem (`OSError: [Errno 30] Read-only file system`):**
   - Previously, `routes/application_routes.py`, `routes/news_routes.py`, and `routes/official_notification_routes.py` called `os.makedirs("static/uploads/...")` and `open(save_path, "wb")`.
   - Vercel Serverless Functions mount the deployment directory **read-only**. Any write outside `/tmp` throws an unhandled `OSError` → **HTTP 500 Internal Server Error**.
   - Even writing to `/tmp` would fail in production because `/tmp` is **ephemeral** and wiped across cold starts / concurrent lambdas.
2. **Missing `dnspython` in `requirements.txt`:**
   - MongoDB Atlas uses `mongodb+srv://` URIs, which require `dnspython`. While it was installed in the local `venv`, it was missing from `requirements.txt`.
3. **Aggressive MongoDB Connection Timeout:**
   - `database.py` previously used `serverSelectionTimeoutMS=3000` (3s) and `2000` (2s). Atlas free-tier cold connections across cloud regions can take >3 seconds.
4. **Missing `SECRET_KEY` Consistency:**
   - If `SECRET_KEY` is not set as a static environment variable on Vercel/Render, each worker/cold start generates a random ephemeral key, breaking sessions, CSRF tokens, and encrypted URL tokens.
5. **Vercel Payload Limit (Still Important!):**
   - On Vercel Hobby (free) plans, serverless request bodies are capped at **4.5 MB** (`413: FUNCTION_PAYLOAD_TOO_LARGE`). Files ≤ ~4 MB upload cleanly via GridFS on Vercel; larger PDFs (5–10 MB) require **Render** (no 4.5 MB cap) or direct-to-cloud presigned uploads (Cloudflare R2 / S3 / Supabase).

---

## 2. How the Fix Works (`services/storage_service.py` — MongoDB GridFS)

All file uploads now use **MongoDB GridFS** (`gridfs.GridFS(db, collection="file_storage")`), which is built into `pymongo` (zero extra accounts, zero extra API keys):

- **In-memory validation (`validate_upload_bytes`):** Extension allowlist, exact byte size check, and magic-byte header signature verification (`%PDF-`, PNG, JPEG, WEBP, ZIP/OOXML, OLE2, TXT) happen in memory — **zero disk writes**.
- **Persistent storage (`save_file_to_storage`):** Stores file bytes directly in MongoDB GridFS collections (`file_storage.files` and `file_storage.chunks`) tagged with `{folder, filename, original_name, content_type, uploader_id, uploader_name, uploaded_at}`.
- **Authorized streaming (`serve_stored_file`):** Streams files strictly through authenticated & authorized Flask routes (`/applications/download/...`, `/news/download/...`, `/official-notifications/file/...`, `/official-notifications/download/...`) with `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`.
- **Legacy local fallback:** If a pre-existing file created locally before the migration isn't in GridFS yet, `serve_stored_file` safely checks the legacy `static/uploads/<folder>` directory via `safe_resolve_upload_path()`.
- **Automatic cleanup:** On failed DB inserts or aborted multi-file uploads, `delete_file_from_storage()` removes orphaned GridFS files immediately.

> **Security Bonus:** Moving uploads out of `static/uploads/` also prevents anyone from guessing a filename and fetching it directly via Flask's public `/static/` handler without logging in.

---

## 3. Additional Cloud Readiness Fixes Applied

| File | Change | Why |
| :--- | :--- | :--- |
| `requirements.txt` | Added `dnspython>=2.6.0`, `gunicorn>=21.2.0`, `cryptography>=42.0.0` | Atlas `mongodb+srv://`, Linux WSGI server (Render), and Fernet URL token encryption |
| `services/storage_service.py` | New GridFS storage service | Eliminates Vercel `500` read-only FS crash & Render ephemeral disk wipe |
| `services/security_utils.py` | Added `validate_upload_bytes()` & `guess_content_type()` | Validates files in memory without touching disk |
| `database.py` | Increased `serverSelectionTimeoutMS` to `10000` (10s) and `check_mongo_connection()` to `5000` (5s) | Prevents Atlas cold-connect timeouts |
| `app.py` | Enabled `ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)` + `GET /health` | Correct HTTPS/IP detection behind Vercel/Render reverse proxy + uptime check |
| `routes/*.py` | Switched `application_routes.py`, `news_routes.py`, `official_notification_routes.py` to GridFS | Persistent authorized uploads everywhere |

---

## 4. Platform Comparison (Free Tiers)

| Feature | Vercel (Hobby Free) | Render (Free Web Service) |
| :--- | :--- | :--- |
| **Flask Support** | Serverless via WSGI | Native Gunicorn Web Service (`Procfile`) |
| **File Uploads (with GridFS)** | Works reliably up to **~4 MB** per request | Works reliably up to **10 MB/file, 25 MB/req** |
| **Cold Starts** | Fast (~1–3s) | Sleeps after 15 min idle (~30–60s wake-up) |
| **Database** | MongoDB Atlas M0 (512 MB shared DB + files) | MongoDB Atlas M0 (512 MB shared DB + files) |
| **HTTPS & Auto Deploy** | Yes (GitHub push) | Yes (GitHub push) |

> **Recommendation:** For PDFs **> 4 MB**, **Render + MongoDB Atlas** is the most reliable free option. For small files (**≤ 4 MB**), **Vercel + MongoDB Atlas** now works completely error-free with GridFS!

---

## 5. Step-by-Step Deployment Checklist

### A. MongoDB Atlas Setup (Required for Both Vercel & Render)
1. Create a free **M0** cluster at [mongodb.com/atlas](https://www.mongodb.com/atlas).
2. **Database Access:** Create a DB user with Read/Write permissions (URL-encode special characters in the password).
3. **Network Access:** Add IP `0.0.0.0/0` (serverless/cloud hosts use dynamic outbound IPs).
4. **Connect → Drivers → Python:** Copy the `mongodb+srv://...` URI.

### B. Required Environment Variables (Set in Vercel or Render Dashboard)

> **Critical:** `SECRET_KEY` **must** be a static random string generated once — never leave it blank or as the placeholder, otherwise sessions, CSRF tokens, and encrypted URLs break on every worker/cold start.

Generate once:
```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

| Variable | Value |
| :--- | :--- |
| `SECRET_KEY` | Your generated 64-char hex string |
| `MONGO_URI` | `mongodb+srv://<user>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority` |
| `DATABASE_NAME` | `file_tracking_system` |
| `FLASK_DEBUG` | `False` |
| `SESSION_COOKIE_SECURE` | `True` *(both Vercel & Render serve HTTPS)* |
| `SESSION_COOKIE_SAMESITE` | `Lax` |
| `IDLE_TIMEOUT_MINUTES` | `30` |
| `ABSOLUTE_SESSION_HOURS` | `12` |
| `LOGIN_RATE_LIMIT_MAX` | `10` |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `300` |
| `MAX_CONTENT_LENGTH_MB` | `25` *(note: Vercel Hobby enforces 4.5 MB at edge)* |

### C. Deploy to Render
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app:app --workers 2 --threads 4 --timeout 120` *(included in `Procfile`)*
- **Health Check Path:** `/health`

### D. Fixing Your Live Vercel Deployment (`university-file-tracking-system.vercel.app`)
1. Commit and push all updated files (`requirements.txt`, `services/storage_service.py`, `services/url_crypto.py`, updated `routes/`, `app.py`, `database.py`, `config.py`, `templates/`).
2. In **Vercel Dashboard → Project Settings → Environment Variables**, confirm **all** variables from Section 5B are set (`SECRET_KEY` and `MONGO_URI` especially!).
3. Trigger a **Redeploy** (with build cache cleared if needed so `cryptography` and `dnspython` install cleanly).
4. Open `/health` to verify MongoDB Atlas reports connected (`200 OK`).
5. Test uploading a **< 4 MB PDF** in Official Notifications or Applications — confirm no `500` error, and confirm inline preview + download both work after refreshing.
6. Check **Vercel Logs** (Functions tab) if any error persists — common remaining errors:
   - `ServerSelectionTimeoutError`: Atlas Network Access missing `0.0.0.0/0` or wrong password.
   - `413 FUNCTION_PAYLOAD_TOO_LARGE`: File > 4.5 MB on Vercel Hobby (switch to Render for 10 MB PDFs).
   - `Invalid URL token`: `SECRET_KEY` changed or wasn't set statically in Vercel env vars.

### E. Note on Migrating Old Local Files to GridFS
Any PDF/attachment previously saved locally on disk under `static/uploads/` continues working locally via the legacy fallback. On cloud hosts (Vercel/Render), those local files don't exist — simply re-upload them once through the web UI so they are stored permanently in MongoDB GridFS.
