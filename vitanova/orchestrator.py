"""Persistent state machine. Each node's writes and its checkpoint commit together,
so a crash or retry resumes at the failed node without repeating finished ones."""
import json, sqlite3, time
from datetime import date
from . import clinical, tools
from .db import tx, one, rows, audit, now
from .auth import require

def n_load(con, s):
    if not tools.get_patient(con, s["patient_id"]):
        raise ValueError(f"Unknown patient {s['patient_id']}")
    s["targets"] = tools.get_targets(con, s["patient_id"])
    return ("validate" if s.get("incoming") is not None else "history"), "patient and targets retrieved"

def n_validate(con, s):
    clean, missing, invalid = clinical.validate(s["incoming"])
    if invalid:
        s["invalid"] = invalid
        return "reject", "; ".join(invalid)
    s["reading"] = clean
    return "store", "valid" if not missing else "missing: " + ", ".join(missing)

def n_reject(con, s):
    key = f"invalid:{s['patient_id']}:{json.dumps(s['incoming'], sort_keys=True, default=str)}"
    tid, _ = tools.create_task(con, key, s["patient_id"], "data_review", "Rejected reading: " + "; ".join(s["invalid"]))
    s["result"] = "rejected"
    s.setdefault("actions", []).append(f"task {tid}: data review")
    return None, "reading rejected, nothing stored as a measurement"

def n_store(con, s):
    r, pid = s["reading"], s["patient_id"]
    old = one(con, "SELECT * FROM readings WHERE patient_id=? AND date=?", pid, r["date"])
    if old:
        if any(old[f] != r[f] for f in clinical.FIELDS) or old["symptoms"] != r["symptoms"]:
            s["invalid"] = [f"a different reading already exists for {r['date']}"]
            s["incoming"] = r
            # A conflicting reading must still be screened for urgent values.
            level, hits = clinical.classify(r, s["targets"])
            if level == "Red":
                tools.create_escalation(con, pid, hits, f"Conflicting reading on {r['date']}: " + "; ".join(h[1] for h in hits))
            return "reject", "conflicting duplicate"
        s["result"] = "duplicate"
        return None, "identical reading already stored"
    con.execute("INSERT INTO readings(patient_id,date,systolic,diastolic,pulse,glucose,symptoms) VALUES(?,?,?,?,?,?,?)",
                (pid, r["date"], r["systolic"], r["diastolic"], r["pulse"], r["glucose"], r["symptoms"]))
    return "history", "reading stored"

def n_history(con, s):
    history = tools.get_history(con, s["patient_id"])
    sched = one(con, "SELECT * FROM schedules WHERE patient_id=?", s["patient_id"])
    s["adherence"] = clinical.adherence(sched, [r["date"] for r in history], s["as_of"]) if sched else None
    latest = [r for r in history if r["date"] <= s["as_of"]]
    s["latest"] = s.get("reading") or (latest[-1] if latest else None)
    return "classify", f"{len(history)} readings retrieved"

def n_classify(con, s):
    a = s["adherence"]
    level, hits = clinical.classify(s["latest"], s["targets"]) if s["latest"] else ("Pending review", [("D03", "no readings yet")])
    # A scheduled check with an overdue patient is a missed check-in, unless the last reading was urgent.
    if s.get("incoming") is None and level != "Red" and a and a["consecutive_missed"]:
        level, hits = "Missed check-in", [("M01", f"{a['consecutive_missed']} expected submission(s) missed in a row")]
    s["classification"], s["hits"] = level, hits
    return ("escalate" if level == "Red" else "trends"), f"{level}: " + "; ".join(h[1] for h in hits)

def n_escalate(con, s):
    """Runs straight after classification: urgent action waits for nothing else."""
    detail = f"Reading {s['latest']['date']}: " + "; ".join(h[1] for h in s["hits"])
    if s.get("incoming") is None and one(con, "SELECT 1 FROM escalations WHERE patient_id=? AND detail=?", s["patient_id"], detail):
        return "trends", "this reading was already escalated"
    cid, new = tools.create_escalation(con, s["patient_id"], s["hits"], detail)
    s.setdefault("actions", []).append(f"escalation {cid} {'opened' if new else 'already open'}")
    return "trends", s["actions"][-1]

def n_trends(con, s):
    history = tools.get_history(con, s["patient_id"])
    day = s["latest"]["date"] if s["latest"] else s["as_of"]
    s["trends"] = clinical.trends(history, s["targets"], day)
    return "plan", "; ".join(t["text"] for t in s["trends"]) or "no trend rules triggered"

def n_plan(con, s):
    pid, level, a = s["patient_id"], s["classification"], s["adherence"]
    day = s["latest"]["date"] if s["latest"] else s["as_of"]
    why = "; ".join(h[1] for h in s["hits"])
    concerning = [t for t in s["trends"] if t["kind"] in ("rising", "repeated", "sudden", "variability")]
    plan = []  # (key, kind, detail, message category)
    if level == "Red":
        plan.append((f"urgent:{pid}:{day}", "urgent_contact", why, "urgent"))
    elif level == "Amber":
        plan.append((f"amber:{pid}:{day}", "amber_review", why, "followup"))
    elif level == "Incomplete data":
        plan.append((f"incomplete:{pid}:{day}", "incomplete_data", why, "incomplete"))
    elif level == "Missed check-in":
        plan.append((f"reminder:{pid}:{a['last_missed']}", "reminder", why, "reminder"))
    elif level == "Pending review":
        plan.append((f"pending:{pid}:{day}", "staff_review", why, None))
    if concerning and level in ("Green", "Amber"):
        plan.append((f"trend:{pid}:{day}", "trend_review", "; ".join(t["text"] for t in concerning), None))
    if level == "Red" and s.get("incoming") is None and a and a["consecutive_missed"]:
        plan.append((f"reminder:{pid}:{a['last_missed']}", "reminder", "expected readings missed", "reminder"))
    approvals = []
    for key, kind, detail, message in plan:
        tid, new = tools.create_task(con, key, pid, kind, detail, s["as_of"])
        if message:
            tools.draft_message(con, tid, pid, message)
            if one(con, "SELECT 1 FROM messages WHERE task_id=? AND status='pending_approval'", tid):
                approvals.append(tid)
        s.setdefault("actions", []).append(f"task {tid} ({kind}) {'created' if new else 'already existed'}")
    s["approval_tasks"] = approvals
    return "record", f"{len(plan)} task(s) planned, {len(approvals)} awaiting human approval"

def n_record(con, s):
    next_flow = {"Red": "doctor escalation", "Amber": "clinical review", "Incomplete data": "collect missing data",
                 "Missed check-in": "reminder", "Pending review": "staff review", "Green": "routine monitoring"}
    explanation = f"{s['classification']} because " + "; ".join(f"[{i}] {t}" for i, t in s["hits"])
    con.execute("INSERT INTO assessments(execution_id,patient_id,classification,rules,measurements,targets,"
                "explanation,trends,adherence,next_workflow,at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (s["execution_id"], s["patient_id"], s["classification"], json.dumps(s["hits"]),
                 json.dumps(s["latest"]), json.dumps(s["targets"]), explanation, json.dumps(s["trends"]),
                 json.dumps(s["adherence"]), next_flow[s["classification"]], now()))
    s["result"] = "assessed"
    return None, explanation

NODES = {"load": n_load, "validate": n_validate, "reject": n_reject, "store": n_store, "history": n_history,
         "classify": n_classify, "escalate": n_escalate, "trends": n_trends, "plan": n_plan, "record": n_record}
TRANSIENT = (sqlite3.OperationalError, ConnectionError, TimeoutError)

def engine():
    """'langgraph' when the package is installed, otherwise the built-in loop."""
    import importlib.util
    return "langgraph" if importlib.util.find_spec("langgraph") else "builtin"

def run(con, execution_id, retries=3, delay=0.05):
    """Run or resume an execution from its last checkpoint (LangGraph if available)."""
    if engine() == "langgraph":
        from . import graph
        return graph.run(con, execution_id, retries, delay)
    return run_loop(con, execution_id, retries, delay)

def run_loop(con, execution_id, retries=3, delay=0.05):
    """Built-in fallback: run or resume an execution from its last checkpoint."""
    while True:
        e = one(con, "SELECT * FROM executions WHERE id=?", execution_id)
        if not e["next_node"]:
            return e
        node = e["next_node"]
        for attempt in range(1, retries + 1):
            try:
                with tx(con):
                    fresh = one(con, "SELECT * FROM executions WHERE id=?", execution_id)
                    if fresh["next_node"] != node:      # another worker already advanced it
                        break
                    state = json.loads(fresh["state"])
                    nxt, detail = NODES[node](con, state)
                    status = "running" if nxt else ("awaiting_approval" if state.get("approval_tasks") else
                                                    state.get("result", "completed"))
                    con.execute("INSERT INTO steps(execution_id,node,attempt,ok,detail,at) VALUES(?,?,?,1,?,?)",
                                (execution_id, node, attempt, detail, now()))
                    con.execute("UPDATE executions SET state=?, next_node=?, status=?, error=NULL, updated_at=? WHERE id=?",
                                (json.dumps(state), nxt, "completed" if status == "assessed" else status, now(), execution_id))
                break
            except Exception as exc:
                with tx(con):
                    con.execute("INSERT INTO steps(execution_id,node,attempt,ok,detail,at) VALUES(?,?,?,0,?,?)",
                                (execution_id, node, attempt, f"{type(exc).__name__}: {exc}", now()))
                    if attempt == retries or not isinstance(exc, TRANSIENT):
                        con.execute("UPDATE executions SET status='failed', error=?, updated_at=? WHERE id=?",
                                    (f"{node}: {exc}", now(), execution_id))
                        audit(con, "agent", "execution_failed", execution_id, f"{node}: {exc}")
                        return one(con, "SELECT * FROM executions WHERE id=?", execution_id)
                time.sleep(delay * attempt)

def start(con, patient_id, trigger, as_of, incoming=None, run_key=None):
    state = {"patient_id": patient_id, "as_of": as_of, "incoming": incoming}
    with tx(con):
        old = one(con, "SELECT id FROM executions WHERE run_key=?", run_key) if run_key else None
        if not old:
            cur = con.execute("INSERT INTO executions(run_key,trigger,patient_id,status,next_node,state,started_at,updated_at)"
                              " VALUES(?,?,?,'running','load','{}',?,?)", (run_key, trigger, patient_id, now(), now()))
            state["execution_id"] = cur.lastrowid
            con.execute("UPDATE executions SET state=? WHERE id=?", (json.dumps(state, default=str), cur.lastrowid))
    return run(con, old["id"] if old else state["execution_id"])

def submit_reading(con, user, patient_id, reading, as_of=None):
    require(con, user, "submit_reading")
    return start(con, patient_id, f"submission by {user['username']}", as_of or date.today().isoformat(), reading)
