# 10 — Security Audit & Attack Protection Matrix

Comprehensive security audit of the **University File Management and Tracking System** covering every major web attack class, how the system defends against each one, vulnerabilities discovered during this audit, and hardening fixes applied — **with zero UI/UX, role, or core-workflow changes**.

---

## 1. Attack Protection Matrix

| # | Attack Type | Applicable? | Status | How This System Protects Against It |
| :-: | :--- | :---: | :---: | :--- |
| 1 | **SQL Injection (SQLi)** | N/A (MongoDB) | **Immune by design** | Uses **MongoDB (PyMongo)**, not SQL. No SQL queries, string-concatenated SQL, or ORM raw queries exist. |
| 2 | **NoSQL Injection** | Yes | **Protected** | Form/query values are cast to `str` or `ObjectId` via `to_object_id()`; no raw JSON request bodies are passed into `find()`. `$where` is never used. All `$regex` queries now use `re.escape()` / `escape_regex()` (fixed 3 remaining unescaped exact-match regexes in `database.py`, `services/designation_service.py`, `services/validation.py`). |
| 3 | **IDOR & URL Guessing / Enumeration** | Yes | **Hardened (Encrypted URLs)** | **All** parameterized resource routes now use authenticated, random-nonce encrypted URL converters (`services/url_crypto.py`) bound to `(purpose, user_id)`. Raw IDs (`NOT-2026-00001`, `FTR-2026-00001`, `NEWS-2026-00001`, `ObjectId`) return **`404`**. Tokens copied from another user fail MAC verification. **Plus** independent backend ownership/RBAC checks remain active on every view/download/mutation. |
| 4 | **Broken Access Control / Privilege Escalation** | Yes | **Protected** | `@role_required`, `@super_admin_required`, `@hod_required`, `@department_admin_or_hod_required` enforce backend roles + active user + active department. Member creation forbids assigning `hod`/`department_admin`/`super_admin` (`403`). Super Admin modification endpoints explicitly abort `403`. `edit_member` rejects tampered `department_id` or `system_role`. |
| 5 | **Phishing / Open Redirect** | Yes | **Hardened** | `is_safe_redirect_url()` & `safe_redirect_target()` (`services/security_utils.py`) validate `?next=`, notification links, and `request.referrer` (`app.py`, `routes/auth_routes.py`, `routes/official_notification_routes.py`, `routes/application_routes.py`). Blocks `https://evil.com`, `//evil.com`, `/\evil.com`, `javascript:`, `\r\n` CRLF. |
| 6 | **Clickjacking / UI Redressing** | Yes | **Hardened** | Both `X-Frame-Options: SAMEORIGIN` and CSP `frame-ancestors 'self'` prevent external phishing sites from embedding the portal inside an `<iframe>`. |
| 7 | **Cross-Site Scripting (XSS — Stored & Reflected)** | Yes | **Hardened** | Jinja2 auto-escaping is active everywhere. **Fixed** `templates/department_admin/members.html:116` where `{{ m.extra_info|safe }}` could allow Stored XSS via `qualification`. `news.description` is sanitized with BeautifulSoup4 allowlist (`sanitize_html()`), now also stripping control chars/tabs inside `href` (`java\tscript:`) and blocking `//` protocol-relative links. Inline JS in `base.html` escapes dynamic text via `escapeHtml()`. |
| 8 | **Cross-Site Request Forgery (CSRF)** | Yes | **Protected** | Global Flask-WTF `CSRFProtect()` validates every `POST` form and AJAX call (`X-CSRFToken` header from `<meta name="csrf-token">`). `SESSION_COOKIE_SAMESITE=Lax`. |
| 9 | **Direct Unauthenticated File Access** | Yes | **Hardened** | Uploaded files live under `static/uploads/`, which previously could be requested directly via `/static/uploads/...` bypassing RBAC. `@app.before_request` now **blocks all direct requests to `/static/uploads/*` with `403`**. Files are served only via authorized view/download endpoints. |
| 10 | **Path Traversal (LFI)** | Yes | **Protected** | `safe_resolve_upload_path()` rejects `/`, `\`, `..`, and non-matching `os.path.basename`, and verifies `os.path.realpath()` stays strictly inside `upload_dir + os.sep`. |
| 11 | **Malicious File Upload** | Yes | **Protected** | `save_uploaded_file()` enforces strict extension allowlists (`.pdf` only for Official Notifications), exact byte size limits (5 MB images / 10 MB docs), `0`-byte rejection, `secure_filename()` + 12-char UUID prefix, **magic-byte header signature verification** (`%PDF-`, PNG, JPEG, WEBP, ZIP/OOXML, OLE2, no `MZ`/`ELF`/`\x00` in `.txt`), and `X-Content-Type-Options: nosniff` on downloads. |
| 12 | **Brute Force / Credential Stuffing** | Yes | **Protected** | Sliding-window rate limiter (`db.login_attempts`) blocks login after `LOGIN_RATE_LIMIT_MAX=10` failed attempts per identifier OR IP within `LOGIN_RATE_LIMIT_WINDOW_SECONDS=300` (HTTP `429`). Uniform failure message prevents username/email enumeration. |
| 13 | **Session Fixation & Hijacking** | Yes | **Protected** | `create_user_session()` clears old session (`session.clear()`) and issues a fresh 32-byte `secrets.token_urlsafe()` stored in `db.user_sessions`. Enforces `IDLE_TIMEOUT_MINUTES` (30m) and `ABSOLUTE_SESSION_HOURS` (12h) server-side. Revokes sessions on logout, password change (other sessions), admin password reset, and user deactivation. `HttpOnly=True`, `SameSite=Lax`, `Secure=True` recommended on HTTPS. |
| 14 | **ReDoS (Regex Denial of Service)** | Yes | **Protected** | `escape_regex()` truncates search terms to 120 chars and escapes all regex metacharacters before MongoDB `$regex`. |
| 15 | **Mass Assignment** | Yes | **Protected** | Every route reads explicit allowlisted form fields individually; `request.form.to_dict()` is never inserted directly into MongoDB. |
| 16 | **Information Disclosure (Logs / Credentials)** | Yes | **Hardened** | `mask_mongo_uri()` (`database.py`) now masks `username:password` credentials before printing connection failure banners in `app.py` and `database.py`. Error pages (`404.html`, `500.html`, `access_denied.html`) do not expose tracebacks when `FLASK_DEBUG=False`. `Cache-Control: no-store, private` prevents browser back-button leaking protected pages after logout. |
| 17 | **CSV Formula Injection** | Low | **Safe (Static Template Only)** | `csv.writer` is used only in `generate_sample_csv()` with 3 hardcoded sample rows. No user-controlled CSV export exists. |
| 18 | **Server-Side Request Forgery (SSRF)** | N/A | **Immune by design** | Backend never makes outbound HTTP requests based on user-supplied URLs. |
| 19 | **Command Injection / Deserialization** | N/A | **Immune by design** | No `eval()`, `exec()`, `pickle`, `subprocess`, `os.system()`, or `render_template_string()` exist anywhere in the codebase. |
| 20 | **Reverse-Proxy Spoofing / Missing CSP** | Yes | **Hardened** | `ProxyFix(x_for=1, x_proto=1, x_host=1)` ensures accurate HTTPS detection & client IP behind Render/Vercel/Nginx. Added `Content-Security-Policy` (`default-src 'self'`, `base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'self'`, `object-src 'self' blob:`) and `Cross-Origin-Opener-Policy: same-origin`. |

---

## 2. Security Fixes Applied in This Pass

| File | Fix |
| :--- | :--- |
| `services/url_crypto.py` | **New:** Pure-stdlib authenticated URL encryption (`HMAC-SHA256` CTR + 12-byte random nonce + 16-byte MAC tag) bound to `purpose` + `user_id` |
| `app.py` | Registered `ENCRYPTED_CONVERTERS`, added `ProxyFix`, blocked `/static/uploads/*` (`403`), added `Content-Security-Policy` + `Cross-Origin-Opener-Policy`, exposed `encrypt_url_id` to Jinja, secured `413` referrer redirect, masked `MONGO_URI` in logs |
| `database.py` | Added `mask_mongo_uri()`, increased Atlas connection timeouts (`10s`/`8s`), escaped regex in `add_academic_session()` |
| `services/security_utils.py` | Added `is_safe_redirect_url()` & `safe_redirect_target()`; hardened `sanitize_html()` against control-char `java\tscript:` and `//` protocol-relative URLs |
| `services/designation_service.py` | Escaped `cleaned_name` with `re.escape()` in `$regex` lookup |
| `services/validation.py` | Escaped `cleaned` with `re.escape()` in `$regex` lookup |
| `routes/auth_routes.py` | Uses `is_safe_redirect_url()` for `?next=` redirect |
| `routes/official_notification_routes.py` | Uses `safe_redirect_target()` for `request.referrer` redirect; encrypted URLs; GridFS storage |
| `routes/application_routes.py` | Encrypted URLs; encrypted notification IDs in `/api/notifications`; `open_notification()` redirects via `url_for()` (always encrypted); GridFS storage |
| `routes/news_routes.py`, `hod_routes.py`, `department_admin.py`, `super_admin.py` | All parameterized routes use `<enc_*:...>` encrypted converters |
| `services/search_service.py` | Generates encrypted `link` URLs using `url_for()` inside request context |
| `templates/department_admin/members.html` | Removed `|safe` from `{{ m.extra_info }}` to eliminate Stored XSS |
| `templates/notifications.html` | Uses `encrypt_url_id(n._id, 'notif')` in `data-id` for mark read/unread AJAX buttons (no visual change) |

---

## 3. Important Security Reminders (Action Needed by You)

1. **Rotate MongoDB Atlas Password:** During local testing earlier, before `mask_mongo_uri()` was added, your Atlas connection string appeared in console output when MongoDB timed out. **Change your MongoDB Atlas DB user password** in Atlas → Database Access and update `.env` and Vercel/Render Environment Variables.
2. **Static `SECRET_KEY` Required:** `services/url_crypto.py` derives encryption keys from `SECRET_KEY`. Always configure a fixed, strong random `SECRET_KEY` in `.env` and your hosting platform's Environment Variables so encrypted URLs, sessions, and CSRF tokens remain valid across server restarts and serverless instances.
3. **Phishing Awareness (User Side):** Technical controls (CSP, `X-Frame-Options`, `rel="noopener noreferrer"`, Open Redirect blocking, CSRF) stop website-based phishing vectors, but always educate university users to verify the real domain (`https://your-domain...`) before entering credentials and never share passwords over WhatsApp/email.
4. **CSP Hardening Note:** `'unsafe-inline'` is currently kept in `script-src`/`style-src` so existing Jinja inline scripts and styles continue working with **zero UI/UX changes**. A future enhancement can replace inline scripts with nonce-based CSP (`script-src 'nonce-...'`).
5. **Audit Logs:** Monitor `/super-admin/audit-logs` regularly for `login_rate_limited`, `unauthorized_access_attempt`, `blocked_initial_setup_attempt`, and `blocked_cross_department_member_creation`.
