# 05 — Complete Routes & API Reference

Every route defined in `app.py` and across all **10 Flask Blueprints** in `routes/`, including URLs, HTTP methods, authentication/RBAC decorators, query/form parameters, behavior, and response templates/JSON payloads.

> **CSRF Note:** Flask-WTF `CSRFProtect` is enabled globally. Every `POST` endpoint requires a valid CSRF token (`csrf_token` form field or `X-CSRFToken` HTTP header for AJAX).

---

## 1. Root & App-Level Routes (`app.py`)

| Endpoint | Methods | Auth | Purpose / Response |
| :--- | :--- | :--- | :--- |
| `/` | `GET` | Public | If authenticated, redirects to role dashboard. Otherwise renders `landing.html` with `needs_initial_setup`. |
| `/api/designations` | `GET` | `@login_required` | Params: `category`, `dept_id` / `department_id` (defaults to `current_user.department_id`). Returns JSON `{success, category, designations}` or `{success, designations_map}`. |

---

## 2. Authentication Blueprint — `auth_bp` (`routes/auth_routes.py`, no prefix)

| Endpoint | Methods | Auth | Params / Payload | Behavior & Response |
| :--- | :--- | :--- | :--- | :--- |
| `/setup` | `GET, POST` | Public (auto-locks to `403` once 1st user exists) | `full_name`, `email`, `password`, `confirm_password` | Renders `setup_super_admin.html` or creates first `super_admin` via `register_first_super_admin()`, redirects to `/login`. Blocked attempts log `blocked_initial_setup_attempt`. |
| `/login` | `GET, POST` | Public | `identifier` (username or email), `password`, optional `?next=/...` | Rate-limits (`429` if exceeded), verifies `scrypt` hash, checks user & dept active status, calls `create_user_session()`, logs in via Flask-Login, enforces `must_change_password` redirect, validates open-redirect-safe `?next=`, else redirects to role dashboard. Renders `login.html`. |
| `/logout` | `GET` | `@login_required` | — | Logs `logout` audit event, invalidates `db.user_sessions` token, clears Flask session, redirects to `/login`. |
| `/api/session/keepalive` | `POST` | `@login_required` | `X-CSRFToken` | Calls `validate_active_session()` to refresh `last_activity_at`. Returns `{ok: true, remaining_seconds}` or `401`. |
| `/change-password` | `GET, POST` | `@login_required` | `current_password`, `new_password`, `confirm_password` | Verifies current password, validates strength & mismatch, hashes new password, clears `must_change_password`, revokes all other sessions (`exclude_token=current`), logs `password_changed`. Renders `change_password.html`. |
| `/access-denied` | `GET` | Public | — | Renders `access_denied.html` with HTTP `403`. |

---

## 3. Super Admin Blueprint — `super_admin_bp` (`routes/super_admin.py`, prefix `/super-admin`)

All routes require `@super_admin_required`.

### Dashboard & Departments

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/super-admin/dashboard` | `GET` | — | University-wide KPI stats (depts, HODs, faculty, staff, students, users, apps, official comms) + recent records. Renders `super_admin/dashboard.html`. |
| `/super-admin/departments` | `GET` | `page`, `page_size`, `search`, `status` | Paginated department list with HOD & member counts. Renders `super_admin/departments.html`. |
| `/super-admin/departments/add` | `GET, POST` | `name`, `code`, `description`, `is_active`, `hod_user_id` | Creates department with unique uppercase code and optional unassigned HOD. Renders `super_admin/department_form.html`. |
| `/super-admin/departments/edit/<dept_id>` | `GET, POST` | `name`, `code`, `description`, `is_active`, `hod_user_id` | Edits department and swaps HOD `department_id` link if changed. Renders `super_admin/department_form.html`. |
| `/super-admin/departments/view/<dept_id>` | `GET` | — | Shows dept details, HOD, faculty, staff, students, and HOD history. Renders `super_admin/department_details.html`. |
| `/super-admin/departments/toggle/<dept_id>` | `POST` | — | Soft-activates/deactivates a department. |

### HOD Management

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/super-admin/hods` | `GET` | `page`, `page_size`, `search`, `status` | Paginated HOD list enriched with dept & faculty designation. Renders `super_admin/hods.html`. |
| `/super-admin/hods/add` | `GET, POST` | `full_name`, `username`, `email`, `phone`, `designation`, `qualification`, `department_id`, `password`, `confirm_password`, `is_active` | Creates HOD user + linked faculty record (enforces HOD designation eligibility). Renders `super_admin/hod_form.html`. |
| `/super-admin/hods/edit/<user_id>` | `GET, POST` | `full_name`, `email`, `phone`, `designation`, `is_active` | Updates HOD & synced faculty record. Renders `super_admin/hod_form.html`. |
| `/super-admin/hods/replace/<dept_id>` | `GET, POST` | `faculty_id` | Appoints eligible active dept faculty as HOD, demotes previous HOD to `faculty`, records `hod_history`. Renders `super_admin/replace_hod.html`. |
| `/super-admin/hod-history` | `GET` | `page`, `page_size`, `department` | Paginated HOD appointment/replacement log. Renders `super_admin/hod_history.html`. |
| `/super-admin/hods/toggle/<user_id>` | `POST` | — | Activates/deactivates HOD account (syncs faculty & `departments.hod_user_id`, revokes sessions on deactivate). |
| `/super-admin/hods/reset-password/<user_id>` | `POST` | `new_password`, `confirm_password`, `must_change` | Resets HOD password and revokes active sessions. |

### Read-Only Directories, Monitoring & Audit Logs

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/super-admin/faculty` | `GET` | `page`, `page_size`, `search`, `department`, `status`, `sort` (`newest` \| `name_asc` \| `id_asc`) | Paginated read-only faculty directory. Renders `super_admin/faculty.html`. |
| `/super-admin/students` | `GET` | `page`, `page_size`, `search`, `department`, `program`, `batch` (`academic_semester`/`semester`), `status`, `sort` (`roll_asc` \| `roll_desc` \| `name_asc`) | Paginated read-only student directory. Renders `super_admin/students.html`. |
| `/super-admin/students/sample-csv` | `GET` | — | Downloads `sample_students.csv`. |
| `/super-admin/members` | `GET` | `page`, `page_size`, `search`, `department`, `category`, `role`, `status`, `sort` (`code_asc` \| `name_asc` \| `newest`) | Paginated university-wide member directory (excludes `super_admin`). Renders `super_admin/members.html`. |
| `/super-admin/applications` | `GET` | `page`, `page_size`, `search`, `department`, `status`, `date` (`YYYY-MM-DD`), `sort` (`newest` \| `oldest`) | Paginated read-only application monitoring across all departments. Renders `super_admin/applications.html`. |
| `/super-admin/audit-logs` | `GET` | `page`, `page_size`, `search`, `action`, `resource_type`, `role` | Paginated immutable audit log viewer. Renders `super_admin/audit_logs.html`. |

### Explicit `403` Governance Guard Routes (Blocked Mutations)

All return `403 Forbidden`:
- `GET/POST /super-admin/faculty/add`
- `GET/POST /super-admin/faculty/edit/<fac_id>`
- `POST /super-admin/faculty/toggle/<fac_id>`
- `POST /super-admin/faculty/reset-password/<fac_id>`
- `GET/POST /super-admin/members/add`
- `GET/POST /super-admin/members/edit/<user_id>`
- `POST /super-admin/members/toggle/<user_id>`
- `POST /super-admin/members/reset-password/<user_id>`
- `GET/POST /super-admin/appoint-admin` (alias `/super-admin/dept-admin/appoint`)
- `GET/POST /super-admin/students/add`
- `GET/POST /super-admin/students/edit/<stu_id>`
- `POST /super-admin/students/toggle/<stu_id>`
- `POST /super-admin/students/reset-password/<stu_id>`
- `GET/POST /super-admin/students/import-csv`

---

## 4. HOD Blueprint — `hod_bp` (`routes/hod_routes.py`, prefix `/hod`)

All routes require `@hod_required` and strictly scope to `get_hod_department()`.

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/hod/dashboard` | `GET` | — | Pending approvals, dept app stats, member breakdown, current Dept Admin, official comms KPIs. Renders `hod/dashboard.html`. |
| `/hod/pending-approvals` | `GET` | `page`, `page_size`, `search` | Paginated queue where `current_department_id == dept` and `status == "pending_hod_approval"`. Renders `hod/pending_approvals.html`. |
| `/hod/decision/<app_id>` | `POST` | `decision` (`approve` \| `reject` \| `return` \| `forward_next`), `remarks`, `confidential_notes`, `next_department_id` (for `forward_next`), `return_to_user_id` (for `return`) | Dispatches to `hod_decision()`, `hod_return_for_revision()`, or `hod_forward_to_next_department()`. |
| `/hod/reopen/<app_id>` | `POST` | `reason` (mandatory) | Reopens a closed application via `reopen_application()`. |
| `/hod/appoint-admin` | `GET, POST` | `admin_user_id` | Shows eligible Academic/Administrative Staff + appointment history; POST appoints/replaces Dept Admin (resets delegated PDF permission on replacement). Renders `hod/appoint_admin.html`. |
| `/hod/revoke-admin` | `POST` | — | Revokes active Dept Admin, restores base role, resets PDF permission. |
| `/hod/official-notification-permission` | `POST` | `permission_action` (`grant` \| other=revoke) | Grants or revokes Dept Admin direct publishing rights for Official Notifications (PDF). |
| `/hod/applications` | `GET` | `page`, `page_size`, `status`, `search`, `sort` | Paginated applications involving the HOD's department (origin, destination, or current). Renders `hod/applications.html`. |
| `/hod/members` | `GET` | `page`, `page_size`, `category`, `search` | Paginated read-only department roster. Renders `hod/members.html`. |

---

## 5. Department Admin Blueprint — `department_admin_bp` (`routes/department_admin.py`, prefix `/department-admin`)

All routes require `@department_admin_or_hod_required` and strictly scope to `get_department_context()`.

### Dashboard, Profile & Members

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/department-admin/dashboard` | `GET` | — | Dept member/app/custom-designation stats + official comms widget. Renders `department_admin/dashboard.html`. |
| `/department-admin/department-profile` | `GET` | — | Dept profile, HOD, Dept Admin, category counts. Renders `department_admin/department_profile.html`. |
| `/department-admin/members` | `GET` | `page`, `page_size`, `search`, `category`, `status`, `batch`, `sort` (`code_asc` \| `name_asc` \| `newest`) | Unified paginated member hub across all 3 categories (matches student reg numbers too). Renders `department_admin/members.html`. |
| `/department-admin/members/add` | `GET, POST` | `full_name`, `username`, `email`, `phone`, `password`, `confirm_password`, `member_category`, `designation`, `system_role`, `identifier_code`, `program`, `academic_semester`, `qualification`, `is_active`, `?category=` | Rejects forged cross-dept `department_id` & unauthorized privileged `system_role` (`403`). Creates member via `create_department_member()`. Renders `department_admin/member_form.html`. |
| `/department-admin/members/edit/<user_id>` | `GET, POST` | `full_name`, `email`, `phone`, `designation`, `program`, `academic_semester`, `qualification`, `is_active` | Blocks editing `super_admin` and blocks Dept Admin from editing `hod`. Rejects dept/role tampering. Renders `department_admin/member_form.html`. |
| `/department-admin/members/toggle/<user_id>` | `POST` | — | Activates/deactivates dept member (cannot toggle self, SA, or HOD as Dept Admin). |
| `/department-admin/members/reset-password/<user_id>` | `POST` | `new_password` | Resets password with `must_change_password=True` and revokes active sessions. |

### Custom Designations & Convenience Routes

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/department-admin/custom-designations` | `GET, POST` | `category`, `designation_name` | Lists and adds department-specific custom designations. Renders `department_admin/custom_designations.html`. |
| `/department-admin/custom-designations/delete/<custom_id>` | `POST` | — | Deletes custom designation if no member in dept currently holds it. |
| `/department-admin/api/designations` | `GET` | `category` (optional) | JSON dynamic designations for logged-in user's department. |
| `/department-admin/faculty` | `GET` | — | Redirects → `/department-admin/members?category=Academic+Staff`. |
| `/department-admin/students` | `GET` | — | Redirects → `/department-admin/members?category=Student`. |
| `/department-admin/students/add` | `GET, POST` | — | Redirects → `/department-admin/members/add?category=Student`. |
| `/department-admin/students/advance-semester/<stu_id>` | `GET, POST` | `academic_semester` | Updates a student's academic session in place. Renders `department_admin/advance_semester.html`. |

### Bulk CSV Import

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/department-admin/students/import-csv` | `GET, POST` | `csv_file` (`.csv`, UTF-8-SIG or Latin-1) | Runs `process_student_csv()`, stores summary report & generated temp credentials in Flask session for post-redirect display. Renders `department_admin/import_students.html`. |
| `/department-admin/students/sample-csv` | `GET` | — | Downloads `sample_students.csv`. |

### Department Application Workflow

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/department-admin/applications` | `GET` | `page`, `page_size`, `status`, `search`, `sort` | Paginated applications currently residing in this department. Renders `department_admin/applications.html`. |
| `/department-admin/assign/<app_id>` | `POST` | `assigned_to_user_id`, `remarks` | Assigns/reassigns to active Faculty or Staff in current dept via `assign_application()`. |
| `/department-admin/submit-to-hod/<app_id>` | `POST` | `remarks` | Sends routine file directly to HOD for formal approval. |
| `/department-admin/forward/<app_id>` | `POST` | — | **Policy guard:** flashes warning that cross-department forwarding belongs exclusively to HOD and redirects to view. |
| `/department-admin/complete/<app_id>` | `POST` | — | **Policy guard:** flashes warning that applications close automatically upon HOD decision and redirects to view. |

---

## 6. Applications, Notifications, Search & Member Profile — `application_bp` (`routes/application_routes.py`, prefix `/applications`)

All routes require `@login_required` plus object-level checks (`can_access_application()`).

### Application Workflow

| Endpoint | Methods | Params | Behavior / Template |
| :--- | :--- | :--- | :--- |
| `/applications/create` | `GET, POST` | `destination_department_id`, `subject`, `body`, `remarks`, `attachments[]` | Blocked for `super_admin`. Validates & saves multi-file uploads under `static/uploads/applications/` (cleans up on error). Calls `create_application()`. Renders `applications/create.html`. |
| `/applications/my-requests` | `GET` | `page`, `page_size`, `status`, `search`, `sort` | Paginated applications sent by `current_user` + status counts. Renders `applications/my_requests.html`. |
| `/applications/assigned-to-me` | `GET` | `page`, `page_size`, `search`, `status` | Paginated applications where `current_assigned_to_id` or `current_responsible_user_id` matches user. Renders `applications/assigned_to_me.html`. |
| `/applications/view/<app_id>` | `GET` | — | Full tracking detail: metadata, attachments, timeline, privacy-filtered comments, contextual action panels (Dept Admin, Assigned User, HOD). Renders `applications/view.html`. |
| `/applications/comment/<app_id>` | `POST` | `comment_text`, `visibility` (`public` \| `internal` \| `confidential`) | Blocked for `super_admin`. Confidential restricted to `hod`. Calls `add_comment()`. |
| `/applications/process/<app_id>` | `POST` | `remarks` | Records processing remarks for current responsible member via `add_processing_remarks()`. |
| `/applications/forward-to-member/<app_id>` | `POST` | `target_user_id`, `remarks` | Same-department colleague-to-colleague transfer via `forward_to_member()`. |
| `/applications/send-to-hod/<app_id>` | `POST` | `remarks` | Direct submission to HOD bypassing Dept Admin via `submit_to_hod_for_approval()`. |
| `/applications/download/<app_id>/<filename>` | `GET` | — | Verifies `can_access_application()`, filename belongs to `attachments`, and `safe_resolve_upload_path()`. Streams as attachment. |

### Personal Notifications (Category: `application` | `news`)

| Endpoint | Methods | Params | Behavior / Response |
| :--- | :--- | :--- | :--- |
| `/applications/api/notifications` | `GET` | `category` (`all` \| `application` \| `news`) | JSON `{notifications: [top 15], unread_count}`. |
| `/applications/notifications` | `GET` | `filter` (`all` \| `unread` \| `read`), `category` (`all` \| `application` \| `news`), `page`, `page_size` | Paginated Notifications Center. Renders `notifications.html`. |
| `/applications/notifications/open/<notif_id>` | `GET` | — | Verifies notification ownership **and** target app/news access before marking read, auditing, and redirecting safely. |
| `/applications/api/notifications/read/<notif_id>` | `POST` | `X-CSRFToken` | Marks owned notification read; returns `{success, unread_count}`. |
| `/applications/api/notifications/unread/<notif_id>` | `POST` | `X-CSRFToken` | Marks owned notification unread; returns `{success, unread_count}`. |
| `/applications/api/notifications/read-all` | `POST` | `category` (optional), `X-CSRFToken` | Marks all owned notifications read; returns `{success, unread_count}`. |

### Global Search & Authorized Member Profiles

| Endpoint | Methods | Params | Behavior / Response |
| :--- | :--- | :--- | :--- |
| `/applications/api/search` | `GET` | `q` | JSON search suggestions across 6 categories (max 5 per section). |
| `/applications/search` | `GET` | `q`, `page`, `page_size` | Comprehensive paginated results (up to 100 per section fetched before sequence pagination). Renders `search_results.html`. |
| `/applications/member/<user_id>` | `GET` | — | Authorizes via `can_user_view_member_profile()` (returns `403` on unauthorized access, e.g., student viewing another student; hides phone for peer views). Renders `member_profile.html`. |

---

## 7. Official News Blueprint — `news_bp` (`routes/news_routes.py`, prefix `/news`)

All routes require `@login_required`. Uploads stored in `static/uploads/news/`.

| Endpoint | Methods | Access | Params | Behavior / Template |
| :--- | :--- | :--- | :--- | :--- |
| `/news/` | `GET` | All authenticated | `page`, `page_size`, `search`, `category`, `news_type`, `department`, `audience` | Active non-expired published feed filtered strictly by backend dept/audience/designation. Renders `news/feed.html`. |
| `/news/archive` | `GET` | All authenticated | `page`, `page_size`, `search`, `category`, `news_type`, `department` | Archived & expired notices feed. Renders `news/feed.html` (`view_mode="archive"`). |
| `/news/my-submissions` | `GET` | Non-students (`403` for students) | `page`, `page_size`, `search`, `status`, `category` | Author's own drafts, pending, changes-requested & reviewed news. Renders `news/manage.html`. |
| `/news/approvals` | `GET` | `hod`, `super_admin` | `page`, `page_size`, `search`, `category` | Pending approval queue. Renders `news/manage.html`. |
| `/news/manage` | `GET` | `super_admin`, `hod`, `department_admin` | `page`, `page_size`, `search`, `category`, `status`, `department` | Full news management console. Renders `news/manage.html`. |
| `/news/create` | `GET, POST` | Non-students | `title`, `category`, `summary`, `description`, `news_type`, `target_scope`, `target_department_ids[]`, `target_audiences[]`, `target_designations[]`, `priority`, `is_pinned`, `publish_date`, `expiry_date`, `submit_action`, `featured_image`, `attachments[]` | SA/HOD/Dept Admin can publish or draft; Faculty/Staff can only draft or submit for HOD approval. Renders `news/form.html`. |
| `/news/view/<news_id>` | `GET` | `can_user_view_news()` | — | Detail view with sanitized HTML, featured image, attachments, audit timeline, and role actions. Renders `news/view.html`. |
| `/news/edit/<news_id>` | `GET, POST` | `can_user_edit_news()` | Same fields as create | Edits news; Faculty/Staff edits on `published`/`changes_requested` re-trigger `pending_approval`. Renders `news/form.html`. |
| `/news/submit/<news_id>` | `POST` | Author / SA | — | Submits `draft` or `changes_requested` item to dept HOD. |
| `/news/review/<news_id>` | `POST` | Dept `hod` / `super_admin` | `decision` (`approve` \| `reject` \| `request_changes`), `remarks`, optional adjusted `target_scope`, `target_department_ids[]`, `target_audiences[]`, `target_designations[]` | Approves & publishes (notifies eligible audience), rejects (reason mandatory), or requests changes (instructions mandatory). |
| `/news/pin/<news_id>` | `POST` | `super_admin`, `hod`, `department_admin` | — | Toggles `is_pinned`. |
| `/news/status/<news_id>` | `POST` | `super_admin`, `hod`, `department_admin` | `target_status` (`archived` \| `draft` \| `published`) | Archives, unpublishes, or republishes. |
| `/news/download/<news_id>/<filename>` | `GET` | `can_user_view_news()` | `?inline=1` for image/inline display | Validates filename belongs to `attachments` or `featured_image` and serves safely. |
| `/news/api/feed` | `GET` | All authenticated | `page`, `page_size`, `search`, `category`, `mode` (`active` \| `archive`) | JSON `{items, pagination}`. |

---

## 8. Official Notifications (PDF Circulars) — `official_notifications_bp` (`routes/official_notification_routes.py`, prefix `/official-notifications`)

All routes require `@login_required`. PDFs stored in `static/uploads/official_notifications/`.

| Endpoint | Methods | Access | Params | Behavior / Response |
| :--- | :--- | :--- | :--- | :--- |
| `/official-notifications/` | `GET` | All authenticated | `page`, `page_size`, `view` (`active` \| `archived`), `search`, `scope`, `department_id` (SA only), `date_from`, `date_to` | Scoped list of PDF circulars. `archived` view restricted to managers. Renders `official_notifications/list.html`. |
| `/official-notifications/create` | `GET, POST` | SA, HOD, or HOD-authorized Dept Admin (`403` otherwise) | `subject`, `pdf_file` (`.pdf`, max 10 MB, `%PDF-`), `scope` (SA only), `target_department_ids[]` (SA only) | Validates & saves PDF, creates `NOT-YYYY-XXXXX` doc (cleans up orphan file on failure). Renders `official_notifications/create.html`. |
| `/official-notifications/view/<notification_id>` | `GET` | `can_user_view_official_notification()` | — | Embedded PDF viewer with Print, Download & Open Raw controls. Renders `official_notifications/view.html`. |
| `/official-notifications/file/<notification_id>` | `GET` | `can_user_view_official_notification()` | — | Streams inline PDF (`mimetype="application/pdf"`, `as_attachment=False`, `X-Content-Type-Options: nosniff`). |
| `/official-notifications/download/<notification_id>` | `GET` | `can_user_view_official_notification()` | — | Streams original PDF as attachment, logs `official_notification_downloaded` audit event. |
| `/official-notifications/edit/<notification_id>` | `GET, POST` | `can_user_manage_official_notification()` | `subject`, optional `pdf_file`, `scope` & `target_department_ids[]` (SA only) | Updates metadata; preserves existing PDF if no replacement uploaded. Renders `official_notifications/edit.html`. |
| `/official-notifications/archive/<notification_id>` | `POST` | `can_user_manage_official_notification()` | `target_status` (`archived` \| `published`) | Archives or restores circular (no destructive delete). |

---

## 9. Role Portal Blueprints — `faculty_bp`, `staff_bp`, `student_bp`

| Blueprint | Endpoint | Methods | Auth | Behavior / Template |
| :--- | :--- | :--- | :--- | :--- |
| `faculty_bp` (`routes/faculty_routes.py`) | `/faculty/dashboard` | `GET` | `@faculty_required` *(HOD also allowed)* | Assigned tasks (limit 5), my requests (limit 5), official comms KPIs. Renders `faculty/dashboard.html`. |
| `faculty_bp` | `/faculty/profile` | `GET, POST` | `@faculty_required` | Views profile; POST updates validated `phone` in `db.faculty` and `db.users`. Renders `faculty/profile.html`. |
| `staff_bp` (`routes/staff_routes.py`) | `/staff/dashboard` | `GET` | `@staff_required` | Assigned tasks (limit 5), my requests (limit 5), official comms KPIs. Renders `staff/dashboard.html`. |
| `staff_bp` | `/staff/profile` | `GET, POST` | `@staff_required` | Views profile; POST updates validated `phone` in `db.staff` and `db.users`. Renders `staff/profile.html`. |
| `student_bp` (`routes/student_routes.py`) | `/student/dashboard` | `GET` | `@student_required` | Academic profile, my requests (limit 5), official comms KPIs. Renders `student/dashboard.html`. |
| `student_bp` | `/student/profile` | `GET, POST` | `@student_required` | Views profile; POST updates validated `phone` in `db.students` and `db.users`. Renders `student/profile.html`. |
