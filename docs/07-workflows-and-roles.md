# 07 — System Workflows & Governance Diagrams

Visual flowcharts and lifecycle rules for every major workflow implemented in the codebase.

---

## 1. Organizational Role Hierarchy

```mermaid
flowchart TD
    SA["Super Admin (super_admin)<br/>University-wide Governance, Depts, HODs,<br/>Univ News & PDFs, Audit Logs (Read-only Apps)"]
    HOD["Head of Department (hod)<br/>Sole App Decision / Cross-Dept Forward / Reopen Authority,<br/>Appoints Dept Admin, Dept News & Approvals, Dept PDFs"]
    DA["Department Admin (department_admin)<br/>Member Mgmt, Custom Designations, CSV Import,<br/>File Assignment, Authorized Dept News/PDFs"]
    FAC["Faculty Member (faculty)<br/>Academic Verification, Colleague Forward,<br/>Direct-to-HOD, News Proposals"]
    STF["Staff Member (staff)<br/>Physical File Handling, Colleague Forward,<br/>Direct-to-HOD, News Proposals"]
    STU["Student (student)<br/>Submits Applications, Tracks Own Requests,<br/>Views Scoped News & Official PDFs"]

    SA --> HOD
    HOD --> DA
    DA --> FAC
    DA --> STF
    DA --> STU
```

### Member Categories & Dynamic Designations

| Member Category | Base System Role | Standard Designations |
| :--- | :--- | :--- |
| **Academic Staff** | `faculty` *(or `hod` via appointment)* | Lecturer, Assistant Professor, Associate Professor, Professor, Visiting Faculty |
| **Administrative Staff** | `staff` *(or `department_admin` via appointment)* | Department Coordinator, Office Assistant, Clerk, Office Superintendent |
| **Student** | `student` | BS Student, MS Student, MPhil Student, PhD Student |

Custom designations created in `/department-admin/custom-designations` are stored in `db.custom_designations` scoped strictly to `(department_id, category, designation_name)` and **never** elevate system access roles.

---

## 2. Application / File Tracking Workflow (`FTR-YYYY-XXXXX`)

```mermaid
stateDiagram-v2
    [*] --> submitted : Create Application
    submitted --> under_processing : Dept Admin assigns<br/>to Faculty / Staff
    submitted --> pending_hod_approval : Dept Admin sends<br/>directly to HOD
    under_processing --> under_processing : Reassign OR Colleague<br/>to Colleague Forward
    under_processing --> pending_hod_approval : Faculty / Staff sends<br/>directly to HOD
    pending_hod_approval --> returned : HOD Return<br/>(mandatory instructions)
    returned --> pending_hod_approval : Resubmit to HOD
    pending_hod_approval --> forwarded : HOD Forward to<br/>Next Dept (sequential)
    forwarded --> under_processing : Next Dept Admin assigns
    forwarded --> pending_hod_approval : Next Dept Admin<br/>sends to HOD
    pending_hod_approval --> closed : HOD Approve (final dept)<br/>OR HOD Reject (any dept)
    closed --> under_processing : HOD Reopen ONLY<br/>(mandatory reason)
```

### Rules Enforced on Backend
1. **Single Responsible Person:** Assigning, reassigning, or colleague-forwarding transfers `current_responsible_user_id` immediately; the previous member loses mutation rights (read-only view preserved).
2. **Direct-to-HOD Bypass:** Once assigned Faculty/Staff finish processing, they send the file directly to the HOD (`/applications/send-to-hod/<app_id>`), bypassing Department Admin.
3. **Sequential Cross-Department Routing:** Only HOD can forward across departments (`/hod/decision/<app_id>` with `decision=forward_next`). Existing member assignments clear upon arrival at the next department.
4. **Automatic Closure & Lock:** Final destination approval or **any** rejection sets `status="closed"`, `is_closed=True`, blocking comments, assignments, forwarding, and decisions.
5. **HOD-Only Reopen:** Only an HOD of an involved department (origin, destination, or current) can reopen a closed file via `/hod/reopen/<app_id>` with a mandatory reason.
6. **Department Admin Restrictions:** `/department-admin/forward/<app_id>` and `/department-admin/complete/<app_id>` do **not** execute forwarding or manual closure — they flash policy warnings and redirect.
7. **3-Tier Comment Privacy:** `public` (all authorized viewers), `internal` (same-dept non-students + Super Admin), `confidential` (same-dept **HOD only** — never Super Admin).

---

## 3. Official News & Announcements Workflow (`NEWS-YYYY-XXXXX`)

```mermaid
flowchart LR
    subgraph Direct["Direct Publishers (SA / HOD / Dept Admin)"]
        D1[Create News] -->|Save Draft| DRAFT[draft]
        D1 -->|Publish| PUB[published]
    end
    subgraph Proposers["Faculty / Staff"]
        P1[Create Proposal] -->|Save Draft| DRAFT
        P1 -->|Submit| PEND[pending_approval]
        DRAFT -->|/news/submit| PEND
    end
    PEND -->|HOD Review: approve| PUB
    PEND -->|HOD Review: request_changes| CHG[changes_requested]
    PEND -->|HOD Review: reject| REJ[rejected]
    CHG -->|Edit & Resubmit| PEND
    PUB -->|Archive / Expiry Date passed| ARCH[archived]
    ARCH -->|Republish| PUB
```

- **Visibility:** Enforced inside MongoDB queries (`build_news_feed_query`) and detail/download endpoints (`can_user_view_news`) matching `target_scope`, `target_department_ids`, `target_audiences`, and optional `target_designations`.
- **Notifications:** When published, alerts go **only** to active users matching the final approved audience and target departments.
- **Pinning:** `is_pinned=True` keeps announcements at the top of the feed (SA, HOD, or same-dept Dept Admin only).
- **Rich HTML:** Sanitized via BeautifulSoup4 allowlist before saving to MongoDB.

---

## 4. Official Notifications (Formal PDF Circulars — `NOT-YYYY-XXXXX`)

Distinct from **Official News** and **Personal Notifications** — designed for scanned/signed official PDF letters preserving original letterhead, stamps, and signatures.

- **Publishing Authority:**
  - **Super Admin:** `university` (all departments) or `selected_departments`.
  - **HOD:** `department` (own department only).
  - **Department Admin:** `department` **only** when HOD enables `dept_admin_can_publish_official_notifications` via `/hod/official-notification-permission`. Replacing or revoking the Department Admin automatically resets this flag to `False`.
  - **Faculty / Staff / Students:** View & download authorized PDFs only (`403` on create/edit/archive).
- **PDF Validation:** `.pdf` extension, `%PDF-` magic-byte header, max 10 MB, UUID-prefixed storage under `static/uploads/official_notifications/`.
- **Viewing & Archiving:** Inline viewer (`/official-notifications/view/<id>`) streams `/official-notifications/file/<id>` inside an `<iframe>`, with Print, Download (`/download/<id>` — audit logged), and Open Raw controls. Editing metadata preserves the existing PDF if no new file is uploaded. Archiving hides circulars from regular users while keeping them accessible to managers.

---

## 5. Personal Notification Center & Redirect Guard

- Categories: `application` (badge: **File**) and `news` (badge: **News**).
- Deduplication window: `5` seconds per `(user_id, category, title, link)`.
- Opening a notification hits **`GET /applications/notifications/open/<notif_id>`**:
  1. Verifies notification belongs strictly to `current_user`.
  2. Independently checks authorization on the target application (`can_access_application`) or news (`can_user_view_news`).
  3. Marks `is_read=True` with `read_at` timestamp and logs `notification_marked_read`.
  4. Redirects safely to the relative resource URL.

---

## 6. Bulk Student CSV Import Flow

1. Admin/HOD downloads template from `/department-admin/students/sample-csv`.
2. Uploads `.csv` (`utf-8-sig` or `latin-1`) at `/department-admin/students/import-csv`.
3. Required columns: `student_name`, `registration_number`, `email`, `phone`, `program`, `academic_semester` *(legacy `semester` header & numeric values 1–12 also accepted as fallback)*.
4. `process_student_csv()` validates each row, skips intra-batch & DB duplicates, creates `users` + `students` records with unique registration-based usernames, generates cryptographically random 10-char temporary passwords, and sets `must_change_password=True`.
5. Displays summary counts, failed row reasons, and one-time temporary credentials stored in Flask session (popped on subsequent GET).

---

## 7. Global Search Flow (6 Authorized Entities)

1. User types ≥2 characters in top navbar `#globalSearchInput` (`templates/base.html`).
2. `250 ms` debounce triggers `GET /applications/api/search?q=<query>` (returns top 5 per section).
3. Pressing Enter opens `/applications/search?q=<query>` (fetches up to 100 per section, then paginates via `paginate_sequence`).
4. Backend (`services/search_service.py`) escapes query with `escape_regex()` and filters strictly by role & department across:
   `Applications` · `Official Notifications` · `Official News` · `Students` *(self-only for student role)* · `Faculty` · `Administrative Staff`.
5. Clicking a person opens `/applications/member/<user_id>` where `can_user_view_member_profile()` enforces access and masks personal phone numbers on peer/student directory views.
