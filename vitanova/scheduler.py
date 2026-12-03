"""Independent monitoring service: python -m vitanova.scheduler --db vitanova.db"""
import argparse, time
from datetime import date, datetime, timedelta
from . import orchestrator, tools
from .db import connect, tx, one, rows, audit, now

def tick(con, as_of=None, ack_hours=1):
    """Safe to repeat: run keys and task keys prevent duplicates."""
    as_of = as_of or date.today().isoformat()
    summary = {"checked": 0, "failed": 0, "overdue_followups": 0, "unacknowledged": 0}
    # Resume anything interrupted or failed earlier.
    for e in rows(con, "SELECT id FROM executions WHERE status IN ('running','failed') AND next_node IS NOT NULL"):
        orchestrator.run(con, e["id"])
    for p in rows(con, "SELECT patient_id FROM patients"):
        try:
            e = orchestrator.start(con, p["patient_id"], "scheduled", as_of, run_key=f"sched:{p['patient_id']}:{as_of}")
            summary["checked"] += 1
            summary["failed"] += e["status"] == "failed"
        except Exception as exc:
            summary["failed"] += 1
            with tx(con):
                audit(con, "scheduler", "check_failed", p["patient_id"], str(exc))
    for t in rows(con, "SELECT * FROM tasks WHERE status='open' AND kind!='overdue' AND due < ?", as_of):
        _, new = tools.create_task(con, f"overdue:{t['id']}", t["patient_id"], "overdue",
                                   f"Task {t['id']} ({t['kind']}) was due {t['due']}", as_of)
        summary["overdue_followups"] += new
    cutoff = (datetime.now() - timedelta(hours=ack_hours)).isoformat(timespec="seconds")
    for c in rows(con, "SELECT * FROM escalations WHERE status='open' AND raised_at <= ?", cutoff):
        _, new = tools.create_task(con, f"unack:{c['id']}", c["patient_id"], "unacknowledged_urgent",
                                   f"Escalation {c['id']} has not been acknowledged", as_of)
        summary["unacknowledged"] += new
    return summary

def beat(con, interval, result):
    nxt = (datetime.now() + timedelta(seconds=interval)).isoformat(timespec="seconds")
    with tx(con):
        con.execute("INSERT OR REPLACE INTO heartbeat VALUES(1,?,?,?)", (now(), nxt, result))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="vitanova.db")
    ap.add_argument("--interval", type=int, default=900)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    con = connect(a.db)
    while True:
        try:
            result = str(tick(con))
        except Exception as exc:
            result = f"FAILED: {exc}"
        print(now(), result, flush=True)
        try:
            beat(con, a.interval, result)
        except Exception as exc:
            print("heartbeat not saved:", exc, flush=True)
        if a.once:
            break
        time.sleep(a.interval)

if __name__ == "__main__":
    main()
