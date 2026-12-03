"""SQLite persistence. Every multi-step write goes through tx()."""
import json, sqlite3
from contextlib import contextmanager
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
  pw_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','doctor','nurse','asha')),
  failed INTEGER NOT NULL DEFAULT 0, locked_until TEXT);
CREATE TABLE IF NOT EXISTS patients(patient_id TEXT PRIMARY KEY, name TEXT NOT NULL, age INTEGER, conditions TEXT);
CREATE TABLE IF NOT EXISTS targets(patient_id TEXT PRIMARY KEY REFERENCES patients,
  systolic_max REAL, diastolic_max REAL, glucose_max REAL, pulse_min REAL, pulse_max REAL);
CREATE TABLE IF NOT EXISTS schedules(patient_id TEXT PRIMARY KEY REFERENCES patients,
  every_days INTEGER NOT NULL CHECK(every_days>0), start_date TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS readings(id INTEGER PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients,
  date TEXT NOT NULL, systolic REAL, diastolic REAL, pulse REAL, glucose REAL, symptoms TEXT,
  UNIQUE(patient_id,date));
CREATE TABLE IF NOT EXISTS executions(id INTEGER PRIMARY KEY, run_key TEXT UNIQUE, trigger TEXT, patient_id TEXT,
  status TEXT, next_node TEXT, state TEXT, error TEXT, started_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS steps(id INTEGER PRIMARY KEY, execution_id INTEGER, node TEXT, attempt INTEGER,
  ok INTEGER, detail TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS assessments(id INTEGER PRIMARY KEY, execution_id INTEGER, patient_id TEXT,
  classification TEXT, rules TEXT, measurements TEXT, targets TEXT, explanation TEXT, trends TEXT,
  adherence TEXT, next_workflow TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, dedupe_key TEXT UNIQUE NOT NULL, patient_id TEXT,
  kind TEXT, detail TEXT, status TEXT DEFAULT 'open', due TEXT, outcome TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, task_id INTEGER UNIQUE REFERENCES tasks,
  patient_id TEXT, body TEXT, status TEXT DEFAULT 'pending_approval', approved_by TEXT, note TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS escalations(id INTEGER PRIMARY KEY, patient_id TEXT, rules TEXT, detail TEXT,
  status TEXT DEFAULT 'open', raised_at TEXT, acknowledged_by TEXT, acknowledged_at TEXT,
  resolved_by TEXT, resolved_at TEXT, notes TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_case ON escalations(patient_id) WHERE status!='resolved';
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT, action TEXT, subject TEXT, detail TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS heartbeat(id INTEGER PRIMARY KEY CHECK(id=1), last_run TEXT, next_run TEXT, result TEXT);
"""

def now():
    return datetime.now().isoformat(timespec="seconds")

def connect(path="vitanova.db"):
    con = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    return con

@contextmanager
def tx(con):
    if con.in_transaction:          # join the outer transaction
        yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise

def audit(con, actor, action, subject, detail=""):
    if not isinstance(detail, str):
        detail = json.dumps(detail)
    con.execute("INSERT INTO audit(actor,action,subject,detail,at) VALUES(?,?,?,?,?)",
                (actor, action, str(subject), detail, now()))

def rows(con, sql, *args):
    return [dict(r) for r in con.execute(sql, args)]

def one(con, sql, *args):
    r = con.execute(sql, args).fetchone()
    return dict(r) if r else None
