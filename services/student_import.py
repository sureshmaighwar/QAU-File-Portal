import csv
import io
import secrets
import string
from bson.objectid import ObjectId
from database import get_db, to_object_id
from services.validation import (
    validate_name, validate_email, validate_phone, 
    validate_code, validate_academic_session, validate_semester
)
from services.account_service import (
    is_username_taken, is_email_taken, is_registration_number_taken,
    create_student_member
)

REQUIRED_HEADERS = ["student_name", "registration_number", "email", "phone", "program", "academic_semester"]

def generate_sample_csv():
    """Generates a sample CSV template as a string for download."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(REQUIRED_HEADERS)
    writer.writerow(["Ali Ahmed", "BSCS-001", "ali@example.com", "+923001234567", "BSCS", "Spring 2026"])
    writer.writerow(["Ahmed Khan", "BSCS-002", "ahmed@example.com", "+923001234568", "BSCS", "Fall 2026"])
    writer.writerow(["Fatima Noor", "BSSE-101", "fatima@example.com", "+923019876543", "BSSE", "Spring 2026"])
    return output.getvalue()

def generate_temporary_password(length=10):
    """
    Generates a secure temporary password complying with:
    - At least 1 uppercase letter
    - At least 1 lowercase letter
    - At least 1 digit
    - At least 1 special char
    """
    upper = secrets.choice(string.ascii_uppercase)
    lower = secrets.choice(string.ascii_lowercase)
    digit = secrets.choice(string.digits)
    special = secrets.choice("!@#$%&*")
    remaining = [secrets.choice(string.ascii_letters + string.digits) for _ in range(length - 4)]
    password_chars = [upper, lower, digit, special] + remaining
    # Shuffle for randomness
    secrets.SystemRandom().shuffle(password_chars)
    return "".join(password_chars)

def process_student_csv(csv_text, department_id):
    """
    Parses, validates, and imports students from a CSV string.
    Enforces department association on server side.
    
    Returns a dict with:
      - success: bool
      - total_rows: int
      - imported_count: int
      - failed_count: int
      - duplicate_count: int
      - invalid_count: int
      - failed_rows: list of dicts {row_num, reg_num, reason}
      - credentials: list of dicts {registration_number, full_name, username, temp_password}
      - error_message: str or None
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid or not db.departments.find_one({"_id": dept_oid}):
        return {
            "success": False,
            "error_message": "Invalid or non-existent target department.",
            "total_rows": 0,
            "imported_count": 0,
            "failed_count": 0,
            "duplicate_count": 0,
            "invalid_count": 0,
            "failed_rows": [],
            "credentials": []
        }

    # Normalize line endings and read with csv.reader
    f = io.StringIO(csv_text.strip())
    reader = csv.reader(f)
    
    try:
        header_row = next(reader, None)
    except Exception as e:
        return {
            "success": False,
            "error_message": f"Could not read CSV file: {str(e)}",
            "total_rows": 0,
            "imported_count": 0,
            "failed_count": 0,
            "duplicate_count": 0,
            "invalid_count": 0,
            "failed_rows": [],
            "credentials": []
        }
        
    if not header_row:
        return {
            "success": False,
            "error_message": "Uploaded CSV file is empty.",
            "total_rows": 0,
            "imported_count": 0,
            "failed_count": 0,
            "duplicate_count": 0,
            "invalid_count": 0,
            "failed_rows": [],
            "credentials": []
        }

    # Clean header names (strip spaces, lowercase)
    clean_headers = [h.strip().lower() for h in header_row]
    base_required = ["student_name", "registration_number", "email", "phone", "program"]
    missing_headers = [h for h in base_required if h not in clean_headers]
    
    # Check for academic_semester or legacy semester header
    sem_header = "academic_semester" if "academic_semester" in clean_headers else ("semester" if "semester" in clean_headers else None)
    if not sem_header:
        missing_headers.append("academic_semester")

    if missing_headers:
        return {
            "success": False,
            "error_message": f"Invalid CSV headers. Missing required columns: {', '.join(missing_headers)}. Expected columns: {', '.join(REQUIRED_HEADERS)}",
            "total_rows": 0,
            "imported_count": 0,
            "failed_count": 0,
            "duplicate_count": 0,
            "invalid_count": 0,
            "failed_rows": [],
            "credentials": []
        }

    col_map = {name: idx for idx, name in enumerate(clean_headers)}

    total_rows = 0
    imported_count = 0
    duplicate_count = 0
    invalid_count = 0
    failed_rows = []
    credentials = []

    # Track seen in current batch to detect internal duplicates
    seen_reg_nums = set()
    seen_emails = set()

    for row_idx, row in enumerate(reader, start=2): # Line 2 is first data row
        if not row or not any(field.strip() for field in row):
            continue  # Skip entirely blank lines
        
        total_rows += 1
        
        # Check column count
        if len(row) < len(clean_headers):
            invalid_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": "N/A",
                "reason": f"Malformed row: expected {len(clean_headers)} columns, found {len(row)}."
            })
            continue

        raw_name = row[col_map["student_name"]].strip()
        raw_reg = row[col_map["registration_number"]].strip()
        raw_email = row[col_map["email"]].strip()
        raw_phone = row[col_map["phone"]].strip()
        raw_program = row[col_map["program"]].strip()
        raw_semester = row[col_map[sem_header]].strip()

        # Validate Name
        v_name_ok, clean_name, name_err = validate_name(raw_name)
        if not v_name_ok:
            invalid_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": raw_reg or "N/A",
                "reason": f"Name validation failed: {name_err}"
            })
            continue

        # Validate Registration Number
        v_reg_ok, clean_reg, reg_err = validate_code(raw_reg, "Registration Number")
        if not v_reg_ok:
            invalid_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": raw_reg or "N/A",
                "reason": f"Registration number validation failed: {reg_err}"
            })
            continue

        # Check duplicate registration number within this batch
        if clean_reg in seen_reg_nums:
            duplicate_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": "Duplicate registration number in the uploaded CSV file."
            })
            continue

        # Check duplicate registration number in database
        if is_registration_number_taken(clean_reg):
            duplicate_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": f"Registration number '{clean_reg}' already exists in the database."
            })
            continue

        # Validate Email
        v_email_ok, clean_email, email_err = validate_email(raw_email)
        if not v_email_ok:
            invalid_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": f"Email validation failed: {email_err}"
            })
            continue

        # Check duplicate email within this batch
        if clean_email in seen_emails:
            duplicate_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": "Duplicate email address in the uploaded CSV file."
            })
            continue

        # Check duplicate email in database
        if is_email_taken(clean_email):
            duplicate_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": f"Email '{clean_email}' is already in use in the database."
            })
            continue

        # Validate Phone
        v_phone_ok, clean_phone, phone_err = validate_phone(raw_phone)
        if not v_phone_ok:
            invalid_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": f"Phone validation failed: {phone_err}"
            })
            continue

        # Validate Program
        if not raw_program or len(raw_program) < 2 or len(raw_program) > 30:
            invalid_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": "Program must be between 2 and 30 characters (e.g. BSCS, BBA)."
            })
            continue
        clean_program = raw_program.upper()

        # Validate Academic Semester / Session
        v_sem_ok, clean_sem, sem_err = validate_academic_session(raw_semester)
        if not v_sem_ok:
            # Check if legacy numeric semester was provided (e.g. 1 to 12)
            v_num_ok, num_val, _ = validate_semester(raw_semester)
            if v_num_ok:
                clean_sem = f"Semester {num_val}"
            else:
                invalid_count += 1
                failed_rows.append({
                    "row_number": row_idx,
                    "registration_number": clean_reg,
                    "reason": f"Academic semester validation failed: {sem_err}"
                })
                continue

        # Generate a unique username based on registration number
        base_username = clean_reg.lower().replace("-", "").replace("_", "").replace("/", "")
        username = base_username
        suffix = 1
        while is_username_taken(username):
            username = f"{base_username}_{suffix}"
            suffix += 1

        # Generate secure temporary password
        temp_pwd = generate_temporary_password(10)

        # Create Student and User account
        created_ok, rec_id, create_err = create_student_member(
            full_name=clean_name,
            registration_number=clean_reg,
            email=clean_email,
            phone=clean_phone,
            program=clean_program,
            academic_semester=clean_sem,
            department_id=dept_oid,
            username=username,
            password=temp_pwd,
            is_active=True,
            must_change_password=True  # Force change password on first login
        )

        if not created_ok:
            invalid_count += 1
            failed_rows.append({
                "row_number": row_idx,
                "registration_number": clean_reg,
                "reason": f"Database insertion failed: {create_err}"
            })
            continue

        # Mark seen
        seen_reg_nums.add(clean_reg)
        seen_emails.add(clean_email)
        imported_count += 1

        credentials.append({
            "registration_number": clean_reg,
            "full_name": clean_name,
            "username": username,
            "temporary_password": temp_pwd
        })

    failed_count = duplicate_count + invalid_count

    return {
        "success": True,
        "error_message": None,
        "total_rows": total_rows,
        "imported_count": imported_count,
        "failed_count": failed_count,
        "duplicate_count": duplicate_count,
        "invalid_count": invalid_count,
        "failed_rows": failed_rows,
        "credentials": credentials
    }

