"""Creates demo accounts and synthetic patients the first time the app starts.

Why: the database file is not uploaded to GitHub, so a fresh deployment would have no
users and nobody could sign in. This builds the same synthetic demo data as demo.py.
"""
import contextlib
import io
import os

from vitanova.db import connect


def _has_users(path):
    if not os.path.exists(path):
        return False
    con = connect(path)
    try:
        return con.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0
    finally:
        con.close()


def seed_if_empty(path):
    """Returns True if demo data was created."""
    if _has_users(path):
        return False
    import demo
    with contextlib.redirect_stdout(io.StringIO()):   # keep the demo's printing out of the app
        demo.main(path)
    return True
