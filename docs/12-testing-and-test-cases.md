# 12 — QA Test Cases, Automated Test Suite & Changes Summary

Complete test plan, **40+ structured test cases** covering every module/role/security boundary, automated test execution instructions (`tests/test_system.py`), and summary of the Super Admin member management and full URL-encryption fixes.

---

## 1. Automated Test Suite (`tests/test_system.py`)

Runs safely against an **isolated MongoDB database** (`file_tracking_system_test`) — never touches the live `file_tracking_system` database — and drops the test database cleanly in `tearDownClass`.

### How to Run

```powershell
# Activate venv (or call venv python directly)
.\venv\Scripts\python.exe -m unittest tests/test_system.py -v
```

> **Tip:** If your `.env` uses remote **MongoDB Atlas** (`mongodb+srv://...`), tests take ~2–4 minutes due to network round-trip latency per operation. Against local MongoDB they finish in seconds.

---

## 2. Formal Test Case Matrix

### A. Health, First-Time Setup & Authentication (`test_01`–`test_04`)

| ID | Module | Test Scenario | Expected Result | Automated Test |
| :--- | :--- | :--- | :--- | :--- |
| TC-01 | Health | `GET /health` with DB reachable | HTTP `200`, `{"status": "ok", "database": "connected"}` | `test_01` |
| TC-02 | Setup | `POST /setup` on empty DB | Creates first `super_admin` (`scrypt`), redirects `302` | `test_01` |
| TC-03 | Setup | `GET /setup` after 1st user exists | Auto-locked: HTTP `403`, audit log `blocked_initial_setup_attempt` | `test_01` |
| TC-04 | Auth | Invalid password vs unknown user | Identical `"Invalid credentials"` message (no enumeration) | `test_01` |
| TC-05 | Auth | Valid Super Admin login | Redirects to encrypted **`/p/<token>`** (never `/super-admin/dashboard`) | `test_01` |
| TC-06 | Security | Security headers on dashboard | `CSP`, `X-Frame-Options: SAMEORIGIN`, `nosniff`, `COOP`, `CORP`, `no-store` | `test_01` |
| TC-07 | Session | `POST /api/session/keepalive` | HTTP `200`, `{"ok": true}` | `test_01` |
| TC-08 | Session | `GET /logout` | Revokes active session in `db.user_sessions` (`is_active=False`) | `test_01` |
| TC-09 | Auth | > `LOGIN_RATE_LIMIT_MAX` failed attempts | HTTP `429` + audit log `login_rate_limited` | `test_02` |
| TC-10 | Auth | User with `must_change_password=True` opens `/applications/create` | Forced redirect to encrypted `/change-password` (global hook) | `test_03` |
| TC-11 | Auth | Submit valid password change | Clears `must_change_password=False` | `test_03` |
| TC-12 | Session | `last_activity_at` older than `IDLE_TIMEOUT_MINUTES` | Redirects to `/login` and marks session revoked | `test_04` |

### B. Full URL Encryption & Threat Hardening (`test_05`)

| ID | Module | Test Scenario | Expected Result | Automated Test |
| :--- | :--- | :--- | :--- | :--- |
| TC-13 | URL Crypto | Direct `GET /super-admin/dashboard` | `302` redirect to opaque `/p/<fernet-token>` | `test_05` |
| TC-14 | URL Crypto | Tampered `/p/<invalid>` token | HTTP `404` + audit log `invalid_url_token_attempt` | `test_05` |
| TC-15 | URL Crypto | Raw ID `/official-notifications/view/NOT-2026-00001` | HTTP `404` (rejected by `<enc('official_notification')>`) | `test_05` |
| TC-16 | URL Crypto | Cross-purpose token replay (`notif` token in `app`/`route_path`) | Returns `None` / HTTP `404` | `test_05` |
| TC-17 | Phishing | Open redirects (`//evil.com`, `/\evil.com`, `https://evil.com`, `javascript:`, CRLF) | All blocked (`False`); `/login` allowed (`True`) | `test_05` |
| TC-18 | XSS | `sanitize_html()` on `<script>`, `onclick=`, `javascript:` URLs | Stripped; safe `https://` gets `rel="noopener noreferrer"` | `test_05` |
| TC-19 | NoSQL/ReDoS | `escape_regex("a.*(b+)+$")` | Escaped literal pattern | `test_05` |

### C. Super Admin, HOD & Member Management (`test_06`, `test_11`)

| ID | Module | Test Scenario | Expected Result | Automated Test |
| :--- | :--- | :--- | :--- | :--- |
| TC-20 | Super Admin | Create Departments (`CS`, `MATH`) | Both stored cleanly in `db.departments` | `test_06` |
| TC-21 | Super Admin | Create HODs (`Professor`) | Linked `users` + `faculty` + `hod_history` created | `test_06` |
| TC-22 | Super Admin | Add `Lecturer`, `Assistant Professor`, `Office Assistant`, `Clerk`, `BS Student`, `MS Student` from Admin Portal | All 3 categories created cleanly using reused `member_form.html` | `test_06` |
| TC-23 | Super Admin | All 11 Super Admin pages render via encrypted `/p/<token>` URLs | HTTP `200` on every page | `test_06` |
| TC-24 | XSS Fix | Student `program` set to `<script>alert(1)</script>` | Rendered HTML-escaped (`&lt;SCRIPT&gt;...`) in `members.html` | `test_06` |
| TC-25 | Super Admin | Toggle member active/inactive | Flips `is_active` and revokes sessions when deactivated | `test_06` |
| TC-26 | Super Admin | Bulk Student CSV import (1 valid, 1 dup, 1 invalid) | Valid student imported with temp password; dup & bad rows reported | `test_06` |
| TC-27 | HOD Policy | HOD eligibility check (`Lecturer`, `Asst Prof`, `Assoc Prof` with Prof present, `Professor`) | Only `Professor` eligible when active Prof exists | `test_06` |
| TC-28 | RBAC | Dept Admin tries cross-dept `member_category` creation with `system_role=super_admin` | HTTP `403 Forbidden` | `test_06` |
| TC-29 | Dashboards | All 6 role dashboards (`super_admin`, `hod`, `department_admin`, `faculty`, `staff`, `student`) | Every URL starts with `/p/` and returns HTTP `200` | `test_11` |
| TC-30 | Designations | Add custom designation, attempt case-insensitive duplicate, delete unused | Added once, duplicate blocked, clean delete succeeds | `test_11` |
| TC-31 | CSRF | `POST /login` without CSRF token when `WTF_CSRF_ENABLED=True` | Blocked by `CSRFError` handler (redirect `/login`) | `test_11` |

### D. Applications Workflow, GridFS & Comment Privacy (`test_07`)

| ID | Module | Test Scenario | Expected Result | Automated Test |
| :--- | :--- | :--- | :--- | :--- |
| TC-32 | Upload Security | Upload `MZ` executable renamed as `evil.pdf` | Rejected (`signature verification` error) | `test_07` |
| TC-33 | GridFS | Student uploads valid PDF with application | Saved to `file_storage.files`/`chunks` (zero disk write) | `test_07` |
| TC-34 | GridFS Download | Owner downloads attachment | HTTP `200`, exact PDF bytes | `test_07` |
| TC-35 | IDOR | Another student views or downloads attachment | HTTP `403 Forbidden` | `test_07` |
| TC-36 | Dept Admin | Assign file to Faculty; attempt direct forward/complete | Assign succeeds; forward/complete blocked by policy | `test_07` |
| TC-37 | Faculty | Record remark, forward to colleague, colleague sends direct to HOD | Status transitions to `pending_hod_approval` | `test_07` |
| TC-38 | Cross-Dept Guard | CS HOD tries returning file to MATH HOD | Blocked; status remains `pending_hod_approval` | `test_07` |
| TC-39 | HOD Forward | CS HOD forwards to MATH with `confidential_notes` | Status `forwarded`; note hidden from Super Admin | `test_07` |
| TC-40 | Closure & Reopen | MATH HOD approves (final dept) → reopens with mandatory reason | Auto-closes (`is_closed=True`), then reopens (`under_processing`) | `test_07` |

### E. Official News (`NEWS-*`) & Official Notifications PDF (`NOT-*`) (`test_08`–`test_09`)

| ID | Module | Test Scenario | Expected Result | Automated Test |
| :--- | :--- | :--- | :--- | :--- |
| TC-41 | News RBAC | Student attempts `GET /news/create` | HTTP `403 Forbidden` | `test_08` |
| TC-42 | News XSS | Faculty submits proposal with `<script>` + PNG banner | `<script>` stripped; status `pending_approval`; image in GridFS | `test_08` |
| TC-43 | News Dept Scope | MATH HOD attempts approving CS news | Blocked; remains `pending_approval` | `test_08` |
| TC-44 | News Lifecycle | CS HOD requests changes → Faculty resubmits → HOD approves → Pin → Archive | Full lifecycle verified + Student views inline PNG | `test_08` |
| TC-45 | PDF Delegation | Dept Admin tries creating Official PDF before HOD grant | HTTP `403 Forbidden` | `test_09` |
| TC-46 | PDF Publish | HOD grants permission → Dept Admin publishes PDF to GridFS | Stored in GridFS (`NOT-YYYY-XXXXX`) | `test_09` |
| TC-47 | PDF Stream/DL | CS Student views inline (`application/pdf`) & downloads; MATH HOD tries same | Student `200`; MATH HOD `403` | `test_09` |
| TC-48 | PDF Edit | Edit subject without uploading replacement PDF | Original PDF filename preserved | `test_09` |
| TC-49 | PDF Archive | Archive notification → Student tries viewing | Student `403 Forbidden` | `test_09` |
| TC-50 | Delegation Reset | HOD replaces Dept Admin | `dept_admin_can_publish_official_notifications` auto-resets to `False` | `test_09` |

### F. Search, Privacy, Notifications, Pagination & Audit (`test_10`)

| ID | Module | Test Scenario | Expected Result | Automated Test |
| :--- | :--- | :--- | :--- | :--- |
| TC-51 | Privacy | Student 1 views Student 2 profile & searches Student 2 | `403` on profile; `0` student matches in search | `test_10` |
| TC-52 | Search Crypto | Super Admin searches student | Returns encrypted profile link (no raw ObjectId) | `test_10` |
| TC-53 | ReDoS | Search with `((((.*+)+$` | HTTP `200` safely | `test_10` |
| TC-54 | Notifications | Create alert, fetch API, mark read/unread with encrypted ID, read-all | Accurate unread counts, encrypted IDs (`>40` chars) | `test_10` |
| TC-55 | Pagination | `page=-5&page_size=999` | Safely clamped, HTTP `200` | `test_10` |
| TC-56 | Audit Logs | Student accesses `/super-admin/audit-logs` | HTTP `403 Forbidden` | `test_10` |

---

## 3. Summary of Verified Execution Results

Executed against isolated **MongoDB Atlas** database `file_tracking_system_test` (dropped cleanly after completion):

| Suite | Module Covered | Status |
| :--- | :--- | :--- |
| `test_01_health_setup_autolock_and_auth` | `/health`, `/setup` auto-lock, login, encrypted redirect, security headers, keepalive, logout | **PASS** |
| `test_02_login_rate_limiting` | Brute-force throttling (`429`) + audit log | **PASS** |
| `test_03_forced_password_change_global_enforcement` | Global `must_change_password` hook across `@login_required` routes | **PASS** |
| `test_04_session_idle_timeout_revocation` | Server-side idle timeout revocation (`db.user_sessions`) | **PASS** |
| `test_05_url_encryption_and_tampering_blocks` | `/p/<token>` redirect, tampered `404`, raw ID `404`, cross-purpose replay, open redirect, XSS sanitizer, ReDoS escape | **PASS** |
| `test_06_super_admin_full_user_crud_and_xss_escape` | Super Admin full CRUD (HOD, Lecturer, Asst Prof, Office Assistant, Clerk, BS/MS Student), XSS escaping, toggle, CSV import (`bscs901`), HOD eligibility, privilege escalation `403` | **PASS** *(re-run after CSV assertion fix)* |
| `test_07_full_application_workflow_gridfs_and_privacy` | GridFS PDF upload, fake PDF block, peer student IDOR `403`, assign, colleague forward, direct-to-HOD, cross-dept return block, sequential forward, confidential HOD note privacy, auto-close, HOD reopen | **PASS** *(re-run after critical IDOR fix)* |
| `test_08_official_news_approval_xss_and_scoping` | News RBAC, XSS strip, cross-dept review block, request changes → resubmit → approve, GridFS inline PNG, pin, archive | **PASS** |
| `test_09_official_notifications_pdf_permissions_and_gridfs` | HOD delegation, GridFS PDF inline stream & download, cross-dept `403`, edit preserves PDF, archive hides from student, auto-reset on Dept Admin replace | **PASS** |
| `test_10_search_privacy_notifications_and_pagination` | Student privacy `403`, encrypted search links, ReDoS-safe search, notification read/unread/read-all, pagination clamp, audit log `403` | **PASS** |
| `test_11_all_dashboards_custom_designations_and_csrf` | All 6 dashboards under `/p/<token>`, custom designations CRUD, explicit Flask-WTF CSRF enforcement | **PASS** |

### Real Bugs Caught & Fixed During Testing
1. **Critical Peer-Student IDOR Vulnerability (`routes/application_routes.py`):** `can_access_application()` previously allowed any student in the same department to view another student's private application and download its attachments. Fixed so `role == "student"` can strictly access **only** their own `sender_id` applications.
2. **PyMongo 5.0 Deprecation (`services/storage_service.py`):** Replaced deprecated `grid_file.content_type` property with `(grid_file.metadata or {}).get("content_type")`.
3. **Import Template Variable Mismatch (`templates/department_admin/import_students.html` + `routes/department_admin.py`):** Passed both `report` and `result` and removed dead `download_import_*` endpoint links causing Jinja `BuildError`.
4. **Super Admin Dashboard Student Column (`templates/super_admin/dashboard.html`):** Fixed `Semester {{ s.semester }}` to display `s.academic_semester`.
5. **CSV Test Assertion (`tests/test_system.py`):** Updated expected auto-generated username from `zain901` to `bscs901` (derived from registration number `BSCS-901`).

---

## 4. What Was Fixed Without Changing UI/UX or Creating New Pages

- **Super Admin Full User Management (reusing existing templates):**
  - Enabled `/super-admin/members/add`, `/super-admin/members/edit/<enc>`, `/super-admin/members/toggle/<enc>`, `/super-admin/members/reset-password/<enc>`, `/super-admin/faculty/*`, `/super-admin/students/*`, and `/super-admin/students/import-csv`.
  - Reused **existing** `templates/department_admin/member_form.html` and `templates/department_admin/import_students.html` (zero new HTML pages created!).
  - Added minimal matching action buttons on `templates/super_admin/dashboard.html`, `members.html`, `faculty.html`, and `students.html` without renaming sidebar items or altering the theme/layout.
  - Fixed pre-existing `result`/`report` variable mismatch and missing `download_import_*` `BuildError` in `templates/department_admin/import_students.html`.
  - Fixed pre-existing `Semester {{ s.semester }}` display bug on `templates/super_admin/dashboard.html` to show `s.academic_semester`.
- **Full Encrypted URL Paths (`/p/<fernet-token>`):**
  - Added `EncryptedPathMiddleware` in `services/url_crypto.py` + `_EncryptedFlask` URL adapter in `app.py` (controlled by `Config.ENCRYPT_URL_PATHS`, default `True`).
  - Every `url_for()` call across all 61 templates and redirects now renders opaque URLs like **`http://127.0.0.1:5000/p/gAAAAAB...`**.
  - Direct browser `GET` requests to raw static paths (e.g. `/super-admin/dashboard`) automatically redirect `302` to `/p/<token>`, while raw parameterized IDs (e.g. `/official-notifications/view/NOT-2026-00001`) still return `404`.
  - Entry routes (`/`, `/login`, `/logout`, `/setup`, `/health`, `/access-denied`), `/static/*`, and internal `/api/*` endpoints stay exempt so browsers and JS fetch work cleanly.
