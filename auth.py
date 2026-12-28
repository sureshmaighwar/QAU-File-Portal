from functools import wraps
from flask import flash, redirect, url_for, request, render_template
from flask_login import LoginManager, UserMixin, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from bson.objectid import ObjectId
from database import get_db, to_object_id

login_manager = LoginManager()

class User(UserMixin):
    """
    User class representing authenticated users in the session.
    Encapsulates MongoDB user document data.
    """
    def __init__(self, user_doc):
        self._doc = user_doc
        self.id = str(user_doc.get("_id"))
        self.username = user_doc.get("username", "")
        self.email = user_doc.get("email", "")
        self.full_name = user_doc.get("full_name", "")
        self.phone = user_doc.get("phone", "")
        self.role = user_doc.get("role", "")
        self.member_category = user_doc.get("member_category", "")
        self.designation = user_doc.get("designation", "")
        self.department_id = user_doc.get("department_id")
        self.linked_record_id = user_doc.get("linked_record_id")
        self.active_status = bool(user_doc.get("is_active", True))
        self.must_change_password = bool(user_doc.get("must_change_password", False))

    @property
    def is_active(self):
        """Overrides Flask-Login is_active to check account status."""
        return self.active_status

    def is_super_admin(self):
        return self.role == "super_admin"

    def is_hod(self):
        return self.role == "hod"

    def is_department_admin(self):
        return self.role == "department_admin"

    def is_faculty(self):
        return self.role == "faculty"

    def is_staff(self):
        return self.role == "staff"

    def is_student(self):
        return self.role == "student"

    def get_department(self):
        """Fetches the associated department document if one exists."""
        if not self.department_id:
            return None
        db = get_db()
        return db.departments.find_one({"_id": to_object_id(self.department_id)})

    def get_faculty_record(self):
        """Fetches the faculty document linked to this user (for both HOD and Faculty)."""
        db = get_db()
        uid = to_object_id(self.id)
        if self.linked_record_id:
            fac = db.faculty.find_one({"_id": to_object_id(self.linked_record_id)})
            if fac:
                return fac
        return db.faculty.find_one({"user_id": uid})

    def get_staff_record(self):
        """Fetches the staff document linked to this user (for Technical and Office Staff)."""
        db = get_db()
        uid = to_object_id(self.id)
        if self.linked_record_id:
            stf = db.staff.find_one({"_id": to_object_id(self.linked_record_id)})
            if stf:
                return stf
        return db.staff.find_one({"user_id": uid})

    def get_student_record(self):
        """Fetches the student document linked to this user."""
        db = get_db()
        uid = to_object_id(self.id)
        if self.linked_record_id:
            stu = db.students.find_one({"_id": to_object_id(self.linked_record_id)})
            if stu:
                return stu
        return db.students.find_one({"user_id": uid})

@login_manager.user_loader
def load_user(user_id):
    """Loads a user from the MongoDB users collection given their user_id string."""
    oid = to_object_id(user_id)
    if not oid:
        return None
    db = get_db()
    user_doc = db.users.find_one({"_id": oid})
    if user_doc:
        return User(user_doc)
    return None

def role_required(*roles):
    """
    Decorator to restrict access to users having one of the specified roles.
    Enforces:
    - User account active status check
    - Department active status check (except for Super Admin)
    - Forced temporary password change redirection
    - Role privilege verification
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                flash("Please log in to access this page.", "warning")
                return redirect(url_for("auth.login", next=request.url))
            
            if not current_user.is_active:
                flash("Your account has been deactivated. Please contact the administrator.", "danger")
                return redirect(url_for("auth.logout"))

            # Department active check for non-Super Admin users
            if current_user.role != "super_admin":
                dept = current_user.get_department()
                if not dept or not dept.get("is_active", True):
                    flash("Your department is currently inactive. System access has been suspended. Please contact the administrator.", "danger")
                    return redirect(url_for("auth.logout"))

            # Force temporary password change before allowing normal access
            if current_user.must_change_password:
                if request.endpoint not in ["auth.change_password", "auth.logout"]:
                    flash("You must change your temporary password before accessing the system.", "warning")
                    return redirect(url_for("auth.change_password"))
            
            # Note: HOD is also a faculty member and can access faculty endpoints if 'faculty' in roles
            user_roles = [current_user.role]
            if current_user.role == "hod":
                user_roles.append("faculty")

            if not any(r in roles for r in user_roles):
                return render_template("access_denied.html", 
                                       required_roles=roles, 
                                       user_role=current_user.role), 403
            
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def super_admin_required(f):
    """Decorator requiring super_admin role."""
    return role_required("super_admin")(f)

def hod_required(f):
    """Decorator requiring hod role."""
    return role_required("hod")(f)

def department_admin_required(f):
    """Decorator requiring department_admin role."""
    return role_required("department_admin")(f)

def department_admin_or_hod_required(f):
    """Decorator requiring department_admin or hod role."""
    return role_required("department_admin", "hod")(f)

def faculty_required(f):
    """Decorator requiring faculty role (or HOD who is also faculty)."""
    return role_required("faculty")(f)

def staff_required(f):
    """Decorator requiring staff role (Technical or Office Staff)."""
    return role_required("staff")(f)

def student_required(f):
    """Decorator requiring student role."""
    return role_required("student")(f)

def hash_password(password):
    """Generates a secure Werkzeug scrypt/pbkdf2 password hash."""
    return generate_password_hash(password, method="scrypt")

def verify_password(hash_val, password):
    """Verifies a plain text password against a stored hash."""
    if not hash_val or not password:
        return False
    return check_password_hash(hash_val, password)
