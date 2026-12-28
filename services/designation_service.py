"""
Designation & Member Category Service for File Management System.
Handles:
- Member Categories: Academic Staff, Administrative Staff, Student
- Standard Designations per Category
- Custom Department Designations stored in MongoDB
- Dynamic Designation Retrieval
- System Access Role Mapping & Validation
"""

import re
from datetime import datetime, timezone
from bson.objectid import ObjectId
from database import get_db, to_object_id

MEMBER_CATEGORIES = [
    "Academic Staff",
    "Administrative Staff",
    "Student"
]

SYSTEM_ROLES = [
    "super_admin",
    "hod",
    "department_admin",
    "faculty",
    "staff",
    "student"
]

# Standard default designations mapped strictly per category
DEFAULT_DESIGNATIONS = {
    "Academic Staff": [
        "Lecturer",
        "Assistant Professor",
        "Associate Professor",
        "Professor",
        "Visiting Faculty"
    ],
    "Administrative Staff": [
        "Department Coordinator",
        "Office Assistant",
        "Clerk",
        "Office Superintendent"
    ],
    "Student": [
        "BS Student",
        "MS Student",
        "MPhil Student",
        "PhD Student"
    ]
}

def utc_now():
    """Returns the current UTC datetime."""
    return datetime.now(timezone.utc)

def get_default_system_role_for_category(category):
    """
    Returns the appropriate default System Access Role for a given Member Category.
    - Academic Staff -> faculty
    - Administrative Staff -> staff
    - Student -> student
    """
    if category == "Academic Staff":
        return "faculty"
    elif category == "Administrative Staff":
        return "staff"
    elif category == "Student":
        return "student"
    return "staff"

def get_allowed_system_roles_for_category(category):
    """
    Returns allowed base system access roles when creating regular department members.
    HOD and Department Admin are strictly appointed via governance workflows, never direct member creation.
    """
    if category == "Academic Staff":
        return ["faculty"]
    elif category == "Administrative Staff":
        return ["staff"]
    elif category == "Student":
        return ["student"]
    return ["staff"]

def get_all_designations_map(department_id=None):
    """
    Returns a dictionary mapping each Member Category to a combined list of:
    - Default standard designations
    - Department-specific custom designations (if department_id provided)
    """
    result = {}
    for cat, desigs in DEFAULT_DESIGNATIONS.items():
        result[cat] = list(desigs)

    if department_id:
        db = get_db()
        dept_oid = to_object_id(department_id)
        if dept_oid:
            custom_records = list(db.custom_designations.find({"department_id": dept_oid}).sort("designation_name", 1))
            for item in custom_records:
                cat = item.get("category")
                dname = item.get("designation_name")
                if cat in result and dname and dname not in result[cat]:
                    result[cat].append(dname)

    return result

def get_designations_for_category(category, department_id=None):
    """
    Returns the list of designations available for a specific category and department.
    Includes both built-in designations and active custom designations.
    """
    if category not in MEMBER_CATEGORIES:
        return []

    desigs = list(DEFAULT_DESIGNATIONS.get(category, []))

    if department_id:
        db = get_db()
        dept_oid = to_object_id(department_id)
        if dept_oid:
            custom_records = list(db.custom_designations.find({
                "department_id": dept_oid,
                "category": category
            }).sort("designation_name", 1))
            for item in custom_records:
                dname = item.get("designation_name")
                if dname and dname not in desigs:
                    desigs.append(dname)

    return desigs

def is_valid_designation_for_category(category, designation, department_id=None):
    """
    Checks if a given designation is valid for the specified category and department.
    """
    if not category or not designation:
        return False
    available = get_designations_for_category(category, department_id)
    return any(designation.strip().lower() == d.lower() for d in available)

def add_custom_designation(department_id, category, designation_name, created_by_user_id=None):
    """
    Adds a custom designation linked to a specific department and category in MongoDB.
    Enforces:
    - Must be linked to a valid department.
    - Category must be one of the 4 valid Member Categories.
    - Designation name must be between 2 and 60 characters.
    - Cannot duplicate an existing default or custom designation in this department and category.
    Returns: (success: bool, custom_id: str or None, error_message: str or None)
    """
    if not department_id:
        return False, None, "Department ID is required."
    
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return False, None, "Invalid department ID."

    db = get_db()
    dept = db.departments.find_one({"_id": dept_oid})
    if not dept:
        return False, None, "Department not found."

    if category not in MEMBER_CATEGORIES:
        return False, None, f"Invalid Member Category. Allowed categories: {', '.join(MEMBER_CATEGORIES)}."

    if not designation_name or not isinstance(designation_name, str):
        return False, None, "Designation name is required."

    cleaned_name = " ".join(designation_name.strip().split()).title()
    if len(cleaned_name) < 2 or len(cleaned_name) > 60:
        return False, None, "Designation name must be between 2 and 60 characters."

    # Check against default designations
    for existing in DEFAULT_DESIGNATIONS.get(category, []):
        if existing.lower() == cleaned_name.lower():
            return False, None, f"'{cleaned_name}' is already a standard designation for {category}."

    # Check against existing custom designations for this department & category
    existing_custom = db.custom_designations.find_one({
        "department_id": dept_oid,
        "category": category,
        "designation_name": {"$regex": f"^{re.escape(cleaned_name)}$", "$options": "i"}
    })
    if existing_custom:
        return False, None, f"Custom designation '{cleaned_name}' already exists in this department under {category}."

    now = utc_now()
    doc = {
        "department_id": dept_oid,
        "department_name": dept.get("name"),
        "category": category,
        "designation_name": cleaned_name,
        "created_by": to_object_id(created_by_user_id) if created_by_user_id else None,
        "created_at": now
    }

    res = db.custom_designations.insert_one(doc)
    return True, str(res.inserted_id), None

def delete_custom_designation(custom_id, department_id):
    """
    Deletes a custom designation.
    Verifies that it belongs to the specified department.
    Checks whether active users are currently assigned this designation.
    Returns: (success: bool, error_message: str or None)
    """
    db = get_db()
    cid = to_object_id(custom_id)
    dept_oid = to_object_id(department_id)
    if not cid or not dept_oid:
        return False, "Invalid identifier."

    custom_doc = db.custom_designations.find_one({"_id": cid, "department_id": dept_oid})
    if not custom_doc:
        return False, "Custom designation not found in this department."

    # Check if any user in this department currently holds this designation
    desig_name = custom_doc.get("designation_name")
    active_users = db.users.count_documents({
        "department_id": dept_oid,
        "designation": desig_name
    })
    if active_users > 0:
        return False, f"Cannot delete '{desig_name}' because {active_users} department member(s) currently hold this designation. Reassign them first."

    db.custom_designations.delete_one({"_id": cid})
    return True, None

def get_department_custom_designations(department_id):
    """
    Fetches all custom designations created for a given department.
    """
    db = get_db()
    dept_oid = to_object_id(department_id)
    if not dept_oid:
        return []
    return list(db.custom_designations.find({"department_id": dept_oid}).sort([("category", 1), ("designation_name", 1)]))

