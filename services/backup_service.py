import os
import sys
import json
from datetime import datetime, timezone

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from bson import json_util
from database import get_db

def create_database_backup(backup_dir="backups"):
    """
    Creates a timestamped JSON backup of all collections in the MongoDB database.
    Preserves all document structures, ObjectIds, and datetimes using bson.json_util.
    """
    os.makedirs(backup_dir, exist_ok=True)
    db = get_db()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_file = os.path.join(backup_dir, f"mongodb_backup_{timestamp}.json")

    backup_data = {
        "timestamp": timestamp,
        "database_name": db.name,
        "collections": {}
    }

    collection_names = db.list_collection_names()
    total_docs = 0

    for col_name in collection_names:
        docs = list(db[col_name].find())
        total_docs += len(docs)
        backup_data["collections"][col_name] = json.loads(json_util.dumps(docs))

    with open(backup_file, "w", encoding="utf-8") as f:
        json.dump(backup_data, f, indent=2, ensure_ascii=False)

    print(f"[BACKUP] Successfully created backup file: {backup_file}")
    print(f"[BACKUP] Collections backed up: {len(collection_names)} | Total documents: {total_docs}")
    return backup_file

if __name__ == "__main__":
    create_database_backup()
