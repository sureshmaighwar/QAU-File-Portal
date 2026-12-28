# 04 — Database Schema & MongoDB Reference

Complete breakdown of `database.py`, all **19 MongoDB collections**, field structures, indexes, atomic counters, academic sessions, and maintenance utilities.

---

## 1. `database.py` (308 lines)

| Function | Purpose |
| :--- | :--- |
| `get_client()` | Lazy singleton `MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=3000)`; pings `admin` to verify connectivity and prints Windows startup guidance on failure. |
| `get_db()` | Returns singleton `client[Config.DATABASE_NAME]`. |
| `check_mongo_connection()` | Opens a temporary client (`serverSelectionTimeoutMS=2000`), pings `admin`, returns `(bool, message)`. |
| `to_object_id(val)` | Safely converts string/ObjectId to `bson.ObjectId`, returning `None` if empty or invalid. |
| `init_db_indexes(db=None)` | Creates all unique, single-field, and compound indexes; backfills missing `category: "application"` on legacy `notifications`; seeds 12 default `academic_sessions` (`Fall 2024`–`Spring 2030`) if empty. |
| `get_academic_sessions(active_only=True)` | Returns ordered session name list from `db.academic_sessions` (falls back to the 12 default sessions if unavailable). |
| `add_academic_session(session_name)` | Adds a new unique academic session (case-insensitive check, `len >= 4`, incremented `order`). |
| `enforce_demo_seed_safeguard(script_name, allow_flag=False)` | Guard helper that permits demo seeding only on `*test*` DBs, or non-production DBs with explicit `--allow-demo-seed` / `ALLOW_DEMO_SEED=true`. |

---

## 2. Entity Relationship Diagram

```mermaid
erDiagram
    DEPARTMENTS ||--o{ USERS : contains
    DEPARTMENTS ||--o{ FACULTY : employs
    DEPARTMENTS ||--o{ STAFF : employs
    DEPARTMENTS ||--o{ STUDENTS : enrolls
    DEPARTMENTS ||--o{ CUSTOM_DESIGNATIONS : defines
    DEPARTMENTS ||--o{ HOD_HISTORY : tracks
    DEPARTMENTS ||--o{ DEPT_ADMIN_HISTORY : tracks

    USERS ||--o| FACULTY : linked_record_id
    USERS ||--o| STAFF : linked_record_id
    USERS ||--o| STUDENTS : linked_record_id
    USERS ||--o{ USER_SESSIONS : owns
    USERS ||--o{ NOTIFICATIONS : receives
    USERS ||--o{ AUDIT_LOGS : triggers

    USERS ||--o{ APPLICATIONS : submits
    APPLICATIONS ||--o{ APPLICATION_HISTORY : logs
    APPLICATIONS ||--o{ APPLICATION_COMMENTS : contains

    USERS ||--o{ NEWS : publishes
    NEWS ||--o{ NEWS_HISTORY : logs

    USERS ||--o{ OFFICIAL_NOTIFICATIONS : uploads
```

---

## 3. All 19 MongoDB Collections

### A. Organizational & User Collections

#### 1. `departments`
- **Fields:** `_id`, `name`, `code` (uppercase unique), `description`, `hod_user_id` (ObjectId | None), `admin_user_id` (ObjectId | None), `dept_admin_can_publish_official_notifications` (bool), `dept_admin_notif_perm_updated_at`, `dept_admin_notif_perm_by_id`, `dept_admin_notif_perm_by_name`, `is_active` (bool), `created_at`, `updated_at`.
- **Indexes:** `code` (**unique**), `name`.

#### 2. `users`
- **Fields:** `_id`, `full_name`, `username` (lowercase unique), `email` (lowercase unique), `password_hash` (`scrypt`), `phone`, `role` (`super_admin` | `hod` | `department_admin` | `faculty` | `staff` | `student`), `previous_base_role` (optional when promoted to `department_admin`), `member_category` (`Academic Staff` | `Administrative Staff` | `Student`), `designation`, `department_id` (ObjectId | None for SA), `linked_record_id` (ObjectId | None), `allow_cross_dept_news` (optional bool checked for Dept Admin cross-dept news), `is_active` (bool), `must_change_password` (bool), `created_at`, `updated_at`.
- **Indexes:** `username` (**unique**), `email` (**unique**), `role`, `member_category`, `designation`, `department_id`.

#### 3. `faculty`
- **Fields:** `_id`, `user_id`, `faculty_id` (uppercase unique), `full_name`, `email` (unique), `phone`, `member_category` (`"Academic Staff"`), `designation`, `qualification`, `department_id`, `is_active`, `joining_date`, `created_at`, `updated_at`.
- **Indexes:** `faculty_id` (**unique**), `email` (**unique**), `user_id`, `department_id`, `designation`.

#### 4. `staff`
- **Fields:** `_id`, `user_id`, `employee_id` (uppercase unique), `full_name`, `email` (unique), `phone`, `member_category` (`"Administrative Staff"`), `designation`, `qualification`, `department_id`, `is_active`, `created_at`, `updated_at`.
- **Indexes:** `employee_id` (**unique**), `email` (**unique**), `user_id`, `department_id`, `member_category`, `designation`.

#### 5. `students`
- **Fields:** `_id`, `user_id`, `registration_number` (uppercase unique), `full_name`, `email` (unique), `phone`, `program` (uppercase, e.g. `BSCS`), `academic_semester` (e.g. `"Fall 2026"`), `member_category` (`"Student"`), `designation` (e.g. `BS Student`, `MS Student`, `MPhil Student`, `PhD Student`), `department_id`, `admission_date`, `is_active`, `created_at`, `updated_at`.
- **Indexes:** `registration_number` (**unique**), `email` (**unique**), `user_id`, `department_id`, `academic_semester`, compound `(department_id ↑, program ↑, academic_semester ↑)`.

#### 6. `custom_designations`
- **Fields:** `_id`, `department_id`, `department_name`, `category`, `designation_name` (Title Case), `created_by` (ObjectId | None), `created_at`.
- **Indexes:** compound `(department_id ↑, category ↑, designation_name ↑)` (**unique**), `department_id`.

#### 7. `hod_history`
- **Fields:** `_id`, `department_id`, `department_name`, `previous_hod_user_id`, `previous_hod_name`, `new_hod_user_id`, `new_hod_name`, `appointment_date`, `replacement_date`, `changed_by_user_id`, `changed_by_name`, `notes`, `created_at`.
- **Indexes:** `department_id`, `appointment_date`.

#### 8. `dept_admin_history`
- **Fields:** `_id`, `department_id`, `department_name`, `previous_admin_user_id`, `previous_admin_name`, `new_admin_user_id`, `new_admin_name`, `appointment_date`, `appointed_by_user_id`, `appointed_by_name`, `notes`, `created_at`.
- **Indexes:** `department_id`, `appointment_date`.

#### 9. `academic_sessions`
- **Fields:** `_id`, `session_name` (unique, e.g. `"Fall 2026"`), `order` (int), `is_active` (bool).
- **Default seeded values:** `Fall 2024`, `Spring 2025`, `Fall 2025`, `Spring 2026`, `Fall 2026`, `Spring 2027`, `Fall 2027`, `Spring 2028`, `Fall 2028`, `Spring 2029`, `Fall 2029`, `Spring 2030`.
- **Indexes:** `session_name` (**unique**), `order`.

---

### B. Application & File Tracking Collections

#### 10. `applications`
- **Fields:**
  - Identity: `_id`, `application_id` (`FTR-YYYY-XXXXX`, unique)
  - Sender: `sender_id`, `sender_name`, `sender_role`, `sender_email`, `sender_identifier`
  - Routing: `origin_department_id`, `origin_department_name`, `destination_department_id`, `destination_department_name`, `current_department_id`, `current_department_name`
  - Content: `subject`, `body`, `remarks`, `attachments` (array of `{filename, original_name, file_type, file_size, uploader_id, uploader_name, uploaded_at}`)
  - Status: `status` (`submitted` | `under_processing` | `pending_hod_approval` | `approved` | `returned` | `forwarded` | `closed`), `is_closed` (bool), `final_decision` (`approved` | `rejected` | None)
  - Assignment & Responsibility: `current_assigned_to_id`, `current_assigned_to_name`, `current_assigned_role`, `current_assigned_at`, `current_responsible_user_id`, `current_responsible_user_name`, `current_responsible_role`, `previous_responsible_user_id`, `previous_responsible_user_name`, `previous_responsible_role`, `assigned_by_id`, `assigned_by_name`, `assigned_by_role`, `assignment_date`, `assignment_remarks`
  - Decisions: `origin_hod_approval` (`{approved, approved_by_id, approved_by_name, decision, remarks, date}`), `destination_hod_approval`, `closed_at`, `closed_by_id`, `closed_by_name`, `rejection_reason`, `revision_instructions`
  - Reopen: `reopened_at`, `reopened_by_id`, `reopened_by_name`, `reopen_reason`
  - Timestamps: `created_at`, `updated_at`
- **Indexes:** `application_id` (**unique**), `sender_id`, `origin_department_id`, `destination_department_id`, `current_department_id`, `current_assigned_to_id`, `current_responsible_user_id`, `is_closed`, `status`, `created_at`.

#### 11. `application_history`
- **Fields:** `_id`, `application_id`, `action` (`submitted` | `assigned` | `reassigned` | `member_forwarded` | `processing_remarks_added` | `submitted_to_hod` | `hod_approved` | `closed_approved` | `closed_rejected` | `hod_returned` | `forwarded_to_department` | `completed` | `reopened`), `actor_id`, `actor_name`, `actor_role`, `department_id`, `department_name`, `remarks`, `metadata` (dict), `timestamp`.
- **Indexes:** `application_id`, `timestamp`.

#### 12. `application_comments`
- **Fields:** `_id`, `application_id`, `user_id`, `user_name`, `user_role`, `department_id`, `department_name`, `comment_text`, `visibility` (`public` | `internal` | `confidential`), `created_at`.
- **Indexes:** `application_id`, `department_id`, `visibility`, `created_at`.

---

### C. Official News, Official PDF Circulars & Personal Notifications

#### 13. `notifications` (Personal In-App Alerts)
- **Fields:** `_id`, `user_id`, `title`, `message`, `link`, `category` (`application` | `news`), `event_type`, `resource_type`, `resource_id`, `priority` (`Normal` | `Important` | `Urgent`), `is_read` (bool), `read_at` (datetime | None), `created_at`.
- **Indexes:** `user_id`, `is_read`, `category`, `created_at`, compound `(user_id ↑, is_read ↑)`, `(user_id ↑, created_at ↓)`, `(user_id ↑, is_read ↑, created_at ↓)`, `(user_id ↑, category ↑, created_at ↓)`.

#### 14. `news` (Official News & Announcements)
- **Fields:** `_id`, `news_id` (`NEWS-YYYY-XXXXX`, unique), `title`, `category` (11 categories), `summary`, `description` (sanitized HTML), `news_type` (`university` | `department`), `publisher_id`, `publisher_name`, `publisher_role`, `publisher_designation`, `department_id`, `department_name`, `target_scope` (`entire_university` | `selected_departments` | `own_department`), `target_department_ids` (array), `target_department_names` (array), `target_audiences` (array), `target_designations` (array), `featured_image` (upload meta | None), `attachments` (array of upload meta), `priority` (`Normal` | `Important` | `Urgent`), `is_pinned` (bool), `status` (`draft` | `pending_approval` | `changes_requested` | `published` | `rejected` | `archived`), `publish_date`, `expiry_date`, `approved_by_id`, `approved_by_name`, `approved_at`, `rejection_reason`, `revision_instructions`, `archived_at`, `archived_by_id`, `archived_by_name`, `created_at`, `updated_at`.
- **Indexes:** `news_id` (**unique**), `status`, `news_type`, `category`, `publisher_id`, `department_id`, `target_department_ids`, `target_audiences`, `publish_date`, `expiry_date`, `is_pinned`, compound `(status ↑, is_pinned ↓, publish_date ↓)`, `(status ↑, target_department_ids ↑, publish_date ↓)`.

#### 15. `news_history`
- **Fields:** `_id`, `news_id`, `action`, `actor_id`, `actor_name`, `actor_role`, `previous_status`, `new_status`, `remarks`, `metadata`, `timestamp`.
- **Indexes:** `news_id`, compound `(news_id ↑, timestamp ↑)`, `timestamp`.

#### 16. `official_notifications` (Formal PDF Circulars)
- **Fields:** `_id`, `notification_id` (`NOT-YYYY-XXXXX`, unique), `subject`, `pdf_file` (`{filename, original_name, file_type, file_size, uploader_id, uploader_name, uploaded_at}`), `uploaded_by_id`, `uploaded_by_name`, `publisher_role`, `department_id` (ObjectId | None), `department_name`, `scope` (`university` | `selected_departments` | `department`), `target_department_ids` (array), `target_department_names` (array), `upload_date`, `publish_date`, `updated_at`, `status` (`published` | `archived`).
- **Indexes:** `notification_id` (**unique**), `status`, `scope`, `department_id`, `target_department_ids`, `uploaded_by_id`, `upload_date`, compound `(status ↑, scope ↑, upload_date ↓)`, `(status ↑, target_department_ids ↑, upload_date ↓)`.

---

### D. Security, Audit & Sequence Counters

#### 17. `user_sessions`
- **Fields:** `_id`, `user_id`, `session_token` (unique URL-safe 32-byte token), `is_active` (bool), `created_at`, `last_activity_at`, `expires_at`, `ip_address`, `user_agent`, `revoked_at`, `revoked_reason`.
- **Indexes:** `session_token` (**unique**), `user_id`, compound `(user_id ↑, is_active ↑)`, `expires_at`.

#### 18. `login_attempts`
- **Fields:** `_id`, `identifier` (lowercase max 120 chars), `ip_address`, `success` (bool, stores failures), `attempted_at`.
- **Indexes:** compound `(identifier ↑, attempted_at ↓)`, `(ip_address ↑, attempted_at ↓)`.

#### 19. `audit_logs`
- **Fields:** `_id`, `user_id`, `user_name`, `system_role`, `department_id`, `department_name`, `action`, `resource_type`, `resource_id`, `previous_state`, `new_state`, `remarks`, `ip_address`, `user_agent`, `timestamp`.
- **Indexes:** `timestamp`, `user_id`, `action`, `resource_type`, compound `(resource_type ↑, resource_id ↑, timestamp ↓)`, `(action ↑, timestamp ↓)`.

#### Counter Collection: `counters`
*(Note: created dynamically via `find_one_and_update(..., upsert=True)` — total collections including `counters` is **20** if counting dynamically generated ones!)*
- **Documents:**
  - `{_id: "application_id_YYYY", seq: <int>}` → generates `FTR-YYYY-XXXXX`
  - `{_id: "news_id_YYYY", seq: <int>}` → generates `NEWS-YYYY-XXXXX`
  - `{_id: "official_notif_id_YYYY", seq: <int>}` → generates `NOT-YYYY-XXXXX`

*(Note: Total schema collections = **19** indexed collections + **`counters`** = **20** MongoDB collections in active use.)*
