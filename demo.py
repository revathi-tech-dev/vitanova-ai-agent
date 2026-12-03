"""Six guided scenarios on synthetic data: python demo.py"""
import os, sqlite3
from vitanova import auth, orchestrator, scheduler, tools
from vitanova.db import connect, rows, one

TARGETS = {"systolic_max": 140, "diastolic_max": 90, "glucose_max": 140, "pulse_min": 55, "pulse_max": 100}

def setup(path, password="Demo-pass-123"):
    con = connect(path)
    for name, role in (("admin", "admin"), ("drrao", "doctor"), ("nurse", "nurse"), ("asha", "asha")):
        auth.create_user(con, name, password, role)
    admin = {"username": "admin"}
    for i, name in enumerate(["Asha Demo", "Bala Demo", "Chitra Demo", "Dev Demo", "Esha Demo", "Farid Demo"], 1):
        tools.set_patient(con, admin, f"PHT-100{i}", name, 50 + i, "Hypertension", TARGETS, 1, "2026-11-28")
    return con

def reading(day, sys=124, dia=80, pulse=74, glu=110, symptoms=""):
    return {"date": day, "systolic": sys, "diastolic": dia, "pulse": pulse, "glucose": glu, "symptoms": symptoms}

def main(path="demo.db"):
    if os.path.exists(path):
        os.remove(path)
    con = setup(path)
    nurse = {"username": "nurse"}
    def send(pid, r):
        return orchestrator.submit_reading(con, nurse, pid, r, as_of=r["date"])
    def show(title, e):
        print(f"\n== {title} ==  execution {e['id']}: {e['status']}")
        for s in rows(con, "SELECT node,ok,detail FROM steps WHERE execution_id=?", e["id"]):
            print(f"  {'ok ' if s['ok'] else 'ERR'} {s['node']:9} {s['detail']}")
    show("1 Normal reading", send("PHT-1001", reading("2026-12-03")))
    for day, sys in zip(("2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02"), (128, 134, 142, 146)):
        send("PHT-1002", reading(day, sys=sys))
    show("2 Multi-day trend", send("PHT-1002", reading("2026-12-03", sys=152)))
    send("PHT-1003", reading("2026-11-28"))
    scheduler.tick(con, "2026-12-03")
    show("3 Missed submissions", one(con, "SELECT * FROM executions WHERE run_key='sched:PHT-1003:2026-12-03'"))
    show("4 Urgent condition", send("PHT-1004", reading("2026-12-03", sys=192, symptoms="Chest pain")))
    show("5 Missing information", send("PHT-1005", reading("2026-12-03", glu="")))
    show("6a Database failure", _db_failure(con, send))
    m = one(con, "SELECT * FROM messages WHERE status='pending_approval'")
    def broken(pid, body):
        raise ConnectionError("provider unreachable (simulated)")
    print("\n== 6b Communication failure ==  message status:", tools.decide_message(con, m["id"], nurse, True, broken))

def _db_failure(con, send):
    real = orchestrator.NODES["store"]
    def locked(c, s):
        raise sqlite3.OperationalError("database is locked (simulated)")
    orchestrator.NODES["store"] = locked
    try:
        return send("PHT-1006", reading("2026-12-03"))
    finally:
        orchestrator.NODES["store"] = real

if __name__ == "__main__":
    main()
