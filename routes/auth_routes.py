from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort
from flask_login import login_user, logout_user, login_required, current_user
from config import Config
from database import get_db, to_object_id
from auth import User, verify_password, hash_password
from services.validation import validate_password
from services.security_utils import is_safe_redirect_url
from services.account_service import utc_now
from services.session_service import (
    create_user_session, invalidate_current_session,
    revoke_user_sessions, validate_active_session
)
from services.audit_service import (
    log_audit_event, check_login_rate_limit, record_login_attempt
)
from create_super_admin import is_initial_setup_allowed, register_first_super_admin

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/setup", methods=["GET", "POST"])
def initial_setup():
    """
    First-time Super Admin creation page.
    Automatically locks and returns 403 once any user/Super Admin exists in MongoDB.
    """
    if current_user.is_authenticated:
        return redirect_to_role_dashboard(current_user.role)

    db = get_db()
    if not is_initial_setup_allowed(db):
        log_audit_event(
            action="blocked_initial_setup_attempt",
            resource_type="auth",
            resource_id="setup",
            new_state="blocked",
            remarks="Blocked attempt to access initial Super Admin setup after system initialization."
        )
        abort(403, description="Initial setup is automatically disabled because a Super Admin account already exists.")

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        ok, user_doc, msg = register_first_super_admin(
            full_name=full_name,
            email=email,
            password=password,
            confirm_password=confirm_password
        )
        if not ok:
            flash(msg, "danger")
            return render_template(
                "setup_super_admin.html",
                full_name=full_name,
                email=email
            )

        flash(
            f"First Super Admin account created successfully! Please sign in using '{user_doc['email']}' (username: @{user_doc['username']}).",
            "success"
        )
        return redirect(url_for("auth.login"))

    return render_template("setup_super_admin.html", full_name="", email="")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Universal login endpoint for Super Admin, HOD, Dept Admin, Faculty, Staff, and Students."""
    if current_user.is_authenticated:
        return redirect_to_role_dashboard(current_user.role)

    needs_setup = is_initial_setup_allowed()
        
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip().lower()
        password = request.form.get("password", "")
        
        if not identifier or not password:
            flash("Please enter your username/email and password.", "warning")
            return render_template("login.html", identifier=identifier)

        # Rate-limit check to prevent credential stuffing / brute force
        allowed, wait_sec = check_login_rate_limit(
            identifier,
            max_attempts=Config.LOGIN_RATE_LIMIT_MAX,
            window_seconds=Config.LOGIN_RATE_LIMIT_WINDOW_SECONDS
        )
        if not allowed:
            log_audit_event(
                action="login_rate_limited",
                resource_type="auth",
                resource_id=identifier,
                remarks=f"Blocked login due to excessive failed attempts (retry in {wait_sec}s)."
            )
            flash(f"Too many failed login attempts. Please wait {max(1, wait_sec // 60)} minute(s) before trying again.", "danger")
            return render_template("login.html", identifier=identifier), 429
            
        db = get_db()
        # Search by username or email (case-insensitive)
        user_doc = db.users.find_one({
            "$or": [
                {"username": identifier},
                {"email": identifier}
            ]
        })
        
        # Uniform failure message prevents username/email enumeration
        if not user_doc or not verify_password(user_doc.get("password_hash"), password):
            record_login_attempt(identifier, success=False)
            log_audit_event(
                action="login_failed",
                resource_type="auth",
                resource_id=identifier,
                remarks="Invalid username/email or password."
            )
            flash("Invalid credentials. Please check your username/email and password.", "danger")
            return render_template("login.html", identifier=identifier)
            
        # Verify account active status
        if not user_doc.get("is_active", True):
            log_audit_event(
                action="login_blocked_inactive",
                resource_type="auth",
                resource_id=identifier,
                user=user_doc,
                remarks="Deactivated account attempted login."
            )
            flash("This account is currently deactivated. Please contact your administrator.", "danger")
            return render_template("login.html", identifier=identifier)
            
        # Verify department active status (for non-Super Admin roles)
        if user_doc.get("role") != "super_admin":
            dept_id = user_doc.get("department_id")
            if not dept_id:
                flash("No department is assigned to your account. Please contact the administrator.", "danger")
                return render_template("login.html", identifier=identifier)
            dept = db.departments.find_one({"_id": to_object_id(dept_id)})
            if not dept or not dept.get("is_active", True):
                dept_name = dept.get("name") if dept else "Your department"
                flash(f"{dept_name} is currently inactive. System access has been suspended. Please contact the administrator.", "danger")
                return render_template("login.html", identifier=identifier)

        # Successful login -> Regenerate session to prevent fixation, issue server-side token
        record_login_attempt(identifier, success=True)
        user = User(user_doc)
        create_user_session(user.id)
        login_user(user)
        log_audit_event(
            action="login",
            resource_type="auth",
            resource_id=str(user.id),
            user=user,
            remarks=f"Successful login by @{user.username} ({user.role})."
        )
        flash(f"Welcome back, {user.full_name}!", "success")
        
        # Check if password change is required (first login on temporary password)
        if user.must_change_password:
            flash("You are using a temporary password. Please set a new password to secure your account.", "warning")
            return redirect(url_for("auth.change_password"))
            
        # Redirect to intended relative URL or role dashboard (open-redirect safe)
        next_page = request.args.get("next", "")
        if is_safe_redirect_url(next_page):
            return redirect(next_page.strip())
            
        return redirect_to_role_dashboard(user.role)
        
    return render_template("login.html", needs_initial_setup=needs_setup)

@auth_bp.route("/logout")
@login_required
def logout():
    """Logs out the current user, invalidates server-side session, and clears session state."""
    user_snap = current_user
    log_audit_event(
        action="logout",
        resource_type="auth",
        resource_id=str(user_snap.id),
        user=user_snap,
        remarks=f"User @{user_snap.username} logged out."
    )
    invalidate_current_session("logout")
    logout_user()
    flash("You have been logged out successfully.", "info")
    return redirect(url_for("auth.login"))

@auth_bp.route("/api/session/keepalive", methods=["POST"])
@login_required
def session_keepalive():
    """Extends an active authenticated user session and returns remaining seconds."""
    ok, reason, remaining = validate_active_session(current_user)
    if not ok:
        return jsonify({"ok": False, "error": reason, "login_required": True}), 401
    return jsonify({"ok": True, "remaining_seconds": remaining})

@auth_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    """Allows authenticated users to change their own password."""
    if request.method == "POST":
        current_pwd = request.form.get("current_password", "")
        new_pwd = request.form.get("new_password", "")
        confirm_pwd = request.form.get("confirm_password", "")
        
        db = get_db()
        user_doc = db.users.find_one({"_id": to_object_id(current_user.id)})
        if not user_doc:
            flash("User record could not be found.", "danger")
            return redirect(url_for("auth.logout"))
            
        if not verify_password(user_doc.get("password_hash"), current_pwd):
            flash("Current password is incorrect.", "danger")
            return render_template("change_password.html")
            
        valid_pwd, pwd_err = validate_password(new_pwd, confirm_pwd)
        if not valid_pwd:
            flash(pwd_err, "danger")
            return render_template("change_password.html")
            
        if current_pwd == new_pwd:
            flash("New password cannot be the same as your current password.", "warning")
            return render_template("change_password.html")
            
        now = utc_now()
        db.users.update_one(
            {"_id": to_object_id(current_user.id)},
            {"$set": {
                "password_hash": hash_password(new_pwd),
                "must_change_password": False,
                "updated_at": now
            }}
        )
        # Revoke any other concurrent sessions after password change
        revoke_user_sessions(current_user.id, exclude_token=session.get("session_token"), reason="password_changed")
        log_audit_event(
            action="password_changed",
            resource_type="user",
            resource_id=str(current_user.id),
            user=current_user,
            remarks="User changed their password."
        )
        
        flash("Your password has been changed successfully!", "success")
        return redirect_to_role_dashboard(current_user.role)
        
    return render_template("change_password.html")

@auth_bp.route("/access-denied")
def access_denied():
    """Renders the access denied template."""
    return render_template("access_denied.html"), 403

def redirect_to_role_dashboard(role):
    """Utility to route users to their role-specific dashboard."""
    if role == "super_admin":
        return redirect(url_for("super_admin.dashboard"))
    elif role == "hod":
        return redirect(url_for("hod.dashboard"))
    elif role == "department_admin":
        return redirect(url_for("department_admin.dashboard"))
    elif role == "faculty":
        return redirect(url_for("faculty.dashboard"))
    elif role == "staff":
        return redirect(url_for("staff.dashboard"))
    elif role == "student":
        return redirect(url_for("student.dashboard"))
    return redirect(url_for("auth.login"))

