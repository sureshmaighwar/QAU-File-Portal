# 06 — Complete Services Reference

Module-by-module reference for all **15 service modules** inside `services/` (`services/__init__.py` is an empty package marker).

---

## 1. `services/account_service.py` (1,256 lines)

Manages user accounts, HOD/Department Admin lifecycle, status toggles, and password resets.

| Function | Purpose & Key Rules |
| :--- | :--- |
| `utc_now()` | Current UTC datetime. |
| `is_username_taken(username, exclude_user_id=None)` | Uniqueness check in `db.users`. |
| `is_email_taken(email, exclude_user_id=None)` | Uniqueness check in `db.users`. |
| `is_faculty_id_taken(faculty_id, exclude_id=None)` | Checks **both** `db.faculty.faculty_id` and `db.staff.employee_id` to prevent cross-collection collisions. |
| `is_staff_id_taken(employee_id, exclude_id=None)` | Checks **both** `db.staff.employee_id` and `db.faculty.faculty_id`. |
| `is_registration_number_taken(reg_num, exclude_id=None)` | Uniqueness check in `db.students`. |
| `count_active_super_admins()` | Used to prevent deactivating the last active Super Admin. |
| `create_hod_account(...)` | Enforces `validate_hod_eligibility`, prevents multiple active HODs per dept, creates `users` + linked `faculty` record, sets `departments.hod_user_id`, logs `hod_history` + `audit_logs`. |
| `appoint_existing_faculty_as_hod(faculty_id, department_id, creator_user=None)` | Demotes previous HOD to `faculty` (preserving profile), promotes target, records `hod_history` + `audit_logs`. |
| `replace_department_hod(department_id, new_hod_user_id, creator_user=None)` | Replaces HOD using existing user ID while keeping prior faculty record intact. |
| `update_hod_account(user_id, full_name, email, phone, designation=None, is_active=None)` | Syncs updates across `db.users`, `db.faculty`, and `departments.hod_user_id`. |
| `create_faculty_member(...)` | Creates `users` (`role="faculty"`, `member_category="Academic Staff"`) + `faculty` doc + audit log. |
| `update_faculty_member(...)` | Syncs updates to `db.faculty` and `db.users`. |
| `create_student_member(...)` | Auto-derives designation (`BS`/`MS`/`PhD Student`) if omitted; creates `users` + `students` doc + audit log. |
| `update_student_member(...)` | Syncs updates to `db.students` and `db.users`. |
| `update_student_semester_only(stu_id, new_academic_semester)` | Advances student session in place without touching registration number or history. |
| `create_staff_member(...)` | Creates `Administrative Staff` user (`staff` or `department_admin`) + `staff` doc + audit log. |
| `create_department_member(...)` | Unified member creation entry point; **blocks** assigning `hod`, `department_admin`, or `super_admin` directly. |
| `_restore_base_role_for_member(user_doc)` | Restores `previous_base_role` (or infers from `member_category`) when revoking Dept Admin. |
| `appoint_department_admin(department_id, user_id, appointed_by_user=None)` | HOD-only same-dept appointment from active Academic or Administrative Staff; remembers `previous_base_role`; **resets** `dept_admin_can_publish_official_notifications` when replacing; logs `dept_admin_history` + `audit_logs`. |
| `revoke_department_admin(department_id, revoked_by_user)` | Revokes active Dept Admin, restores base role, clears `admin_user_id`, resets PDF permission, logs history + audit. |
| `replace_department_admin(...)` | Alias calling `appoint_department_admin()`. |
| `set_dept_admin_official_notification_permission(department_id, allowed, updated_by_user)` | HOD grants/revokes `dept_admin_can_publish_official_notifications` and logs audit event. |
| `update_department_member(...)` | Updates `users` and linked collection (`faculty`, `staff`, or `students`, prioritizing `member_category` so promoted faculty keep syncing to `db.faculty`). |
| `toggle_user_active_status(user_id)` | Protects last active `super_admin`; syncs status to linked collection & dept `hod_user_id`/`admin_user_id`; revokes all active sessions when deactivating. |
| `reset_user_password(user_id, new_password, must_change=False)` | Updates `scrypt` hash, sets `must_change_password`, revokes all active sessions, logs audit event. |

---

## 2. `services/application_service.py` (1,502 lines)

Implements the full file tracking workflow, ID counter, notifications, comments, and history.

| Function | Purpose & Key Rules |
| :--- | :--- |
| `utc_now()`, `ensure_user_obj(u)` | Helpers (converts user dict to `auth.User` when needed). |
| `generate_application_id(db=None)` | Atomic counter `application_id_YYYY` → `FTR-YYYY-XXXXX`. |
| `create_application(sender_user, destination_department_id, subject, body, remarks="", attachments=None)` | Blocks `super_admin`; inserts app doc, initial `application_history` entry, optional public comment, notifies Dept Admins & HODs of origin/destination depts, logs audit event. |
| `assign_application(app_id, assigned_to_user_id, admin_user, remarks="")` | Dept Admin/HOD assigns or reassigns within current dept to active `faculty`/`staff`; blocks closed apps; notifies new (and previous on reassignment) assignee. |
| `forward_to_member(app_id, target_user_id, current_user, remarks="")` | Responsible member transfers to a same-dept `faculty`/`staff` colleague; previous becomes read-only; records internal comment + notifications + audit. |
| `add_processing_remarks(app_id, user, remarks, status_update=None)` | Records internal note + history entry; requires open app, same dept, non-student, and responsibility (or Dept Admin/HOD). |
| `submit_to_hod_for_approval(app_id, user, remarks="")` | Moves status to `pending_hod_approval` directly (bypasses Dept Admin); notifies dept HOD. |
| `hod_decision(app_id, hod_user, decision, remarks="", confidential_notes="")` | `approve` (auto-closes if current == destination dept, else sets `approved` for cross-dept hop), `reject` (mandatory reason, auto-closes), `return` (mandatory instructions). Saves optional confidential note visible **only** to same-dept HOD. |
| `hod_return_for_revision(app_id, return_to_user_id, hod_user, instructions, confidential_notes="")` | Returns open file to selected user with mandatory instructions, transfers responsibility, notifies target & applicant. |
| `hod_forward_to_next_department(app_id, next_department_id, hod_user, remarks="", confidential_notes="")` | Approves for current dept (sets `origin_hod_approval` if leaving origin), updates `current_department_id`, clears assignees, sets `status="forwarded"`, notifies receiving Dept Admin/HOD & applicant. |
| `forward_application(...)` | Legacy helper requiring `origin_hod_approval.approved` *(not wired to active routes; policy routes forward through HOD)*. |
| `complete_application(...)` | Legacy helper requiring HOD approval *(not wired to active routes; approval auto-closes)*. |
| `reopen_application(app_id, hod_user, reason)` | Concerned HOD only; mandatory reason; sets `is_closed=False`, `status="under_processing"`, preserves prior history, notifies involved users. |
| `add_comment(app_id, user, comment_text, visibility="public")` | Blocks `super_admin` and closed apps; `confidential` restricted to `hod`. |
| `get_visible_comments(app_id, user)` | Enforces 3-tier privacy: `confidential` → same-dept HOD only (never SA); `internal` → same-dept non-student (or SA); `public` → all viewers. |
| `get_application_timeline(app_id, page=None, page_size=None)` | Chronological `application_history` (supports optional pagination). |

---

## 3. `services/audit_service.py` (147 lines)

- `utc_now()`, `_get_request_meta()` (extracts `X-Forwarded-For` / `remote_addr` & `User-Agent`).
- `log_audit_event(action, resource_type, resource_id="", user=None, user_id=None, user_name=None, system_role=None, department_id=None, department_name=None, previous_state=None, new_state=None, remarks="")` — append-only insert to `db.audit_logs`.
- `check_login_rate_limit(identifier, max_attempts=10, window_seconds=300)` — returns `(allowed, remaining_wait_seconds)`.
- `record_login_attempt(identifier, success)` — clears failures on success, inserts failure document otherwise.

---

## 4. `services/backup_service.py` (44 lines)

- `create_database_backup(backup_dir="backups")` — dumps every collection in `db.list_collection_names()` using `bson.json_util.dumps()` into `backups/mongodb_backup_YYYYMMDD_HHMMSS.json`. Runnable directly via `python services/backup_service.py`.

---

## 5. `services/designation_service.py` (239 lines)

- **Constants:**
  - `MEMBER_CATEGORIES`: `["Academic Staff", "Administrative Staff", "Student"]`
  - `SYSTEM_ROLES`: `["super_admin", "hod", "department_admin", "faculty", "staff", "student"]`
  - `DEFAULT_DESIGNATIONS`:
    - `Academic Staff`: `Lecturer`, `Assistant Professor`, `Associate Professor`, `Professor`, `Visiting Faculty`
    - `Administrative Staff`: `Department Coordinator`, `Office Assistant`, `Clerk`, `Office Superintendent`
    - `Student`: `BS Student`, `MS Student`, `MPhil Student`, `PhD Student`
- **Functions:** `get_default_system_role_for_category`, `get_allowed_system_roles_for_category`, `get_all_designations_map(department_id)`, `get_designations_for_category(category, department_id)`, `is_valid_designation_for_category`, `add_custom_designation` (2–60 chars, duplicate-checked vs defaults & custom), `delete_custom_designation` (blocked if active users hold it), `get_department_custom_designations`.

---

## 6. `services/inspect_database.py` (42 lines)

- `inspect()` — prints summaries of `users`, `departments`, `faculty`, `students`, `staff`, `custom_designations`, and `hod_history`. Runnable via `python services/inspect_database.py`.

---

## 7. `services/news_service.py` (1,193 lines)

- **Constants:**
  - `NEWS_CATEGORIES` (11): `General Announcement`, `Examination`, `Admissions`, `Academic Notice`, `Events`, `Holidays`, `Faculty Notice`, `Student Notice`, `Administrative Notice`, `Workshops and Seminars`, `Other`
  - `NEWS_PRIORITIES`: `["Normal", "Important", "Urgent"]`
  - `NEWS_AUDIENCE_OPTIONS`: `["All Department Members", "Student", "Academic Staff", "Administrative Staff"]`
  - `NEWS_STATUSES`: `["draft", "pending_approval", "changes_requested", "published", "rejected", "archived"]`
- **Core Helpers:** `_generate_news_id` (`NEWS-YYYY-XXXXX`), `_dept_admin_cross_dept_allowed`, `_resolve_target_scope_and_depts`, `_normalize_audiences`, `_find_eligible_recipients`, `_notify_eligible_audience`.
- **Authorization & Queries:**
  - `can_user_view_news(news_doc, user)` — object-level dept + audience + designation + status/publish_date check.
  - `can_user_edit_news(news_doc, user)` — SA all, HOD own dept, Dept Admin own dept non-HOD/SA items, Faculty/Staff own `draft`/`changes_requested`/`published`.
  - `build_news_feed_query(...)` — supports `active`, `archive`, `my_submissions`, `pending_approvals`, `manage`.
- **Mutations:** `create_news(...)`, `edit_news(...)`, `submit_news_for_approval(news_id, user)`, `hod_review_news(news_id, hod_user, decision, remarks="", adjusted_scope=None, adjusted_dept_ids=None, adjusted_audiences=None, adjusted_designations=None)`, `toggle_news_pin(news_id, user)`, `change_news_status(news_id, user, target_status)`.
- **Queries:** `list_news_paginated(...)`, `get_news_history(news_id)`, `count_visible_news(user, db=None)`.

---

## 8. `services/notification_service.py` (176 lines)

- `create_notification(user_id, title, message, link=None, category="application", event_type="", resource_type="", resource_id="", priority="Normal", dedup_seconds=5)` — deduplicates identical alerts within 5 seconds.
- `get_user_notifications(user_id, unread_only=False, category_filter=None, limit=50)`
- `get_user_notifications_paginated(user_id, read_filter="all", category_filter="all", page=1, page_size=10)` — returns `(items, meta, unread_count)` where `unread_count` is always the user's true global unread count.
- `get_unread_notification_count(user_id, category_filter=None)`
- `mark_notification_as_read(notif_id, user_id)` — strict ownership match `{"_id": nid, "user_id": uid}`.
- `mark_notification_as_unread(notif_id, user_id)` — strict ownership match.
- `mark_all_notifications_as_read(user_id, category_filter=None)`.

---

## 9. `services/official_notification_service.py` (556 lines)

- **Constants:** `OFFICIAL_NOTIFICATION_SCOPES = ["university", "selected_departments", "department"]`, `OFFICIAL_NOTIFICATION_STATUSES = ["published", "archived"]`.
- **ID Generation:** `_generate_official_notification_id(db)` → `NOT-YYYY-XXXXX`.
- **Permission Helpers:**
  - `can_user_create_official_notification(user, db=None)` — SA always, HOD own dept, Dept Admin **only** if active `admin_user_id` AND `dept_admin_can_publish_official_notifications == True`.
  - `can_user_manage_official_notification(user, notif_doc, db=None)` — SA (`university`/`selected_departments`/own upload), HOD or authorized Dept Admin (own dept `department` scope).
  - `can_user_view_official_notification(user, notif_doc, db=None)` — archived visible only to managers; published checked by scope/dept.
  - `build_official_notification_visibility_query(user, db=None, include_archived=False)`.
- **Operations:** `create_official_notification`, `edit_official_notification` (preserves existing PDF if `new_pdf_meta` omitted), `archive_official_notification`, `list_official_notifications_paginated`, `count_visible_official_notifications`, `get_dashboard_official_comms(user, db=None, limit=4)` (shared KPI helper for all 6 role dashboards).

---

## 10. `services/pagination_service.py` (138 lines)

- **Constants:** `ALLOWED_PAGE_SIZES = (10, 20, 50, 100)`, `DEFAULT_PAGE_SIZE = 10`, `MAX_PAGE_SIZE = 100`.
- `parse_pagination_params(args, ...)` — reads `page` and `page_size`/`per_page`; clamps negative/invalid values and snaps non-standard sizes to nearest allowed value.
- `build_pagination_meta(total_count, page, page_size, allowed_sizes)` — clamps `page <= total_pages`, computes `start_index`, `end_index`, `has_prev`, `has_next`, `prev_page`, `next_page`, windowed `page_numbers` (`±2`).
- `paginate_cursor(collection, query, sort_spec, page, page_size, projection=None, allowed_sizes)` — MongoDB `count_documents` + `skip` + `limit`.
- `paginate_aggregation(collection, pipeline_stages, page, page_size, allowed_sizes)` — aggregation `$count` + `$skip` + `$limit`.
- `paginate_sequence(items, page, page_size, allowed_sizes)` — slices already-enriched Python lists (used in unified member directory sorting & global search).

---

## 11. `services/search_service.py` (423 lines)

- `can_user_view_member_profile(viewer, target_user_doc)` — returns `(allowed, include_contact_phone, error_reason)`.
  - Blocks lower roles from viewing `super_admin`.
  - Blocks `student` from viewing other students.
  - Hides personal phone numbers for peer faculty/staff & student-to-faculty/staff directory views.
- `perform_global_search(query_str, user, limit_per_section=10)` — caches department names once, escapes query via `escape_regex()`, runs role-authorized MongoDB queries across **6 categories**:
  1. `applications` (`FTR-YYYY-XXXXX`, subject, applicant, status, dept names)
  2. `students` (name, username, email, dept, reg number, program — students see **only themselves**)
  3. `faculty` (`Academic Staff` in own dept, or all for SA)
  4. `staff` (`Administrative Staff` in own dept, or all for SA)
  5. `official_notifications` (via `build_official_notification_visibility_query`)
  6. `official_news` (via `build_news_feed_query(..., view_mode="active")`)

---

## 12. `services/security_utils.py` (211 lines)

See [03-authentication-and-security.md](./03-authentication-and-security.md) for full details:
- `escape_regex(text)`
- `sanitize_html(raw_html)`
- `validate_magic_bytes(header_bytes, ext)`
- `validate_and_save_upload(file_storage, upload_dir, allowed_extensions, max_size_bytes, uploader_id=None, uploader_name=None)`
- `safe_resolve_upload_path(upload_dir, filename)`

---

## 13. `services/session_service.py` (163 lines)

- `create_user_session(user_id)`
- `validate_active_session(user)`
- `invalidate_current_session(reason="logout")`
- `revoke_user_sessions(user_id, exclude_token=None, reason="security_revocation")`

---

## 14. `services/student_import.py` (339 lines)

- `REQUIRED_HEADERS`: `["student_name", "registration_number", "email", "phone", "program", "academic_semester"]` (accepts legacy `semester` column header as fallback).
- `generate_sample_csv()` — 3 sample rows (`BSCS-001`, `BSCS-002`, `BSSE-101`).
- `generate_temporary_password(length=10)` — cryptographically random (`secrets`) password containing uppercase, lowercase, digit, and special char (`!@#$%&*`).
- `process_student_csv(csv_text, department_id)` — validates headers, every row's name/reg_num/email/phone/program/academic_semester (falls back to `validate_semester()` 1–12 if needed), detects intra-batch and DB duplicates, auto-derives unique lowercase usernames from registration number, forces `must_change_password=True`, and returns summary dict (`success`, `total_rows`, `imported_count`, `failed_count`, `duplicate_count`, `invalid_count`, `failed_rows`, `credentials`, `error_message`).

---

## 15. `services/validation.py` (294 lines)

| Function | Rule |
| :--- | :--- |
| `validate_name(name)` | 2–100 chars; regex `^[a-zA-Z\s\.\'\-]+$` (no numbers). |
| `validate_email(email)` | Lowercased, 5–120 chars, valid domain & TLD ≥2 chars. |
| `validate_phone(phone)` | Normalizes Pakistani (`03001234567` / `923001234567` → `+923001234567`), `00` prefix → `+`, and E.164 international (`+` + 8–15 digits). |
| `validate_password(password, confirm_password=None)` | Min 8 chars, ≥1 uppercase, ≥1 lowercase, ≥1 digit; checks match if `confirm_password` supplied. |
| `validate_username(username)` | Lowercased, 3–30 chars, `^[a-zA-Z0-9_\.\-]{3,30}$`. |
| `validate_code(code, field_name="Code")` | Uppercased, 2–30 chars, `^[a-zA-Z0-9_\-\.\/]{2,30}$`. |
| `validate_designation(designation, department_id=None, category="Academic Staff")` | Matches standard `FACULTY_DESIGNATIONS` or dept custom designation in `db.custom_designations`. |
| `validate_hod_eligibility(designation, department_id, exclude_faculty_id=None)` | `Lecturer` & `Assistant Professor` rejected; `Professor` always eligible; `Associate Professor` eligible **only** if dept has zero other active `Professor`s. |
| `validate_academic_session(session_name)` | Title-cased match of `^(Spring\|Fall\|Summer)\s+(20\d{2})$`. |
| `validate_semester(semester)` | Legacy integer 1–12 check (used as CSV import fallback). |
