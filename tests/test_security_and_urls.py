"""
Automated Security, URL Encryption, Template & GridFS Fallback Verification Suite.
Runs completely isolated using mocks / in-memory stubs — NEVER modifies the live MongoDB database.

Run with:
    python -m unittest tests/test_security_and_urls.py -v
"""

import io
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# Prevent import-time live MongoDB connection during isolated tests
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-for-automated-verification-1234567890")
os.environ.setdefault("FLASK_DEBUG", "False")

from werkzeug.datastructures import FileStorage
from flask_login import login_user
from flask import url_for

with patch("database.check_mongo_connection", return_value=(False, "test-mode")):
    import app as app_module
    from auth import User
    from services.url_crypto import (
        encrypt_url_id, decrypt_url_id,
        encrypt_path_token, decrypt_path_token,
    )
    from services.security_utils import (
        sanitize_html,
        is_safe_redirect_url,
        safe_redirect_target,
        escape_regex,
        validate_magic_bytes,
    )
    from services.file_storage import save_uploaded_file, serve_uploaded_file
    from database import mask_mongo_uri


def _make_user(uid="507f1f77bcf86cd799439011", role="super_admin", dept_id=None):
    return User({
        "_id": uid,
        "username": f"test_{role}",
        "email": f"{role}@test.local",
        "full_name": f"Test {role.title()}",
        "role": role,
        "department_id": dept_id,
        "is_active": True,
        "must_change_password": False,
    })


class TestURLCrypto(unittest.TestCase):
    def setUp(self):
        self.flask_app = app_module.app
        self.flask_app.config["TESTING"] = True

    def test_round_trip_and_non_determinism(self):
        with self.flask_app.app_context():
            t1 = encrypt_url_id("NOT-2026-00001", purpose="off_notif", user_id="u1")
            t2 = encrypt_url_id("NOT-2026-00001", purpose="off_notif", user_id="u1")
            self.assertNotEqual(t1, t2)  # random nonce per token
            self.assertNotIn("NOT-2026", t1)
            self.assertEqual(decrypt_url_id(t1, purpose="off_notif", user_id="u1"), "NOT-2026-00001")
            self.assertEqual(decrypt_url_id(t2, purpose="off_notif", user_id="u1"), "NOT-2026-00001")

    def test_tamper_wrong_purpose_wrong_user_and_raw_id_rejected(self):
        with self.flask_app.app_context():
            tok = encrypt_url_id("FTR-2026-00042", purpose="app", user_id="userA")
            # Tamper last char
            flipped = tok[:-1] + ("A" if tok[-1] != "A" else "B")
            self.assertIsNone(decrypt_url_id(flipped, purpose="app", user_id="userA"))
            # Wrong purpose replay
            self.assertIsNone(decrypt_url_id(tok, purpose="news", user_id="userA"))
            # Cross-user replay
            self.assertIsNone(decrypt_url_id(tok, purpose="app", user_id="userB"))
            # Raw plain IDs rejected
            self.assertIsNone(decrypt_url_id("FTR-2026-00042", purpose="app", user_id="userA"))
            self.assertIsNone(decrypt_url_id("NOT-2026-00001", purpose="off_notif", user_id="userA"))
            self.assertIsNone(decrypt_url_id("507f1f77bcf86cd799439011", purpose="user", user_id="userA"))

    def test_url_for_emits_encrypted_urls_and_blocks_plain_ids(self):
        client = self.flask_app.test_client()
        sa = _make_user(role="super_admin")
        with self.flask_app.test_request_context():
            login_user(sa)
            app_url = url_for("applications.view", app_id="FTR-2026-00001")
            on_url = url_for("official_notifications.view", notification_id="NOT-2026-00001")
            news_url = url_for("news.view", news_id="NEWS-2026-00001")
            dept_url = url_for("super_admin.view_department", dept_id="507f1f77bcf86cd799439099")
            self.assertNotIn("FTR-2026-00001", app_url)
            self.assertNotIn("NOT-2026-00001", on_url)
            self.assertNotIn("NEWS-2026-00001", news_url)
            self.assertNotIn("507f1f77bcf86cd799439099", dept_url)

        # Plain ID URLs must return 404 (not route or reveal existence)
        for plain in [
            "/official-notifications/view/NOT-2026-00001",
            "/applications/view/FTR-2026-00001",
            "/news/view/NEWS-2026-00001",
            "/super-admin/departments/view/507f1f77bcf86cd799439099",
        ]:
            resp = client.get(plain)
            self.assertEqual(resp.status_code, 404, f"Plain URL should 404: {plain}")

        # Plain ID URLs must return 404 (not route or reveal existence)
        for plain in [
            "/official-notifications/view/NOT-2026-00001",
            "/applications/view/FTR-2026-00001",
            "/news/view/NEWS-2026-00001",
            "/super-admin/departments/view/507f1f77bcf86cd799439099",
        ]:
            resp = client.get(plain)
            self.assertEqual(resp.status_code, 404, f"Plain URL should 404: {plain}")

    def test_full_path_encrypted_gateway_round_trip_and_isolation(self):
        sa1 = _make_user(uid="507f1f77bcf86cd799439011", role="super_admin")
        sa2 = _make_user(uid="507f1f77bcf86cd799439022", role="super_admin")

        # Authenticated url_for() wraps static routes like /super-admin/dashboard behind /p/<token>
        with self.flask_app.test_request_context():
            login_user(sa1)
            dash_url = url_for("super_admin.dashboard")
            self.assertTrue(dash_url.startswith("/p/"), f"Expected /p/<token>, got {dash_url}")
            self.assertNotIn("super-admin", dash_url)
            self.assertNotIn("dashboard", dash_url)

            # Query params are encrypted inside the token
            members_url = url_for("department_admin.members", category="Student", page=2)
            self.assertTrue(members_url.startswith("/p/"))
            self.assertNotIn("Student", members_url)
            self.assertNotIn("members", members_url)

            tok = members_url.split("/p/", 1)[1]
            path, qs = decrypt_path_token(tok, user_id=sa1.id)
            self.assertEqual(path, "/department-admin/members")
            self.assertIn("category=Student", qs)
            self.assertIn("page=2", qs)

            # Public routes & static & API remain unencrypted
            self.assertEqual(url_for("auth.login"), "/login")
            self.assertTrue(url_for("static", filename="css/style.css").startswith("/static/"))
            self.assertEqual(url_for("applications.api_notifications"), "/applications/api/notifications")

            # Cross-user & tampered tokens fail decryption
            self.assertEqual(decrypt_path_token(tok, user_id=sa2.id), (None, None))
            tampered = tok[:-1] + ("A" if tok[-1] != "A" else "B")
            self.assertEqual(decrypt_path_token(tampered, user_id=sa1.id), (None, None))

        # Test real HTTP dispatch through /p/<token> with mocked session/user
        da = _make_user(uid="507f1f77bcf86cd799439033", role="department_admin", dept_id="507f1f77bcf86cd799439099")
        fake_dept = {"_id": "507f1f77bcf86cd799439099", "name": "IT", "code": "IT", "is_active": True}
        client = self.flask_app.test_client()
        orig_callback = app_module.login_manager._user_callback
        app_module.login_manager._user_callback = lambda uid: sa1 if uid == sa1.id else (da if uid == da.id else None)
        try:
            with patch("app.validate_active_session", return_value=(True, None, 1800)), \
                 patch.object(User, "get_department", return_value=fake_dept), \
                 patch("services.official_notification_service.can_user_create_official_notification", return_value=(False, "")), \
                 patch("routes.department_admin.get_department_context", return_value=fake_dept), \
                 patch("routes.department_admin.get_db") as mock_db, \
                 patch("routes.department_admin.get_academic_sessions", return_value=["Fall 2026"]):
                mock_db.return_value.users.find.return_value = []
                mock_db.return_value.students.find.return_value = []
                mock_db.return_value.students.distinct.return_value = []
                mock_db.return_value.faculty.find.return_value = []
                mock_db.return_value.staff.find.return_value = []
                with client.session_transaction() as sess:
                    sess["_user_id"] = sa1.id
                    sess["session_token"] = "valid-test-token"

                # Direct GET to plain path redirects to /p/<encrypted_token>
                r_plain = client.get("/department-admin/members?category=Student")
                self.assertEqual(r_plain.status_code, 302)
                loc = r_plain.headers.get("Location", "")
                self.assertTrue(loc.startswith("/p/"), f"Expected redirect to /p/<token>, got {loc}")
                self.assertNotIn("department-admin", loc)

                # Super Admin blocked by RBAC decorator on /p/<token> -> 403 proves RBAC still enforced!
                r_enc_sa = client.get(loc)
                self.assertEqual(r_enc_sa.status_code, 403)

                # Tampered /p/<token> returns 404
                r_bad = client.get("/p/" + "A" * 48)
                self.assertEqual(r_bad.status_code, 404)

                # Switch to Dept Admin -> renders 200 OK with encrypted sidebar links & active state!
                with client.session_transaction() as sess:
                    sess["_user_id"] = da.id
                    sess["session_token"] = "valid-test-token"
                r_da_plain = client.get("/department-admin/members?category=Student")
                self.assertEqual(r_da_plain.status_code, 302)
                da_loc = r_da_plain.headers.get("Location", "")
                self.assertTrue(da_loc.startswith("/p/"))
                # sa1's token MUST fail for da (cross-user replay protection!)
                self.assertEqual(client.get(loc).status_code, 404)
                r_da_ok = client.get(da_loc)
                self.assertEqual(r_da_ok.status_code, 200)
                body = r_da_ok.get_data(as_text=True)
                self.assertNotIn('href="/department-admin/dashboard"', body)
                self.assertIn('href="/p/', body)
        finally:
            app_module.login_manager._user_callback = orig_callback

    def test_cross_user_token_rejected_at_router(self):
        sa1 = _make_user(uid="507f1f77bcf86cd799439011", role="super_admin")
        sa2 = _make_user(uid="507f1f77bcf86cd799439022", role="super_admin")
        with self.flask_app.test_request_context():
            tok_for_sa1 = encrypt_url_id("NOT-2026-00001", purpose="off_notif", user_id=sa1.id)
        with self.flask_app.test_request_context(f"/official-notifications/view/{tok_for_sa1}"):
            login_user(sa2)
            adapter = self.flask_app.url_map.bind("127.0.0.1")
            from werkzeug.exceptions import NotFound
            with self.assertRaises(NotFound):
                adapter.match(f"/official-notifications/view/{tok_for_sa1}")


class TestSecurityProtections(unittest.TestCase):
    def setUp(self):
        self.flask_app = app_module.app
        self.flask_app.config["TESTING"] = True

    def test_security_headers_and_static_upload_block(self):
        client = self.flask_app.test_client()
        with patch("routes.auth_routes.is_initial_setup_allowed", return_value=False):
            resp = client.get("/login")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(resp.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        self.assertEqual(resp.headers.get("Cross-Origin-Opener-Policy"), "same-origin")
        self.assertIn("Content-Security-Policy", resp.headers)
        self.assertIn("frame-ancestors 'self'", resp.headers["Content-Security-Policy"])
        self.assertIn("no-store", resp.headers.get("Cache-Control", ""))

        # Direct access to uploaded files under /static/uploads/ must be blocked
        r_upload = client.get("/static/uploads/official_notifications/secret.pdf")
        self.assertEqual(r_upload.status_code, 403)

    def test_open_redirect_and_phishing_guards(self):
        bad_urls = [
            "https://evil.com/phish",
            "http://evil.com",
            "//evil.com/login",
            "/\\evil.com",
            "javascript:alert(1)",
            "/dashboard\r\nSet-Cookie: evil=1",
            "",
            None,
        ]
        for bad in bad_urls:
            self.assertFalse(is_safe_redirect_url(bad), f"Should reject: {bad!r}")
            self.assertEqual(safe_redirect_target(bad, "/safe"), "/safe")
        self.assertTrue(is_safe_redirect_url("/super-admin/dashboard"))
        self.assertTrue(is_safe_redirect_url("http://localhost/foo", "http://localhost/bar"))
        self.assertFalse(is_safe_redirect_url("http://evil.com/foo", "http://localhost/bar"))

    def test_xss_html_sanitization(self):
        dirty = (
            '<p onclick="alert(1)">Hello</p>'
            '<script>alert("xss")</script>'
            '<iframe src="https://evil.com"></iframe>'
            '<svg onload="alert(1)"></svg>'
            '<a href="java\tscript:alert(1)">bad</a>'
            '<a href="//phishing.example/login">proto-rel</a>'
            '<a href="https://qau.edu.pk">good</a>'
            '<img src=x onerror=alert(1)>'
        )
        clean = sanitize_html(dirty)
        self.assertNotIn("<script", clean.lower())
        self.assertNotIn("<iframe", clean.lower())
        self.assertNotIn("<svg", clean.lower())
        self.assertNotIn("onclick", clean.lower())
        self.assertNotIn("onerror", clean.lower())
        self.assertNotIn("javascript:", clean.lower())
        self.assertNotIn("//phishing.example", clean.lower())
        self.assertIn('rel="noopener noreferrer"', clean)
        self.assertIn("https://qau.edu.pk", clean)

    def test_nosql_regex_escaping(self):
        payload = '{"$ne": null} (a+)+ $where.*'
        esc = escape_regex(payload)
        self.assertIn(r"\$ne", esc)
        self.assertIn(r"\.\*", esc)
        self.assertIn(r"\(", esc)

    def test_magic_bytes_validation(self):
        self.assertTrue(validate_magic_bytes(b"%PDF-1.7\n...", "pdf"))
        self.assertFalse(validate_magic_bytes(b"MZ\x90\x00exe-disguised-as-pdf", "pdf"))
        self.assertTrue(validate_magic_bytes(b"\x89PNG\r\n\x1a\n\x00", "png"))
        self.assertFalse(validate_magic_bytes(b"<script>alert(1)</script>", "png"))
        self.assertFalse(validate_magic_bytes(b"\x00\x01binary", "txt"))

    def test_gridfs_fallback_on_readonly_fs(self):
        pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF"
        fs_obj = FileStorage(stream=io.BytesIO(pdf_bytes), filename="test_circular.pdf")
        fake_gridfs = MagicMock()
        fake_gridfs.put.return_value = "507f1f77bcf86cd799439088"
        fake_out = MagicMock()
        fake_out.read.return_value = pdf_bytes
        fake_gridfs.exists.return_value = True
        fake_gridfs.get.return_value = fake_out

        with patch("services.file_storage.os.makedirs", side_effect=OSError(30, "Read-only file system")), \
             patch("services.file_storage.get_db", return_value=MagicMock()), \
             patch("services.file_storage.gridfs.GridFS", return_value=fake_gridfs):
            ok, meta, err = save_uploaded_file(
                fs_obj, "/var/task/static/uploads/official_notifications",
                {"pdf"}, 10 * 1024 * 1024, "u1", "Admin", category="official_notification"
            )
            self.assertTrue(ok, err)
            self.assertEqual(meta["storage"], "gridfs")
            self.assertEqual(meta["gridfs_id"], "507f1f77bcf86cd799439088")

            with self.flask_app.app_context():
                resp = serve_uploaded_file(meta, "/var/task/static/uploads/official_notifications", as_attachment=False, mimetype="application/pdf")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.get_data(), pdf_bytes)
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")

    def test_mongo_uri_masking(self):
        raw = "mongodb+srv://admin:SuperSecret@cluster0.example.mongodb.net/db"
        masked = mask_mongo_uri(raw)
        self.assertNotIn("SuperSecret", masked)
        self.assertNotIn("admin", masked)
        self.assertIn("***:***@cluster0.example.mongodb.net", masked)

    def test_members_template_escapes_extra_info_xss(self):
        sa = _make_user(role="department_admin", dept_id="507f1f77bcf86cd799439099")
        with self.flask_app.test_request_context(), \
             patch("services.official_notification_service.can_user_create_official_notification", return_value=(False, "")):
            login_user(sa)
            from flask import render_template
            html = render_template("department_admin/members.html",
                department={"name": "IT", "code": "IT"},
                members=[{
                    "_id": "507f1f77bcf86cd799439055",
                    "full_name": "Test User",
                    "username": "testuser",
                    "email": "test@qau.edu.pk",
                    "phone": "+923001234567",
                    "member_category": "Academic Staff",
                    "designation": "Lecturer",
                    "role": "faculty",
                    "is_active": True,
                    "identifier_code": "IT-01",
                    "extra_info": "<img src=x onerror=alert(1)>",
                }],
                pagination=None,
                search="",
                category_filter="",
                status_filter="",
                batch_filter="",
                sort_by="code_asc",
                batches=[],
                categories=["Academic Staff", "Administrative Staff", "Student"],
            )
            self.assertNotIn("<img src=x onerror=alert(1)>", html)
            self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)

    def test_all_jinja_templates_compile(self):
        tmpl_dir = os.path.join(ROOT_DIR, "templates")
        count = 0
        for root, _, files in os.walk(tmpl_dir):
            for fname in files:
                if fname.endswith(".html"):
                    rel = os.path.relpath(os.path.join(root, fname), tmpl_dir).replace("\\", "/")
                    self.flask_app.jinja_env.get_template(rel)
                    count += 1
        self.assertGreaterEqual(count, 61)


if __name__ == "__main__":
    unittest.main()
