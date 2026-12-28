# 11 — Full-Path URL Encryption, UI Root-Cause & Vercel 500 Fix

Explains:
1. Why your local UI/UX & data looked different from Vercel (exact root cause)
2. Full-Path Authenticated URL Encryption (`/p/<token>` gateway + resource ID encryption)
3. Exact analysis of the Vercel `500` error and browser console warnings from DevTools
4. Step-by-step redeploy checklist (Vercel & Render Free)
5. Automated test verification (`14/14 — OK`)

---

## 1. Root Cause Analysis: Why Local vs. Vercel UI/UX Looked Different

**Zero UI/UX code was changed.** `git status` before these updates confirmed **no tracked files were modified**.

- **Local** (`127.0.0.1:5000`): Earlier logged in as **Super Admin** (`templates/super_admin/dashboard.html`). Once you logged in as **Department Admin** on local, the exact same Department Admin dashboard appeared.
- **Data Difference:** Local `.env` points to an Atlas DB containing `IT` (`2` faculty, `0` staff, `0` students, `1` PDF circular), whereas Vercel points to a different Atlas DB/cluster (`Institute of Information Technology`, `5` faculty, `1` admin staff, `1` student). Copy the desired `MONGO_URI` and `DATABASE_NAME` to sync them.

---

## 2. Full-Path Authenticated URL Encryption (`EncryptedFlask` + `/p/<token>`)

Not just resource IDs — **every authenticated page navigation URL, query string, link, form action, and redirect** is now encrypted behind `/p/<encrypted_token>`.

### Before vs. After
| Before | After (Browser Address Bar & HTML Links) |
| :--- | :--- |
| `/department-admin/dashboard` | `/p/9xK4mN2pQvR8sT1u...` |
| `/department-admin/members?category=Student&page=2` | `/p/k2Lm9qR7vX3zB8wA...` |
| `/official-notifications/view/NOT-2026-00001` | `/p/m7Qp4nK2jH8fD1cS...` |
| `/applications/create` | `/p/a8Zw3xC5vB1nM6kL...` |

### How It Works (`services/url_crypto.py` + `app.py`)
1. **`EncryptedFlask.url_for()`:** Wraps every authenticated `url_for()` output (except public `/`, `/login`, `/setup`, `/logout`, `/access-denied`, `/static/*`, and JSON `/api/*` endpoints) into `/p/<random_encrypted_token>`.
2. **`@app.before_request` GET Redirect:** If an authenticated user manually types a plain path (like `/department-admin/dashboard`) in the browser bar, Flask immediately redirects `302` to `/p/<encrypted_token>`.
3. **`@app.route("/p/<token>", methods=["GET", "POST"])` Gateway:**
   - Decrypts `token` using pure-stdlib Encrypt-then-MAC (`HMAC-SHA256` CTR + 12-byte random nonce + 16-byte MAC tag) bound to **`purpose="route"` + `current_user.id`**.
   - Matches internal route (which also decrypts `<enc_*:...>` resource IDs!).
   - Restores `request.url_rule`, `request.view_args`, and merges live query params with encrypted query params (`GET` filter forms & pagination work identically!).
   - Runs **all** RBAC decorators (`@super_admin_required`, `@hod_required`, `@department_admin_or_hod_required`), CSRF checks, and session checks natively.
   - Sidebar `.active` highlights continue working identically because `request.endpoint` reads from the restored `request.url_rule`.
4. **Anti-Tampering & Anti-Sharing:**
   - Raw resource IDs (`/official-notifications/view/NOT-2026-00001`) → **`404`**.
   - Tampered `/p/<token>` → **`404`**.
   - User A's `/p/<token>` pasted into User B's browser → **`404`**.
   - Zero UI/UX, CSS, JS, or role changes.

---

## 3. Vercel `500` Error & DevTools Console Warning Analysis

### Proof That Vercel Is Still Running the Old Code
Your DevTools Network response headers for `POST https://university-file-tracking-system.vercel.app/official-notifications/create` (`500 Internal Server Error`, `Content-Length: 29603`) show:
- `Permissions-Policy: geolocation=(), microphone=(), camera=()`
- **NO `Content-Security-Policy` header**
- **NO `Cross-Origin-Opener-Policy` header**

That proves 100% that **Vercel has NOT received the new commits yet** — it is still running old commit `6af300c`, which crashes with **`OSError: [Errno 30] Read-only file system`** when saving uploaded PDFs to `static/uploads/official_notifications/`.

### Explanation of Every Console Line in Microsoft Edge
| Console Message | Real App Error? | Source |
| :--- | :---: | :--- |
| `POST .../official-notifications/create 500 (Internal Server Error)` | **YES — Real** | Old Vercel build writing to read-only filesystem (`static/uploads/`). **Fixed** by `services/file_storage.py` (GridFS fallback) once pushed & redeployed! |
| `Error with Permissions-Policy header: Unrecognized feature: 'browsing-topics', 'run-ad-auction', 'join-ad-interest-group', 'private-aggregation', 'attribution-reporting'` | No | Browser privacy feature/extension headers — your server only sends `geolocation=(), microphone=(), camera=()`. |
| `Tracking Prevention blocked access to storage for <URL>` | No | Microsoft Edge Tracking Prevention blocking CDN/extension storage. |
| `content_main.js: ... LanguageDetector` / `Immersive Translate INFO: dynamic-i18n version mismatch` | No | Your installed **Immersive Translate** Edge extension (pink floating button on screen). |

### Safe Server-Side 500 Logging Added
`app.py`'s `@app.errorhandler(500)` now calls `traceback.print_exc()` so any unexpected error prints full details strictly to Vercel/Render server logs (never to the browser).

---

## 4. Redeploy Checklist (To Fix Live Site Completely)

### Step 1 — Push Our Fixes to GitHub
```powershell
git status
git add .
git commit -m "feat: full-path URL encryption, security hardening, and GridFS upload storage"
git push origin main
```

### Step 2 — Configure Vercel Environment Variables
In **Vercel Dashboard → Project → Settings → Environment Variables**, confirm:
| Variable | Value |
| :--- | :--- |
| `SECRET_KEY` | Fixed strong random 64-char hex string *(MUST be static so encrypted URLs & sessions work across requests!)* |
| `MONGO_URI` | Your rotated MongoDB Atlas `mongodb+srv://...` URI |
| `DATABASE_NAME` | `file_tracking_system` (or your Atlas DB name) |
| `STORAGE_BACKEND` | `gridfs` *(stores PDFs & attachments persistently in MongoDB GridFS)* |
| `FLASK_DEBUG` | `False` |
| `SESSION_COOKIE_SECURE` | `True` |

> **Important:** Rotate your MongoDB Atlas password in **Atlas → Database Access** if it was previously visible in local terminal logs. Also ensure **Network Access** allows `0.0.0.0/0`.

### Step 3 — Redeploy & Verify
- Vercel automatically rebuilds after `git push origin main` (or click **Deployments → Redeploy**).
- Note: Vercel Hobby (free) caps HTTP request bodies at **4.5 MB** (`413` above 4.5 MB). Upload a **< 4 MB PDF** on Vercel, OR deploy on **Render Free** for up to **10–25 MB** uploads:
  - Build: `pip install -r requirements.txt`
  - Start: `gunicorn app:app --workers 2 --threads 4 --timeout 120`
  - Same env vars above (including `STORAGE_BACKEND=gridfs`).
- After deploy, verify in browser:
  1. Logging in lands on `/p/<encrypted_token>` (no readable route names!).
  2. Response headers include `Content-Security-Policy` and `Cross-Origin-Opener-Policy`.
  3. Uploading a PDF in **Official Notifications** succeeds (`200/302`), previews inline, and downloads cleanly.

---

## 5. Automated Verification Results

```powershell
.\venv\Scripts\python.exe -m unittest tests/test_security_and_urls.py -v
```

**Result: `14 tests — OK`:**
- Full-path `/p/<token>` round-trip, encrypted query strings, direct GET redirect, RBAC `403` enforcement inside gateway, cross-user `/p/<token>` `404` rejection, tampered `/p/<token>` `404` rejection, and encrypted sidebar links (`200 OK`)
- Encrypted resource ID converters (`enc_app`, `enc_notif`, `enc_off_notif`, `enc_news`, `enc_user`, `enc_dept`, `enc_fac`, `enc_stu`, `enc_desig`) + raw ID `404` rejection
- Security headers (`CSP`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `COOP`, `Cache-Control: no-store`) + `/static/uploads/` `403` block
- Open redirect / phishing blocking, XSS HTML sanitization + `members.html` escaping, NoSQL regex escaping, magic-byte validation, `MONGO_URI` log masking, GridFS read-only FS fallback, and all 61 Jinja templates compile cleanly.
