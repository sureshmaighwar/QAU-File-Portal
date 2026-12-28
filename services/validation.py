import re
from bson.objectid import ObjectId

# Regular expression for email validation
EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")

# Name regex: letters, spaces, dots, hyphens, apostrophes (no numbers)
NAME_REGEX = re.compile(r"^[a-zA-Z\s\.\'\-]+$")

# Username regex: alphanumeric, underscores, hyphens, dots
USERNAME_REGEX = re.compile(r"^[a-zA-Z0-9_\.\-]{3,30}$")

# Registration Number / Faculty ID / Code regex
CODE_REGEX = re.compile(r"^[a-zA-Z0-9_\-\.\/]{2,30}$")

# Academic Semester / Session regex (e.g. Spring 2026, Fall 2026, Summer 2027)
SESSION_REGEX = re.compile(r"^(Spring|Fall|Summer)\s+(20\d{2})$", re.IGNORECASE)

# Valid standard faculty designations
FACULTY_DESIGNATIONS = [
    "Lecturer",
    "Assistant Professor",
    "Associate Professor",
    "Professor",
    "Visiting Faculty"
]

def validate_name(name):
    """
    Validates a person's full name.
    - Must be between 2 and 100 characters.
    - Only contains English letters, spaces, dots, hyphens, and apostrophes.
    - No numbers allowed.
    Returns: (is_valid: bool, cleaned_name: str, error_message: str or None)
    """
    if not name or not isinstance(name, str):
        return False, "", "Name is required."
    
    cleaned = " ".join(name.strip().split())
    if len(cleaned) < 2 or len(cleaned) > 100:
        return False, cleaned, "Name must be between 2 and 100 characters long."
    
    if not NAME_REGEX.match(cleaned):
        return False, cleaned, "Name cannot contain numbers or special characters (only letters, spaces, hyphens, dots, apostrophes)."
    
    return True, cleaned, None

def validate_email(email):
    """
    Validates and normalizes an email address.
    - Strips leading/trailing spaces.
    - Converts to lowercase.
    - Enforces standard email format (must have domain with dot).
    Returns: (is_valid: bool, cleaned_email: str, error_message: str or None)
    """
    if not email or not isinstance(email, str):
        return False, "", "Email is required."
    
    cleaned = email.strip().lower()
    
    if len(cleaned) < 5 or len(cleaned) > 120:
        return False, cleaned, "Email length must be between 5 and 120 characters."
    
    if not EMAIL_REGEX.match(cleaned):
        return False, cleaned, "Invalid email format. Example: user@example.com"
    
    parts = cleaned.split("@")
    if len(parts) != 2:
        return False, cleaned, "Invalid email format."
    domain = parts[1]
    if "." not in domain:
        return False, cleaned, "Email domain must contain a valid top-level domain (e.g. .com, .edu.pk)."
    domain_parts = domain.split(".")
    if any(len(p) == 0 for p in domain_parts) or len(domain_parts[-1]) < 2:
        return False, cleaned, "Email has an invalid domain extension."
    
    return True, cleaned, None

def validate_phone(phone):
    """
    Validates and normalizes phone numbers (Pakistani and International).
    Supported Pakistani formats:
      03001234567 -> +923001234567
      923001234567 -> +923001234567
      +923001234567 -> +923001234567
    Supported International formats:
      +1234567890, +447911123456, +971501234567, etc.
      Also supports '00' international prefix (e.g. 001... -> +1...).
    Returns: (is_valid: bool, normalized_phone: str, error_message: str or None)
    """
    if not phone or not isinstance(phone, str):
        return False, "", "Phone number is required."
    
    # Strip spaces, hyphens, brackets, dots
    cleaned = re.sub(r"[\s\-\(\)\.]", "", phone.strip())
    
    # Normalize 00 prefix to +
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    
    # Check for invalid characters (only digits and leading plus allowed)
    if not re.match(r"^\+?[0-9]+$", cleaned):
        return False, cleaned, "Phone number can only contain digits and an optional leading '+'."
    
    # 1. Pakistani formats
    # 03XXXXXXXXX (11 digits starting with 03)
    if re.match(r"^03\d{9}$", cleaned):
        normalized = "+92" + cleaned[1:]
        return True, normalized, None
    
    # 923XXXXXXXXX (12 digits starting with 923)
    if re.match(r"^923\d{9}$", cleaned):
        normalized = "+" + cleaned
        return True, normalized, None
    
    # +923XXXXXXXXX (13 chars starting with +923)
    if re.match(r"^\+923\d{9}$", cleaned):
        return True, cleaned, None
    
    # 2. International E.164 format (+ followed by 8 to 15 digits)
    if re.match(r"^\+[1-9]\d{7,14}$", cleaned):
        return True, cleaned, None
    
    # 3. Digits without leading plus (between 10 and 15 digits, fallback to +<digits>)
    if re.match(r"^[1-9]\d{9,14}$", cleaned):
        normalized = "+" + cleaned
        return True, normalized, None

    return False, cleaned, "Invalid phone number. Acceptable formats include Pakistani (03001234567) or international (+14155552671)."

def validate_password(password, confirm_password=None):
    """
    Validates password strength:
    - Minimum 8 characters.
    - At least one uppercase letter [A-Z].
    - At least one lowercase letter [a-z].
    - At least one digit [0-9].
    - If confirm_password is provided, both must match.
    Returns: (is_valid: bool, error_message: str or None)
    """
    if not password:
        return False, "Password cannot be empty."
    
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    
    if not re.search(r"[A-Z]", password):
        return False, "Password must contain at least one uppercase letter (A-Z)."
        
    if not re.search(r"[a-z]", password):
        return False, "Password must contain at least one lowercase letter (a-z)."
        
    if not re.search(r"[0-9]", password):
        return False, "Password must contain at least one number (0-9)."
    
    if confirm_password is not None and password != confirm_password:
        return False, "Password confirmation does not match."
        
    return True, None

def validate_username(username):
    """
    Validates username:
    - 3 to 30 characters.
    - Only alphanumeric, underscores, dots, hyphens.
    - No spaces.
    Returns: (is_valid: bool, cleaned_username: str, error_message: str or None)
    """
    if not username or not isinstance(username, str):
        return False, "", "Username is required."
    
    cleaned = username.strip().lower()
    if len(cleaned) < 3 or len(cleaned) > 30:
        return False, cleaned, "Username must be between 3 and 30 characters."
    
    if not USERNAME_REGEX.match(cleaned):
        return False, cleaned, "Username can only contain letters, numbers, underscores, dots, and hyphens (no spaces)."
    
    return True, cleaned, None

def validate_code(code, field_name="Code"):
    """
    Validates identifiers like Department Code, Employee ID, Faculty ID, Registration Number.
    Returns: (is_valid: bool, cleaned_code: str, error_message: str or None)
    """
    if not code or not isinstance(code, str):
        return False, "", f"{field_name} is required."
    
    cleaned = code.strip().upper()
    if len(cleaned) < 2 or len(cleaned) > 30:
        return False, cleaned, f"{field_name} must be between 2 and 30 characters."
    
    if not CODE_REGEX.match(cleaned):
        return False, cleaned, f"{field_name} can only contain letters, numbers, hyphens, dots, and slashes."
    
    return True, cleaned, None

def validate_designation(designation, department_id=None, category="Academic Staff"):
    """
    Validates that designation is either standard or an approved custom designation for this department.
    Returns: (is_valid: bool, canonical_designation: str, error_message: str or None)
    """
    if not designation or not isinstance(designation, str):
        return False, "", "Designation is required."
    
    cleaned = designation.strip().title()
    for valid_desig in FACULTY_DESIGNATIONS:
        if cleaned.lower() == valid_desig.lower():
            return True, valid_desig, None
            
    # Check custom designations if department_id is supplied
    if department_id:
        from database import get_db, to_object_id
        db = get_db()
        dept_oid = to_object_id(department_id)
        if dept_oid:
            custom = db.custom_designations.find_one({
                "department_id": dept_oid,
                "category": category,
                "designation_name": {"$regex": f"^{re.escape(cleaned)}$", "$options": "i"}
            })
            if custom:
                return True, custom.get("designation_name", cleaned), None

    return False, cleaned, f"Invalid designation. Allowed standard designations: {', '.join(FACULTY_DESIGNATIONS)}."

def validate_hod_eligibility(designation, department_id, exclude_faculty_id=None):
    """
    Validates HOD appointment eligibility per university rules:
    - Professor is the preferred designation for HOD.
    - Associate Professor can become HOD ONLY IF no eligible Professor is available in that department.
    - Lecturer cannot become HOD.
    - Assistant Professor cannot become HOD.
    Returns: (is_eligible: bool, error_message: str or None)
    """
    ok_desig, desig, err = validate_designation(designation)
    if not ok_desig:
        return False, err

    if desig in ["Lecturer", "Assistant Professor"]:
        return False, f"{desig}s are not eligible to be appointed as Head of Department (HOD). Only Professors and Associate Professors (if no Professor is available) are eligible."

    if desig == "Professor":
        return True, None

    # If Associate Professor, verify whether an eligible Professor exists in this department
    if desig == "Associate Professor":
        if department_id:
            from database import get_db, to_object_id
            db = get_db()
            dept_oid = to_object_id(department_id)
            query = {
                "department_id": dept_oid,
                "designation": "Professor",
                "is_active": True
            }
            if exclude_faculty_id:
                query["_id"] = {"$ne": to_object_id(exclude_faculty_id)}
            
            prof_count = db.faculty.count_documents(query)
            if prof_count > 0:
                return False, f"Cannot appoint an Associate Professor as HOD because this department already has {prof_count} active Professor(s). A Professor must be appointed."

        return True, None

    return False, "Ineligible faculty designation for HOD."

def validate_academic_session(session_name):
    """
    Validates the Academic Semester / Session string.
    Examples: 'Fall 2026', 'Spring 2027', 'Summer 2026'.
    Returns: (is_valid: bool, cleaned_session: str, error_message: str or None)
    """
    if not session_name or not isinstance(session_name, str):
        return False, "", "Academic Semester / Session is required."
    
    cleaned = " ".join(session_name.strip().split()).title()
    match = SESSION_REGEX.match(cleaned)
    if not match:
        return False, cleaned, "Invalid Academic Session format. Expected format: 'Season Year' (e.g., 'Fall 2026', 'Spring 2027')."
    
    return True, cleaned, None

def validate_semester(semester):
    """
    Legacy helper for numerical semester, backwards-compatible.
    """
    try:
        val = int(semester)
        if val < 1 or val > 12:
            return False, 0, "Semester must be between 1 and 12."
        return True, val, None
    except (ValueError, TypeError):
        return False, 0, "Semester must be an integer between 1 and 12."
