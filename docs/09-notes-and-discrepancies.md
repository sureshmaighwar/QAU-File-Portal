# 09 — Codebase Notes, Legacy Artifacts & Discrepancies

Honest technical notes discovered while auditing the source code so developers and maintainers don't get tripped up.

---

## 1. Documentation / Script Discrepancies

| Item | What Root `README.md` Says | Actual Repository State |
| :--- | :--- | :--- |
| `seed_database.py` | Listed under Optional Demo Seed Scripts | **Not present** in repository |
| `seed_news_demo.py` | Listed under Optional Demo Seed Scripts | **Not present** in repository |
| `seed_official_notifications_demo.py` | Listed under Optional Demo Seed Scripts | **Not present** in repository |
| `run_tests.py` | Listed under Automated Test Suite | **Not present** in repository |
| `enforce_demo_seed_safeguard()` | Used by demo seeders | Still present in `database.py` (lines 282–308), currently unused by any file in the repo |

---

## 2. Upload Directory Configuration Mismatch

- `config.py` defines `Config.UPLOAD_FOLDER = <root>/uploads` (and an empty `uploads/.gitkeep` folder exists).
- However, all three uploading blueprints (`routes/application_routes.py`, `routes/news_routes.py`, `routes/official_notification_routes.py`) actually check `current_app.config.get("UPLOAD_BASE_DIR")` and fall back to **`<root>/static/uploads/{applications,news,official_notifications}`**.
- Result: Active uploads are stored inside `static/uploads/` (not `uploads/`). Note that Flask also serves files under `/static/*`, though uploaded filenames use random 12-char UUID prefixes and downloads go through authorized routes; for maximum isolation in production, configure a reverse proxy rule or set `UPLOAD_BASE_DIR` outside `static/`.

---

## 3. Unreferenced Legacy Templates (4 Files)

The following templates exist inside `templates/department_admin/` but are **not rendered by any active route** (because member management was unified into `members.html` and `member_form.html`):
- `templates/department_admin/faculty.html`
- `templates/department_admin/faculty_form.html`
- `templates/department_admin/students.html`
- `templates/department_admin/student_form.html`

Routes `/department-admin/faculty`, `/department-admin/students`, and `/department-admin/students/add` redirect to `/department-admin/members` and `/department-admin/members/add`.

---

## 4. Legacy / Minor Code Observations

1. **Legacy service helpers in `services/application_service.py`:** `forward_application()` and `complete_application()` remain in `application_service.py`, though active routes enforce HOD-only cross-department forwarding (`hod_forward_to_next_department`) and automatic closure upon HOD decision (`hod_decision`).
2. **Legacy comment wording in `services/designation_service.py` & `routes/department_admin.py`:** A few docstrings still mention "4 categories" (from when Technical & Office Staff were separate), while the actual enforced list `MEMBER_CATEGORIES` has **3** categories: `Academic Staff`, `Administrative Staff`, `Student`.
3. **Ephemeral `SECRET_KEY` fallback (`config.py`):** If `.env` leaves `SECRET_KEY` unset or as `"replace_with_a_secure_random_secret"`, `config.py` generates a random secret per process even when `FLASK_DEBUG=False`. Always set a real static `SECRET_KEY` in `.env` so sessions and CSRF tokens survive restarts.
4. **Module-level `app = create_app()` (`app.py`):** Importing `app` immediately initializes Flask, runs `check_mongo_connection()`, and attempts `init_db_indexes()`. That is convenient for WSGI servers (`gunicorn app:app` / `waitress-serve app:app`), though tests importing `app` should set `DATABASE_NAME` first before importing.
5. **Template UI text:** `templates/super_admin/hods.html` title block reads `Department Admins (HODs)` (legacy label), while sidebar/route terminology uses **Heads of Department (HODs)** and treats **Department Admin** as a separate role appointed by the HOD.
6. **External CDN dependency:** `templates/base.html` loads Bootstrap `5.3.3` CSS/JS and Bootstrap Icons `1.11.3` from `cdn.jsdelivr.net`. Air-gapped campus networks would need local vendored copies in `static/`.
7. **Legacy `validate_semester()` (`services/validation.py`):** Retained for backwards compatibility during CSV imports when an integer `1–12` is uploaded instead of `Season YYYY`.
8. **MongoDB `$regex` inside `add_academic_session` / `add_custom_designation` / `validate_designation`:** Unlike search queries (which use `escape_regex()`), these exact-match admin lookups interpolate `cleaned_name` directly into `f"^{cleaned}$"` — generally safe for short validated names, though `re.escape()` would make them strictly consistent with `security_utils.py`.
9. **Backup vs. Uploaded Files:** `services/backup_service.py` backs up MongoDB JSON collections into `backups/`, **not** binary files under `static/uploads/`. Remember to back up both together.
