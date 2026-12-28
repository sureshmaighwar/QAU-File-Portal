import re
import sys
import uuid
import getpass
from datetime import datetime, timezone
from database import get_db, init_db_indexes
from auth import hash_password
from services.validation import (
    validate_name, validate_email, validate_phone,
    validate_username, validate_password
)
from services.account_service import is_username_taken, is_email_taken
from services.audit_service import log_audit_event


def is_initial_setup_allowed(db=None):
    """
    Initial Super Admin setup is enabled ONLY when zero users and zero Super Admins
    exist in MongoDB. Once the first Super Admin is created, setup locks automatically.
    """
    if db is None:
        db = get_db()
    return db.users.count_documents({}) == 0


def _derive_unique_username(email, db):
    """Derives a valid unique username from the Super Admin's email address."""
    local_part = (email.split("@", 1)[0] or "superadmin").lower()
    cleaned = re.sub(r"[^a-z0-9_.]", "", local_part).strip(".")
    if len(cleaned) < 3 or not cleaned[0].isalnum():
        cleaned = f"admin{cleaned}"
    candidate = cleaned[:30]
    if not db.users.find_one({"username": candidate}):
        return candidate
    suffix = uuid.uuid4().hex[:6]
    return f"{candidate[:23]}_{suffix}"


def register_first_super_admin(full_name, email, password, confirm_password, username=None, phone=""):
    """
    Shared backend creation logic for the first Super Admin (used by both `/setup`
    and `create_super_admin.py`).
    Strictly blocks creation once any account exists in MongoDB.
    Returns: (success: bool, user_doc_or_None, error_or_message: str)
    """
    db = get_db()
    init_db_indexes(db)

    if not is_initial_setup_allowed(db):
        return False, None, "Initial Super Admin setup is disabled because a user account already exists."

    ok_name, clean_name, err_name = validate_name(full_name)
    if not ok_name:
        return False, None, err_name

    ok_email, clean_email, err_email = validate_email(email)
    if not ok_email:
        return False, None, err_email
    if is_email_taken(clean_email):
        return False, None, f"Email '{clean_email}' is already registered."

    ok_pwd, err_pwd = validate_password(password, confirm_password)
    if not ok_pwd:
        return False, None, err_pwd

    if username and username.strip():
        ok_user, clean_username, err_user = validate_username(username)
        if not ok_user:
            return False, None, err_user
        if is_username_taken(clean_username):
            return False, None, f"Username '{clean_username}' is already taken."
    else:
        clean_username = _derive_unique_username(clean_email, db)

    clean_phone = ""
    if phone and phone.strip():
        ok_phone, clean_phone, err_phone = validate_phone(phone)
        if not ok_phone:
            return False, None, err_phone

    # Re-check atomically immediately before insert to prevent concurrent duplicate setup
    if db.users.count_documents({}) > 0:
        return False, None, "Initial Super Admin setup has already been completed."

    now = datetime.now(timezone.utc)
    user_doc = {
        "full_name": clean_name,
        "username": clean_username.lower(),
        "email": clean_email.lower(),
        "password_hash": hash_password(password),
        "phone": clean_phone,
        "role": "super_admin",
        "member_category": "Administrative Staff",
        "designation": "Super Administrator",
        "department_id": None,
        "linked_record_id": None,
        "is_active": True,
        "must_change_password": False,
        "created_at": now,
        "updated_at": now
    }

    result = db.users.insert_one(user_doc)
    user_doc["_id"] = result.inserted_id

    log_audit_event(
        action="initial_super_admin_created",
        resource_type="user",
        resource_id=str(result.inserted_id),
        user_id=result.inserted_id,
        user_name=clean_name,
        system_role="super_admin",
        new_state="active",
        remarks=f"Initial Super Admin account created ({clean_email})."
    )
    return True, user_doc, f"Super Admin account created successfully for {clean_email}."


def create_super_admin(full_name=None, username=None, email=None, phone=None, password=None):
    """
    CLI entry point for creating the initial university Super Admin account.
    Refuses execution once any user or Super Admin already exists.
    """
    print("\n" + "=" * 60)
    print("      UNIVERSITY MANAGEMENT SYSTEM - SUPER ADMIN SETUP")
    print("=" * 60)

    try:
        db = get_db()
        init_db_indexes(db)
    except Exception as e:
        print(f"\n[ERROR] Failed to connect to MongoDB: {e}")
        print("Please verify that your local MongoDB server is running.")
        sys.exit(1)

    if not is_initial_setup_allowed(db):
        print("\n[BLOCKED] Initial Super Admin setup is disabled because user account(s) already exist.")
        print("Manage administrators securely from inside the logged-in Super Admin panel.\n")
        return False

    # 1. Full Name
    while not full_name:
        raw_name = input("Enter Super Admin Full Name: ").strip()
        ok, val, err = validate_name(raw_name)
        if ok:
            full_name = val
            break
        print(f"  [!] {err}")

    # 2. Email
    while not email:
        raw_email = input("Enter Email Address: ").strip()
        ok, val, err = validate_email(raw_email)
        if not ok:
            print(f"  [!] {err}")
            continue
        if is_email_taken(val):
            print(f"  [!] Email '{val}' is already registered.")
            continue
        email = val
        break

    # 3. Optional Username
    if username is None:
        raw_user = input("Enter Username (leave blank to auto-generate from email): ").strip()
        if raw_user:
            ok, val, err = validate_username(raw_user)
            if ok and not is_username_taken(val):
                username = val
            else:
                print(f"  [!] {err or 'Username unavailable.'} Using email-derived username or enter again.")
                username = None

    # 4. Optional Phone
    if phone is None:
        raw_phone = input("Enter Phone Number (optional, e.g. 03001234567): ").strip()
        if raw_phone:
            ok, val, err = validate_phone(raw_phone)
            if ok:
                phone = val
            else:
                print(f"  [!] {err} (skipping optional phone)")
                phone = ""
        else:
            phone = ""

    # 5. Password & Confirmation
    confirm_password = password
    while not password:
        try:
            p1 = getpass.getpass("Enter Password (min 8 chars, 1 uppercase, 1 lowercase, 1 number): ")
        except Exception:
            p1 = input("Enter Password: ")

        try:
            p2 = getpass.getpass("Confirm Password: ")
        except Exception:
            p2 = input("Confirm Password: ")

        ok, err = validate_password(p1, p2)
        if ok:
            password = p1
            confirm_password = p2
            break
        print(f"  [!] {err}")

    ok, user_doc, msg = register_first_super_admin(
        full_name=full_name,
        email=email,
        password=password,
        confirm_password=confirm_password,
        username=username,
        phone=phone or ""
    )
    if not ok:
        print(f"\n[ERROR] {msg}")
        return False

    print("\n" + "-" * 60)
    print(" [SUCCESS] First Super Admin account created successfully!")
    print(f"   User ID   : {user_doc['_id']}")
    print(f"   Full Name : {user_doc['full_name']}")
    print(f"   Username  : {user_doc['username']}")
    print(f"   Email     : {user_doc['email']}")
    print("   Role      : super_admin")
    print("-" * 60)
    print("Initial setup is now automatically locked.")
    print("Start the Flask server (`python app.py`) and sign in with your credentials.\n")
    return True


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Create initial Super Admin account for University Management System")
    parser.add_argument("--name", help="Full Name of Super Admin")
    parser.add_argument("--username", help="Optional username for login")
    parser.add_argument("--email", help="Email address")
    parser.add_argument("--phone", default="", help="Optional phone number")
    parser.add_argument("--password", help="Account password")
    args = parser.parse_args()

    create_super_admin(
        full_name=args.name,
        username=args.username,
        email=args.email,
        phone=args.phone,
        password=args.password
    )
