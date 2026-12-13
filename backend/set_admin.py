"""Set or change the admin login, or the family password that visitors need to see the photos.

Usage:
  python set_admin.py             admin ID and password
  python set_admin.py --family    family password (shared with relatives; view and download only)
  python set_admin.py --no-family remove the family password (anyone with the link can see the photos)

Passwords are stored only as salted PBKDF2 hashes. When piped, the values are read one per line.
"""
import getpass
import sys

from app import admin, db

db.init()
mode = sys.argv[1] if len(sys.argv) > 1 else ""


def ask_password(label):
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    pw = getpass.getpass(f"{label}: ")
    if pw != getpass.getpass("Repeat password: "):
        sys.exit("Passwords don't match")
    return pw


if mode == "--no-family":
    admin.set_view_password(None)
    print("Family password removed.")
elif mode == "--family":
    pw = ask_password("Family password")
    if len(pw) < 6:
        sys.exit("The family password needs at least 6 characters")
    admin.set_view_password(pw)
    print("Family password saved. Everyone who was let in before must enter the new one.")
elif mode == "":
    user = input("Admin ID: ").strip() if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
    pw = ask_password("Admin password")
    if not user or len(pw) < 8:
        sys.exit("ID is required and the password needs at least 8 characters")
    admin.set_credentials(user, pw)
    print(f"Admin '{user}' saved.")
else:
    sys.exit(__doc__)
