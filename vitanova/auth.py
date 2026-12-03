"""Salted scrypt password hashing and backend role checks."""
import hashlib, hmac, os
from datetime import datetime, timedelta
from .db import tx, one, audit, now

PERMISSIONS = {
    "submit_reading": {"admin", "doctor", "nurse", "asha"},
    "complete_task": {"doctor", "nurse", "asha"},
    "approve_message": {"doctor", "nurse"},
    "acknowledge": {"doctor"},
    "resolve": {"doctor"},
    "configure": {"admin"},
}

def require(con, user, permission):
    """Re-read the role from the database, so a forged dict gains nothing."""
    row = one(con, "SELECT username, role FROM users WHERE username=?", (user or {}).get("username"))
    if not row or row["role"] not in PERMISSIONS[permission]:
        raise PermissionError(f"Not permitted: {permission}")
    return row

def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)

def create_user(con, username, password, role):
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    salt = os.urandom(16)
    with tx(con):
        con.execute("INSERT INTO users(username,pw_hash,role) VALUES(?,?,?)",
                    (username, salt.hex() + ":" + _hash(password, salt).hex(), role))
        audit(con, "system", "user_created", username, role)

def login(con, username, password):
    u = one(con, "SELECT * FROM users WHERE username=?", username)
    if not u or (u["locked_until"] and u["locked_until"] > now()):
        return None
    salt, digest = u["pw_hash"].split(":")
    ok = hmac.compare_digest(_hash(password, bytes.fromhex(salt)).hex(), digest)
    with tx(con):
        if ok:
            con.execute("UPDATE users SET failed=0, locked_until=NULL WHERE id=?", (u["id"],))
        else:
            failed = u["failed"] + 1
            lock = (datetime.now() + timedelta(minutes=5)).isoformat(timespec="seconds") if failed >= 5 else None
            con.execute("UPDATE users SET failed=?, locked_until=? WHERE id=?", (failed % 5, lock, u["id"]))
        audit(con, username, "login_ok" if ok else "login_failed", username)
    return {"username": u["username"], "role": u["role"]} if ok else None
