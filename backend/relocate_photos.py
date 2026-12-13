"""Point the library at a new photos folder, keeping every name, tag and correction.

Usage:  python relocate_photos.py <old-folder> <new-folder>
e.g.    python relocate_photos.py /Users/me/Downloads/face/JPG /photos
Only local photos whose path starts with <old-folder> are changed. Running it twice is harmless.
"""
import sys
from pathlib import Path

from app import db

if len(sys.argv) != 3:
    sys.exit(__doc__)
old, new = (str(Path(a)).rstrip("/") for a in sys.argv[1:])
db.init()
with db.tx() as c:
    n = c.execute("UPDATE photos SET source_id = ? || substr(source_id, ?) WHERE source='local' AND source_id LIKE ?",
                  (new, len(old) + 1, old + "/%")).rowcount
    if (db.get_setting("local_folder") or "").rstrip("/") == old:
        c.execute("UPDATE settings SET value=? WHERE key='local_folder'", (new,))
missing = [r["source_id"] for r in db.q("SELECT source_id FROM photos WHERE source='local'") if not Path(r["source_id"]).exists()]
print(f"{n} photo paths moved from {old} to {new}. Missing files at the new place: {len(missing)}")
if n == 0 and missing:
    sys.exit(1)
