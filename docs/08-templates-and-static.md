# 08 — Templates, Static Assets & Upload Storage

Complete inventory of all **61 Jinja2 templates**, stylesheet `static/css/style.css`, JavaScript `static/js/main.js`, inline scripts in `templates/base.html`, and upload directories.

---

## 1. Static Assets (`static/`)

### `static/css/style.css` (321 lines)
Custom responsive theme built on top of **Bootstrap 5.3.3** & **Bootstrap Icons 1.11.3** (loaded from jsDelivr CDN in `templates/base.html`):
- **CSS Variables (`:root`):** `--primary-color: #1e3a8a`, `--primary-hover: #172554`, `--sidebar-bg: #0f172a`, `--sidebar-hover: #1e293b`, `--sidebar-active: #2563eb`, `--card-shadow`, `--border-color: #e2e8f0`.
- **Layout:** `.app-wrapper` (flex), `.sidebar` (260px fixed-width dark navy sidebar with `.sidebar-header`, `.sidebar-nav`, `.sidebar-footer`), `.main-content`, `.top-navbar`, `.content-body`.
- **Components:** `.stat-card` (hover lift + `.stat-icon` / `.stat-title` / `.stat-value`), `.card`, `.card-header`, `.table` (uppercase headers, hover row), `.badge-active` / `.badge-inactive`, `.form-label` / `.form-control` / `.form-select`, `.btn-primary` override.
- **PDF Viewer:** `.pdf-viewer-container` (slate `#334155`), `.pdf-embed-frame` (`76vh`, min `520px`; shrinks to `62vh`, min `360px` on mobile).
- **Responsive (`<= 991.98px`):** Slide-in mobile `.sidebar` with `.sidebar-backdrop` overlay, wrapped `.top-navbar` pushing `.global-search-wrapper` to row 2 full width.

### `static/js/main.js` (80 lines)
Vanilla JS initialized on `DOMContentLoaded`:
1. **Mobile Sidebar Toggle:** `#sidebarToggle` toggles `.show` on `.sidebar` and `#sidebarBackdrop`; backdrop click closes sidebar.
2. **Auto-Dismiss Alerts:** Closes `.alert-dismissible` Bootstrap alerts after `5000 ms`.
3. **Live Table Filter:** Keyup filter on `#liveTableSearch` filtering `.live-search-table tbody tr`.
4. **Confirmation Dialogs:** Forms with `.confirm-action` trigger `confirm(data-confirm-message)` before submit.
5. **Password Visibility Toggle:** `.toggle-password-btn` toggles `type="password"` ↔ `"text"` on input referenced by `data-target`.

### Inline JavaScript in `templates/base.html`
Handles authenticated global interactive features:
1. **`escapeHtml(text)`** — XSS-safe escaping via DOM `textContent`.
2. **Global Search Suggestions:** Debounced (`250 ms`) fetch to `/applications/api/search?q=...`, handles `401` redirect to `/login`, renders grouped suggestions across all 6 categories, clear button (`#clearSearchBtn`), outside-click dismiss.
3. **Persistent Notifications Bell:** Reads CSRF token from `<meta name="csrf-token">`, polls `/applications/api/notifications` on page load & dropdown open (`show.bs.dropdown`), renders File/News category badges, updates `#notifBadge`, wires `#markAllReadHeaderBtn` (`POST /applications/api/notifications/read-all` with `X-CSRFToken`).
4. **Session Expiry Warning Toast:** Reads `<meta name="session-remaining-seconds">`, ticks every `15 s`, shows warning toast when `<= 120 s` remain, wires `#extendSessionBtn` to `POST /api/session/keepalive` with `X-CSRFToken`.

### Upload Directories

| Path | Tracked in Git | Runtime Role |
| :--- | :--- | :--- |
| `static/uploads/` | `.gitkeep` only (`static/uploads/**` gitignored) | **Active upload root** used by `application_routes.py`, `news_routes.py`, and `official_notification_routes.py` (unless overridden by `app.config["UPLOAD_BASE_DIR"]`). |
| `static/uploads/applications/` | Created at runtime | Application attachments (`FTR-*`). |
| `static/uploads/news/` | Created at runtime | Official News featured images & attachments (`NEWS-*`). |
| `static/uploads/official_notifications/` | Created at runtime | Official Notification PDF circulars (`NOT-*`). |
| `uploads/` | `.gitkeep` only (`uploads/*` gitignored) | Referenced by `Config.UPLOAD_FOLDER`, **not used** by active routes (see [09-notes-and-discrepancies.md](./09-notes-and-discrepancies.md)). |

---

## 2. Complete Inventory of All 61 Jinja2 Templates

### A. Layout & Reusable Partials (3 files)

| Template | Type | Used By / Purpose |
| :--- | :--- | :--- |
| `templates/base.html` | Master layout | Role-specific sidebars, top navbar, global search, notification bell, flash messages, guest layout, session timeout toast, CDN Bootstrap 5.3.3 & Icons 1.11.3 |
| `templates/_pagination.html` | Partial include | Shared server-side pagination bar (`Rows:` selector `10/20/50/100`, range summary, First/Prev/windowed pages/Next/Last using `url_for_page`) |
| `templates/_dashboard_official_comms.html` | Partial include | Shared dashboard widget showing `Official Notifications (PDF)` & `Official News` KPIs + latest PDF list across all 6 role dashboards |

### B. Root / Auth / Shared Pages (10 files)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `templates/landing.html` | *(standalone)* | — | Public homepage (`GET /`); shows initial setup CTA when `needs_initial_setup=True` |
| `templates/login.html` | *(standalone)* | — | Universal login form (`GET/POST /login`) |
| `templates/setup_super_admin.html` | *(standalone)* | — | First-time Super Admin creation form (`GET/POST /setup`) |
| `templates/change_password.html` | `base.html` | — | Self password change / forced temp password change (`GET/POST /change-password`) |
| `templates/access_denied.html` | `base.html` | — | `403` / `429` error page |
| `templates/notifications.html` | `base.html` | `_pagination.html` | Paginated Notifications Center with status & category filters (`/applications/notifications`) |
| `templates/search_results.html` | `base.html` | `_pagination.html` | Paginated 6-category global search results (`/applications/search`) |
| `templates/member_profile.html` | `base.html` | — | Authorized member directory profile (`/applications/member/<user_id>`) |
| `templates/errors/404.html` | `base.html` | — | Custom 404 Not Found error page |
| `templates/errors/500.html` | `base.html` | — | Custom 500 Internal Server Error page |

### C. Applications — `templates/applications/` (4 files)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `applications/create.html` | `base.html` | — | Create application form with multi-file attachment upload (`/applications/create`) |
| `applications/my_requests.html` | `base.html` | `_pagination.html` | Sender's paginated applications (`/applications/my-requests`) |
| `applications/assigned_to_me.html` | `base.html` | `_pagination.html` | Assigned/responsible tasks queue (`/applications/assigned-to-me`) |
| `applications/view.html` | `base.html` | — | Full file detail (`47 KB`): status, attachments, timeline, 3-tier comments, Dept Admin/Faculty/Staff/HOD action panels & reopen modal (`/applications/view/<app_id>`) |

### D. Official News — `templates/news/` (4 files)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `news/feed.html` | `base.html` | `_pagination.html` | Active Official News feed & Archive feed (`/news/`, `/news/archive`) |
| `news/form.html` | `base.html` | — | Create & edit announcement form with audience/designation targeting, dates, pin, image & attachments (`/news/create`, `/news/edit/<id>`) |
| `news/manage.html` | `base.html` | `_pagination.html` | Shared listing for My Submissions, HOD Approvals Queue, and Manage News (`/news/my-submissions`, `/news/approvals`, `/news/manage`) |
| `news/view.html` | `base.html` | — | Full announcement view, featured image, attachments, audit history, HOD review panel, pin/archive controls (`/news/view/<news_id>`) |

### E. Official Notifications (PDF) — `templates/official_notifications/` (4 files)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `official_notifications/list.html` | `base.html` | `_pagination.html` | Scoped PDF notifications list with search, scope, dept (SA), date filters & active/archived tabs (`/official-notifications/`) |
| `official_notifications/create.html` | `base.html` | — | Simple PDF upload form (Subject + PDF + scope for SA) (`/official-notifications/create`) |
| `official_notifications/edit.html` | `base.html` | — | Edit metadata & optionally replace PDF (`/official-notifications/edit/<id>`) |
| `official_notifications/view.html` | `base.html` | — | Embedded inline PDF viewer with Print, Download, Open Raw & Archive controls (`/official-notifications/view/<id>`) |

### F. Super Admin — `templates/super_admin/` (13 files)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `super_admin/dashboard.html` | `base.html` | `_dashboard_official_comms.html` | University-wide dashboard (`/super-admin/dashboard`) |
| `super_admin/departments.html` | `base.html` | `_pagination.html` | Departments list (`/super-admin/departments`) |
| `super_admin/department_form.html` | `base.html` | — | Add/Edit department (`/super-admin/departments/add`, `/edit/<id>`) |
| `super_admin/department_details.html` | `base.html` | — | Full department breakdown (`/super-admin/departments/view/<id>`) |
| `super_admin/hods.html` | `base.html` | `_pagination.html` | HODs list with reset-password & toggle actions (`/super-admin/hods`) |
| `super_admin/hod_form.html` | `base.html` | — | Add/Edit HOD (`/super-admin/hods/add`, `/edit/<id>`) |
| `super_admin/replace_hod.html` | `base.html` | — | Replace HOD form (`/super-admin/hods/replace/<dept_id>`) |
| `super_admin/hod_history.html` | `base.html` | `_pagination.html` | HOD succession log (`/super-admin/hod-history`) |
| `super_admin/faculty.html` | `base.html` | `_pagination.html` | Read-only faculty directory (`/super-admin/faculty`) |
| `super_admin/students.html` | `base.html` | `_pagination.html` | Read-only student directory (`/super-admin/students`) |
| `super_admin/members.html` | `base.html` | `_pagination.html` | Read-only all-members directory (`/super-admin/members`) |
| `super_admin/applications.html` | `base.html` | `_pagination.html` | Read-only applications monitor (`/super-admin/applications`) |
| `super_admin/audit_logs.html` | `base.html` | `_pagination.html` | Filterable immutable audit log viewer (`/super-admin/audit-logs`) |

### G. HOD — `templates/hod/` (5 files)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `hod/dashboard.html` | `base.html` | `_dashboard_official_comms.html` | HOD executive dashboard (`/hod/dashboard`) |
| `hod/pending_approvals.html` | `base.html` | `_pagination.html` | Pending HOD approval queue (`/hod/pending-approvals`) |
| `hod/applications.html` | `base.html` | `_pagination.html` | Dept-involved applications (`/hod/applications`) |
| `hod/appoint_admin.html` | `base.html` | — | Appoint/revoke Dept Admin, grant/revoke Official Notification PDF permission, history (`/hod/appoint-admin`) |
| `hod/members.html` | `base.html` | `_pagination.html` | Read-only department roster (`/hod/members`) |

### H. Department Admin — `templates/department_admin/` (12 files; 4 legacy unreferenced)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `department_admin/dashboard.html` | `base.html` | `_dashboard_official_comms.html` | Dept Admin dashboard (`/department-admin/dashboard`) |
| `department_admin/department_profile.html` | `base.html` | — | Dept profile overview (`/department-admin/department-profile`) |
| `department_admin/applications.html` | `base.html` | `_pagination.html` | Incoming/current dept files (`/department-admin/applications`) |
| `department_admin/members.html` | `base.html` | `_pagination.html` | Unified 3-category member hub (`/department-admin/members`) |
| `department_admin/member_form.html` | `base.html` | — | Dynamic Add/Edit member form with category-linked designations (`/department-admin/members/add`, `/edit/<id>`) |
| `department_admin/custom_designations.html` | `base.html` | — | Custom department designations manager (`/department-admin/custom-designations`) |
| `department_admin/import_students.html` | `base.html` | — | Bulk CSV upload & import report/temp credentials (`/department-admin/students/import-csv`) |
| `department_admin/advance_semester.html` | `base.html` | — | Advance student session in place (`/department-admin/students/advance-semester/<stu_id>`) |
| `department_admin/faculty.html` | `base.html` | — | **Legacy (unreferenced):** no active route renders it; `/department-admin/faculty` redirects to `members` |
| `department_admin/faculty_form.html` | `base.html` | — | **Legacy (unreferenced):** superseded by `member_form.html` |
| `department_admin/students.html` | `base.html` | — | **Legacy (unreferenced):** no active route renders it; `/department-admin/students` redirects to `members` |
| `department_admin/student_form.html` | `base.html` | — | **Legacy (unreferenced):** superseded by `member_form.html` |

### I. Faculty, Staff & Student Portals (6 files)

| Template | Extends | Includes | Route / Purpose |
| :--- | :--- | :--- | :--- |
| `faculty/dashboard.html` | `base.html` | `_dashboard_official_comms.html` | Faculty dashboard (`/faculty/dashboard`) |
| `faculty/profile.html` | `base.html` | — | Faculty profile & phone update (`/faculty/profile`) |
| `staff/dashboard.html` | `base.html` | `_dashboard_official_comms.html` | Staff dashboard (`/staff/dashboard`) |
| `staff/profile.html` | `base.html` | — | Staff profile & phone update (`/staff/profile`) |
| `student/dashboard.html` | `base.html` | `_dashboard_official_comms.html` | Student dashboard (`/student/dashboard`) |
| `student/profile.html` | `base.html` | — | Student profile & phone update (`/student/profile`) |
