import getpass
import sys

from . import auth


def main():
    auth.initialize()
    if sys.argv[1:] == ["require-mfa-enrollment"]:
        email=input("Administrator email for MFA re-enrollment: ").strip().lower()
        if input("Type RE-ENROLL to revoke old MFA and require setup at next login: ") != "RE-ENROLL":
            raise SystemExit("MFA recovery cancelled.")
        with auth.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=db.execute("SELECT * FROM users WHERE email=? AND role='admin'",(email,)).fetchone()
            if not auth.active_user(user):
                raise SystemExit("Active administrator not found.")
            db.execute("UPDATE users SET mfa_secret=NULL,mfa_counter=-1,mfa_enrollment_required=1 WHERE id=?",(user["id"],))
            auth.revoke_auth(db,user["id"])
        auth.audit(email,"auth.mfa_recovery","security","account",details="Local administrator requested re-enrollment")
        print("MFA enrollment is required at next login.")
        return
    bootstrap = sys.argv[1:] == ["bootstrap-admin"]
    if not bootstrap and sys.argv[1:] != ["create-admin"]:
        raise SystemExit("Usage: python -m app.cli create-admin | bootstrap-admin | require-mfa-enrollment")
    with auth.connect() as db:
        if bootstrap and db.execute("SELECT 1 FROM users").fetchone():
            raise SystemExit("Bootstrap requires an empty user database; existing accounts were preserved.")
        if db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
            print("Administrator already exists.")
            return
    print("Set the first GyuLab administrator. Password is not displayed or stored in plaintext.")
    name = input("Administrator name: ").strip()
    if bootstrap and not name:
        raise SystemExit("Administrator name is required.")
    name = name or "Administrator"
    email = input("Administrator email: ").strip()
    enroll = True if bootstrap else input("Enable authenticator-app TOTP now? [Y/n]: ").strip().lower() != "n"
    minimum = 8 if enroll else 12
    while True:
        password = getpass.getpass(f"Administrator password ({minimum}+ characters): ")
        if not minimum <= len(password) <= 1024:
            print(f"Use at least {minimum} characters. Please try again.")
            continue
        if password != getpass.getpass("Confirm administrator password: "):
            print("Passwords do not match. Please try again.")
            continue
        break
    auth.create_user(name,email,password,"admin",["*"],mfa_enrollment_required=enroll)
    if enroll:
        print("Register your authenticator app at first login.")
    print("GyuLab administrator created.")


if __name__ == "__main__":
    main()
