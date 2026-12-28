# 11 — Security Audit, Encrypted URLs & Threat Protection

Complete threat-by-threat security audit of the **University File Management and Tracking System**, documenting all vulnerabilities found & fixed, how encrypted URL tokens work, and residual operational controls required in production.

---

## 1. Executive Summary

| Threat Category | Status | Control Implemented |
| :--- | :--- | :--- |
| **SQL Injection** | N/A (MongoDB) | App uses PyMongo (no SQL queries exist anywhere in codebase). |
| **NoSQL Injection & ReDoS** | **Protected (Fixed)** | Type-safe `ObjectId` parsing (`to_object_id`), strict string allowlists, `escape_regex()` on all search inputs, **and fixed 3 unescaped `$regex` queries** (`database.py`, `designation_service.py`, `validation.py`). |
| **URL Tampering / Enumeration / IDOR** | **Protected (Enhanced)** | **Fernet AES-128-CBC + HMAC-SHA256 encrypted URL tokens** (`services/url_crypto.py`) with per-resource purpose binding (`application`, `official_notification`, `news`, `user`, `department`, `faculty`, `student`, `designation`, `notification`) **plus** backend RBAC & object-level authorization. Raw IDs (`NOT-2026-00001`, ObjectIds) are rejected with `404` and audited. |
| **Direct URL Navigation (Role Bypass)** | **Protected** | Typing `/super-admin/dashboard`, `/hod/...`, `/department-admin/...`, `/official-notifications/create`, etc. directly in the browser triggers `@role_required` / ownership checks → `403` or redirect to `/login`. |
| **Stored & DOM XSS** | **Protected (Fixed)** | BeautifulSoup4 HTML allowlist (`sanitize_html()`), Jinja auto-escaping, DOM `escapeHtml()` in `base.html`, **and fixed 2 XSS bugs found during audit**: removed `|safe` in `templates/department_admin/members.html:116` and escaped `f.name` in `templates/news/form.html:278`. |
| **CSRF (Cross-Site Request Forgery)** | **Protected** | Global Flask-WTF `CSRFProtect` on every `POST` form and AJAX request (`X-CSRFToken` header). |
| **Phishing & Clickjacking** | **Protected (Enhanced)** | `X-Frame-Options: SAMEORIGIN`, `Content-Security-Policy` with `frame-ancestors 'self'`, `base-uri 'self'`, `form-action 'self'`, `Referrer-Policy: strict-origin-when-cross-origin`, `rel="noopener noreferrer"` on external links, open-redirect validation (`is_safe_redirect_url`), uniform login error messages (prevents user enumeration). |
| **Open Redirect** | **Protected (Fixed)** | Added strict `is_safe_redirect_url()` (blocks `//evil.com`, `/\evil.com`, external schemes/netlocs, control chars) applied to login `?next=`, `open_notification()`, `413` handler, and archive redirect. |
| **Brute-Force / Credential Stuffing** | **Protected** | Sliding-window login rate limiter (`db.login_attempts`, default 10 attempts / 5 min per identifier or IP → HTTP `429`). |
| **Password Attacks** | **Protected** | Werkzeug `scrypt` hashing + strength policy (min 8 chars, upper, lower, digit) + forced temporary password change enforced **globally** in `@app.before_request` (fixed bypass on `@login_required`-only routes). |
| **Session Fixation / Hijacking** | **Protected** | `session.clear()` + fresh `secrets.token_urlsafe(32)` token persisted in `db.user_sessions`; idle (30m) & absolute (12h) server-side timeouts; `HttpOnly`, `SameSite=Lax`, `Secure` (HTTPS); `Cache-Control: no-store` on authenticated/auth pages; immediate revocation on logout/password change/deactivation. |
| **Cross-Department Return Bug** | **Protected (Fixed)** | `hod_return_for_revision()` previously didn't verify `return_to_user_id` belonged to the current department or applicant. Now strictly verified on backend. |
| **Malicious File Upload & Path Traversal** | **Protected (Enhanced)** | Extension allowlist, exact byte-size cap, **magic-byte signature verification**, UUID filename prefix, canonical `realpath` check for legacy disk reads, **and new MongoDB GridFS storage** eliminating public `/static/uploads/` direct access. |
| **Information Disclosure & Security Headers** | **Protected (Enhanced)** | Added `Content-Security-Policy`, `Strict-Transport-Security` (HTTPS), `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-origin`, `X-Content-Type-Options: nosniff`, `Permissions-Policy`. Custom 403/404/500 pages leak zero stack traces. |
| **Audit & Intrusion Detection** | **Protected** | Append-only `db.audit_logs` records logins, failures, rate limits, unauthorized access attempts, invalid URL tokens, downloads, role changes, and password resets. |

---

## 2. Encrypted URL Tokens (`services/url_crypto.py`)

### Why We Added This
Previously, URLs exposed sequential human-readable IDs and raw MongoDB ObjectIds, e.g.:
- `/official-notifications/view/NOT-2026-00001`
- `/applications/view/FTR-2026-00001`
- `/news/view/NEWS-2026-00001`
- `/super-admin/departments/edit/674a1f...`

Anyone seeing `NOT-2026-00001` could guess `NOT-2026-00002` or copy MongoDB IDs between endpoints.

### How It Works
- Uses **Fernet (`AES-128-CBC` + `HMAC-SHA256`)** from the `cryptography` library.
- Key is derived from `SHA-256(f"{Config.SECRET_KEY}::url-token::{purpose}")` — **different key per resource type!**
- Payload binds `{"p": purpose, "v": str(raw_id)}` so an encrypted `user` token **cannot** be replayed into a `department`, `application`, or `official_notification` URL.
- Implemented via a custom Werkzeug URL converter **`EncryptedIDConverter`** registered as `enc` on `app.url_map.converters`:
  - **`to_url(value)`** automatically encrypts IDs in every `url_for(...)` call across all templates and Python redirects.
  - **`to_python(value)`** decrypts incoming URL tokens back into the original ID for the route handler.
  - **Raw IDs & Tampered Tokens Rejected:** If someone types `/official-notifications/view/NOT-2026-00001`, guesses `NOT-2026-00002`, or flips a single character in the token, `to_python()` logs `invalid_url_token_attempt` to `db.audit_logs` and raises `ValidationError` → clean **HTTP `404`**.

### Example Transformation

| Before | After |
| :--- | :--- |
| `/official-notifications/view/NOT-2026-00001` | `/official-notifications/view/gAAAAABp...<encrypted-token>` |
| `/applications/view/FTR-2026-00001` | `/applications/view/gAAAAABp...<encrypted-token>` |
| `/news/view/NEWS-2026-00001` | `/news/view/gAAAAABp...<encrypted-token>` |
| `/applications/member/674a1f...` | `/applications/member/gAAAAABp...<encrypted-token>` |
| `/applications/notifications/open/674a1f...` | `/applications/notifications/open/gAAAAABp...<encrypted-token>` |

### Important Requirement
> **Static `SECRET_KEY` Required:** Always set a strong static `SECRET_KEY` in `.env` (locally) and in Vercel/Render Environment Variables (production). If `SECRET_KEY` changes between restarts or workers, previously copied encrypted URLs will no longer decrypt and will return `404`.

> **Defense-in-Depth Principle:** Encrypted URLs prevent ID guessing and enumeration, while **real access control** is always enforced independently by Flask-Login authentication, `@role_required` decorators, department scope filters, and object-level permission checks (`can_access_application`, `can_user_view_news`, `can_user_view_official_notification`, `can_user_view_member_profile`). Even if an attacker obtains a valid encrypted link from someone else, opening it without the proper role/department/login still returns **`403 Forbidden`** or redirects to **`/login`**.

---

## 3. Specific Vulnerabilities Found & Fixed in This Audit

1. **Stored XSS (`templates/department_admin/members.html:116`)**
   - *Before:* `{{ m.extra_info|safe }}` rendered `qualification`, `program`, and `academic_semester` as raw HTML.
   - *After:* Removed `|safe` and changed separator from `&bull;` HTML string to safe plain-text `•` in `routes/department_admin.py` so Jinja auto-escapes all user data.
2. **DOM XSS (`templates/news/form.html:278`)**
   - *Before:* `el.innerHTML = \`...${f.name}...\`` inserted selected filenames unescaped.
   - *After:* Uses DOM element creation + `.textContent` for `f.name` and size text.
3. **Unescaped MongoDB `$regex` (3 locations)**
   - `database.py` (`add_academic_session`), `services/designation_service.py` (`add_custom_designation`), and `services/validation.py` (`validate_designation`) now use `re.escape(...)`.
4. **Forced `must_change_password` Bypass**
   - *Before:* Checked only inside `@role_required`, so `@login_required`-only routes (`/applications/*`, `/news/*`, `/official-notifications/*`) were reachable with a temporary password.
   - *After:* Enforced globally in `app.py` `@app.before_request` (`enforce_session_security`).
5. **Cross-Department `hod_return_for_revision()` Check (`services/application_service.py`)**
   - *Before:* Allowed returning an application to any active user ID in `db.users`.
   - *After:* Strictly requires `target_user.department_id == current_department_id` **or** `target_uid == app.sender_id`.
6. **Unsafe Redirects (`app.py`, `routes/auth_routes.py`, `routes/official_notification_routes.py`)**
   - Replaced ad-hoc prefix checks and raw `request.referrer` redirects with strict `is_safe_redirect_url()`.
7. **Public `/static/uploads/` Exposure + Vercel `500` Crash**
   - New uploads go to **MongoDB GridFS** and are served only through authorized Flask endpoints.
8. **Hardened HTTP Security Headers (`app.py`)**
   - Added `Content-Security-Policy`, `Strict-Transport-Security` (when HTTPS / `SESSION_COOKIE_SECURE`), `Cross-Origin-Opener-Policy: same-origin`, and `Cross-Origin-Resource-Policy: same-origin`.

---

## 4. What Software Alone Cannot Guarantee (Operational Security Checklist)

No web app can guarantee "100% unhackable" from code alone. For full real-world protection against phishing, DDoS, and account takeover:

- **HTTPS Only:** Always keep `SESSION_COOKIE_SECURE=True` and `FLASK_DEBUG=False` in production.
- **Strong Unique Domain & Bookmark:** Educate users against phishing by using an official university domain (e.g., `portal.qau.edu.pk`) instead of generic free subdomains where feasible.
- **Email Security (if emails are later added):** Configure SPF, DKIM, and DMARC DNS records so attackers cannot spoof emails from your university domain.
- **Cloudflare / WAF:** Putting the custom domain behind Cloudflare adds free DDoS protection, bot mitigation, and TLS enforcement.
- **Backups:** Periodically run `python services/backup_service.py` (backs up MongoDB collections **and** GridFS files automatically since GridFS lives inside MongoDB!).
- **Dependency Updates:** Periodically check `pip list --outdated` and upgrade Flask, Werkzeug, PyMongo, and `cryptography`.
- **Optional Future Enhancement:** Add TOTP Multi-Factor Authentication (2FA) for `super_admin` and `hod` accounts.
