import os
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from database import get_db

def inspect():
    db = get_db()
    print("=" * 60)
    print("MONGODB DATABASE CONTENT INSPECTION")
    print("=" * 60)
    
    print("\n[USERS]")
    for u in db.users.find():
        print(f" - ID: {u['_id']}, Role: {u.get('role')}, Username: {u.get('username')}, Email: {u.get('email')}, Name: {u.get('full_name')}")

    print("\n[DEPARTMENTS]")
    for d in db.departments.find():
        print(f" - ID: {d['_id']}, Code: {d.get('code')}, Name: {d.get('name')}, HOD: {d.get('hod_user_id')}")

    print("\n[FACULTY]")
    for f in db.faculty.find():
        print(f" - ID: {f['_id']}, FacID: {f.get('faculty_id')}, Name: {f.get('full_name')}, Desig: {f.get('designation')}, Dept: {f.get('department_id')}")

    print("\n[STUDENTS]")
    for s in db.students.find():
        print(f" - ID: {s['_id']}, Reg: {s.get('registration_number')}, Name: {s.get('full_name')}, Program: {s.get('program')}, Session: {s.get('academic_semester', s.get('semester'))}")

    print("\n[STAFF (TECHNICAL & OFFICE)]")
    for st in db.staff.find():
        print(f" - ID: {st['_id']}, EmpID: {st.get('employee_id')}, Name: {st.get('full_name')}, Cat: {st.get('member_category')}, Desig: {st.get('designation')}, Dept: {st.get('department_id')}")

    print("\n[CUSTOM DESIGNATIONS]")
    for cd in db.custom_designations.find():
        print(f" - ID: {cd['_id']}, Name: {cd.get('designation_name')}, Cat: {cd.get('category')}, Dept: {cd.get('department_id')}")

    print("\n[HOD HISTORY]")
    for h in db.hod_history.find():
        print(f" - ID: {h['_id']}, Dept: {h.get('department_name')}, Prev: {h.get('previous_hod_name')}, New: {h.get('new_hod_name')}")

if __name__ == "__main__":
    inspect()

