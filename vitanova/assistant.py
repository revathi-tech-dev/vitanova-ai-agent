"""Rule-based staff assistant. Answers only from database records and cites their IDs."""
import re
from .db import rows, one
from .auth import require

def latest(con):
    return rows(con, "SELECT a.*, p.name FROM assessments a JOIN patients p USING(patient_id) "
                     "WHERE a.id IN (SELECT MAX(id) FROM assessments GROUP BY patient_id)")

def ask(con, user, question):
    require(con, user, "submit_reading")   # any signed-in staff role
    q = question.lower()
    ids = [p for p in rows(con, "SELECT * FROM patients") if re.search(rf"(?<![\w-]){re.escape(p['patient_id'].lower())}(?![\w-])", q)]
    if ids:
        pid = ids[0]["patient_id"]
        a = one(con, "SELECT * FROM assessments WHERE patient_id=? ORDER BY id DESC", pid)
        if not a:
            return f"No assessment is recorded for {pid}."
        return f"{pid}: {a['explanation']}. Next: {a['next_workflow']}. [assessment {a['id']}]"
    if "escalation" in q or "urgent" in q:
        found = [f"{c['patient_id']}: {c['detail']} ({c['status']}) [escalation {c['id']}]"
                 for c in rows(con, "SELECT * FROM escalations WHERE status!='resolved'")]
    elif "miss" in q:
        found = [f"{a['patient_id']} {a['name']}: {a['explanation']} [assessment {a['id']}]"
                 for a in latest(con) if a["classification"] == "Missed check-in"]
    elif "trend" in q:
        found = [f"{a['patient_id']} {a['name']}: {a['trends']} [assessment {a['id']}]"
                 for a in latest(con) if a["trends"] != "[]"]
    elif "task" in q or "overdue" in q:
        kind = "='overdue'" if "overdue" in q else "!=''"
        found = [f"{t['patient_id']}: {t['kind']}, {t['detail']} [task {t['id']}]"
                 for t in rows(con, f"SELECT * FROM tasks WHERE status='open' AND kind{kind}")]
    else:
        return "I can answer about: a patient ID, urgent escalations, missed readings, trends, open or overdue tasks."
    return "\n".join(found) or "No matching records."
