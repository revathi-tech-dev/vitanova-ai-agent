"""Executable tools. The only code that changes clinical workflow records."""
import json, sqlite3
from .db import tx, one, rows, audit, now
from .auth import require

def get_patient(con, pid):
    return one(con, "SELECT * FROM patients WHERE patient_id=?", pid)

def get_targets(con, pid):
    return one(con, "SELECT * FROM targets WHERE patient_id=?", pid)

def get_history(con, pid):
    return rows(con, "SELECT * FROM readings WHERE patient_id=? ORDER BY date", pid)

def create_task(con, key, pid, kind, detail, due=None):
    """Idempotent: the same key never creates a second task."""
    with tx(con):
        cur = con.execute("INSERT OR IGNORE INTO tasks(dedupe_key,patient_id,kind,detail,due,created_at)"
                          " VALUES(?,?,?,?,?,?)", (key, pid, kind, detail, due, now()))
        task = one(con, "SELECT * FROM tasks WHERE dedupe_key=?", key)
        if cur.rowcount:
            audit(con, "agent", "task_created", task["id"], f"{kind} for {pid}")
    return task["id"], bool(cur.rowcount)

def draft_message(con, task_id, pid, category):
    """Fixed templates with no treatment advice."""
    name = get_patient(con, pid)["name"]
    body = {
        "reminder": f"Hello {name}, we have not received your expected health reading. Please share it when you can.",
        "followup": f"Hello {name}, our care team would like to check in about your recent readings. Please reply with a good time to talk.",
        "incomplete": f"Hello {name}, part of your latest reading is missing. Please send the full reading again.",
        "urgent": f"Hello {name}, your care team needs to contact you promptly. If you feel very unwell, please call emergency services now.",
    }[category]
    with tx(con):
        con.execute("INSERT OR IGNORE INTO messages(task_id,patient_id,body,created_at) VALUES(?,?,?,?)",
                    (task_id, pid, body, now()))

def create_escalation(con, pid, hits, detail):
    """One unresolved case per patient. Later triggers are appended to its audit trail."""
    with tx(con):
        open_case = one(con, "SELECT * FROM escalations WHERE patient_id=? AND status!='resolved'", pid)
        if open_case:
            audit(con, "agent", "escalation_retriggered", open_case["id"], detail)
            return open_case["id"], False
        cur = con.execute("INSERT INTO escalations(patient_id,rules,detail,raised_at) VALUES(?,?,?,?)",
                          (pid, json.dumps(hits), detail, now()))
        audit(con, "agent", "escalation_opened", cur.lastrowid, detail)
    return cur.lastrowid, True

def acknowledge_escalation(con, case_id, user):
    u = require(con, user, "acknowledge")
    with tx(con):
        cur = con.execute("UPDATE escalations SET status='acknowledged', acknowledged_by=?, acknowledged_at=?"
                          " WHERE id=? AND status='open'", (u["username"], now(), case_id))
        if not cur.rowcount:
            raise ValueError("Only an open case can be acknowledged")
        audit(con, u["username"], "escalation_acknowledged", case_id)

def resolve_escalation(con, case_id, user, notes):
    u = require(con, user, "resolve")
    if not notes.strip():
        raise ValueError("A resolution note is required")
    with tx(con):
        cur = con.execute("UPDATE escalations SET status='resolved', resolved_by=?, resolved_at=?, notes=?"
                          " WHERE id=? AND status='acknowledged'", (u["username"], now(), notes.strip(), case_id))
        if not cur.rowcount:
            raise ValueError("Only an acknowledged case can be resolved")
        audit(con, u["username"], "escalation_resolved", case_id, notes)

def _settle_execution(con, task_id):
    """Close executions that were waiting on this task's approval."""
    for e in rows(con, "SELECT id, state FROM executions WHERE status='awaiting_approval'"):
        ids = json.loads(e["state"]).get("approval_tasks", [])
        if task_id in ids:
            marks = ",".join("?" * len(ids))
            left = con.execute(f"SELECT COUNT(*) FROM messages WHERE task_id IN ({marks})"
                               " AND status='pending_approval'", ids).fetchone()[0]
            if not left:
                con.execute("UPDATE executions SET status='completed', updated_at=? WHERE id=?", (now(), e["id"]))

def decide_message(con, message_id, user, approve, sender=None):
    """Human approval. Without a sender nothing is claimed as sent."""
    u = require(con, user, "approve_message")
    with tx(con):
        m = one(con, "SELECT * FROM messages WHERE id=?", message_id)
        if not m or m["status"] not in ("pending_approval", "failed"):
            raise ValueError("This message is not waiting for a decision")
        status = "approved_not_sent" if approve else "rejected"
        con.execute("UPDATE messages SET status=?, approved_by=?, note=NULL WHERE id=?",
                    (status, u["username"], message_id))
        audit(con, u["username"], "message_approved" if approve else "message_rejected", message_id)
        _settle_execution(con, m["task_id"])
    if approve and sender:
        try:
            sender(m["patient_id"], m["body"])
            status, note = "handed_to_provider", "Delivery is not confirmed"
        except Exception as exc:
            status, note = "failed", str(exc)
        with tx(con):
            con.execute("UPDATE messages SET status=?, note=? WHERE id=?", (status, note, message_id))
            audit(con, u["username"], "send_" + status, message_id, note)
    return status

def complete_task(con, task_id, user, outcome):
    u = require(con, user, "complete_task")
    if not outcome.strip():
        raise ValueError("Record what happened")
    with tx(con):
        cur = con.execute("UPDATE tasks SET status='done', outcome=? WHERE id=? AND status='open'",
                          (outcome.strip(), task_id))
        if not cur.rowcount:
            raise ValueError("Task is not open")
        audit(con, u["username"], "task_completed", task_id, outcome)

def set_patient(con, user, pid, name, age, conditions, targets, every_days, start_date):
    """Register or reconfigure a patient. Old and new targets are kept in the audit log."""
    u = require(con, user, "configure")
    keys = ("systolic_max", "diastolic_max", "glucose_max", "pulse_min", "pulse_max")
    with tx(con):
        old = {"targets": get_targets(con, pid),
               "schedule": one(con, "SELECT * FROM schedules WHERE patient_id=?", pid)}
        con.execute("INSERT INTO patients VALUES(?,?,?,?) ON CONFLICT(patient_id) DO UPDATE SET "
                    "name=excluded.name, age=excluded.age, conditions=excluded.conditions", (pid, name, age, conditions))
        con.execute("INSERT OR REPLACE INTO targets VALUES(?,?,?,?,?,?)", (pid, *[targets.get(k) for k in keys]))
        con.execute("INSERT OR REPLACE INTO schedules VALUES(?,?,?)", (pid, every_days, start_date))
        audit(con, u["username"], "patient_configured", pid,
              {"old": old, "new": {"targets": targets, "every_days": every_days, "start": start_date}})
