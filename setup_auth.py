"""
setup_auth.py — one-time (re-runnable) generator for auth_secret.json, which holds the
dashboard's login password hash and Flask session secret key. Never commit this file or
auth_secret.json anywhere public; auth_secret.json holds a password hash (not the plaintext)
plus the raw session-signing key.

Run: python setup_auth.py            (keeps the existing password if auth_secret.json exists)
     python setup_auth.py --password "NewPassword123"   (sets/changes the password)
"""
import argparse
import json
import os
import secrets

from werkzeug.security import generate_password_hash

HERE = os.path.dirname(os.path.abspath(__file__))
SECRET_FILE = os.path.join(HERE, "auth_secret.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--password", help="Set/change the login password")
    args = parser.parse_args()

    existing = {}
    if os.path.exists(SECRET_FILE):
        with open(SECRET_FILE, "r", encoding="utf-8") as f:
            existing = json.load(f)

    secret_key = existing.get("secret_key") or secrets.token_hex(32)

    if args.password:
        password_hash = generate_password_hash(args.password)
        print("Password updated.")
    elif existing.get("password_hash"):
        password_hash = existing["password_hash"]
        print("Keeping existing password (pass --password to change it).")
    else:
        raise SystemExit("No existing auth_secret.json and no --password given. "
                          "Run: python setup_auth.py --password \"YourPassword\"")

    with open(SECRET_FILE, "w", encoding="utf-8") as f:
        json.dump({"secret_key": secret_key, "password_hash": password_hash}, f)
    print(f"Wrote {SECRET_FILE}")


if __name__ == "__main__":
    main()
