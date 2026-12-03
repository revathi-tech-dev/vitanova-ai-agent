import sqlite3
import pytest
import demo
from vitanova import assistant, auth, clinical, importer, orchestrator, scheduler, tools
from vitanova.db import connect, one, rows

NURSE, DOC, ADMIN, ASHA = ({"username": u} for u in ("nurse", "drrao", "admin", "asha"))
P = "PHT-1001"

@pytest.fixture
def con(tmp_path):
    return demo.setup(str(tmp_path / "t.db"))

def send(con, pid=P, day="2026-12-03", **kw):
    return orchestrator.submit_reading(con, NURSE, pid, demo.reading(day, **kw), as_of=day)

def count(con, table, where="1=1"):
    return con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]

def test_normal_reading_is_green(con):
    assert send(con)["status"] == "completed"
    assert one(con, "SELECT * FROM assessments")["classification"] == "Green"
    assert count(con, "tasks") == 0

@pytest.mark.parametrize("kw,expected", [({"sys": 150}, "Amber"), ({"sys": 180}, "Red"),
                                         ({"glu": ""}, "Incomplete data"), ({"glu": 65}, "Red")])
def test_classification(con, kw, expected):
    send(con, **kw)
    assert one(con, "SELECT * FROM assessments")["classification"] == expected

def test_patient_specific_targets(con):
    tools.set_patient(con, ADMIN, P, "X", 60, "", {**demo.TARGETS, "systolic_max": 160}, 1, "2026-11-28")
    send(con, sys=150)
    assert one(con, "SELECT * FROM assessments")["classification"] == "Green"

def test_urgent_value_beats_missing_value(con):
    send(con, sys=200, glu="")
    assert count(con, "escalations") == 1

def test_invalid_reading_not_stored(con):
    assert send(con, sys=999)["status"] == "rejected"
    assert count(con, "readings") == 0 and count(con, "tasks", "kind='data_review'") == 1

def test_duplicates_create_nothing_new(con):
    send(con, sys=190)
    assert send(con, sys=190)["status"] == "duplicate"
    scheduler.tick(con, "2026-12-03", ack_hours=999)
    assert count(con, "escalations") == 1 and count(con, "tasks", "kind='urgent_contact'") == 1

def test_conflicting_urgent_reading_still_escalates(con):
    send(con)
    assert send(con, sys=195)["status"] == "rejected"
    assert count(con, "escalations") == 1

def test_trends():
    hist = [{"date": f"2026-12-0{i}", "systolic": 120 + 7 * i, "diastolic": 80, "pulse": 70, "glucose": 100} for i in range(1, 6)]
    kinds = {t["kind"] for t in clinical.trends(hist, demo.TARGETS, "2026-12-05")}
    assert {"rising", "repeated"} <= kinds

def test_adherence_uses_schedule():
    weekly = {"every_days": 7, "start_date": "2026-11-05"}
    a = clinical.adherence(weekly, ["2026-11-05", "2026-11-12"], "2026-12-03")
    assert (a["expected"], a["completed"], a["consecutive_missed"]) == (4, 2, 2)

def test_scheduler_reminder_once(con):
    scheduler.tick(con, "2026-12-03")
    n = count(con, "tasks", "kind='reminder'")
    scheduler.tick(con, "2026-12-03")
    assert n == 6 and count(con, "tasks", "kind='reminder'") == 6

def test_repeat_tick_reports_no_failures(con):
    scheduler.tick(con, "2026-12-03")
    assert scheduler.tick(con, "2026-12-03")["failed"] == 0

def test_overdue_and_unacknowledged(con):
    send(con, sys=190)
    s = scheduler.tick(con, "2026-12-05", ack_hours=0)
    assert s["unacknowledged"] == 1 and s["overdue_followups"] >= 1

def test_failure_is_recorded_then_resumed_after_restart(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    con = demo.setup(path)
    real = orchestrator.NODES["trends"]
    def boom(c, s):
        raise sqlite3.OperationalError("locked")
    monkeypatch.setitem(orchestrator.NODES, "trends", boom)
    e = send(con, sys=190)
    assert e["status"] == "failed" and count(con, "steps", "node='trends' AND ok=0") == 3
    assert count(con, "escalations") == 1          # urgent path finished before the failure
    con.close()
    monkeypatch.setitem(orchestrator.NODES, "trends", real)
    con = connect(path)
    assert orchestrator.run(con, e["id"])["status"] == "awaiting_approval"
    assert count(con, "readings") == 1 and count(con, "escalations") == 1

def test_failed_node_rolls_back(con, monkeypatch):
    real = orchestrator.NODES["plan"]
    def half(c, s):
        real(c, s)
        raise ValueError("crash after writing")
    monkeypatch.setitem(orchestrator.NODES, "plan", half)
    assert send(con, sys=150)["status"] == "failed"
    assert count(con, "tasks") == 0

def test_unknown_patient_fails_loudly(con):
    assert send(con, pid="NOPE")["status"] == "failed"

def test_doctor_permissions(con):
    send(con, sys=190)
    for user in (NURSE, ADMIN, {"username": "nurse", "role": "doctor"}):
        with pytest.raises(PermissionError):
            tools.acknowledge_escalation(con, 1, user)
    with pytest.raises(ValueError):
        tools.resolve_escalation(con, 1, DOC, "note")   # must acknowledge first
    tools.acknowledge_escalation(con, 1, DOC)
    tools.resolve_escalation(con, 1, DOC, "Called patient")
    assert one(con, "SELECT * FROM escalations")["status"] == "resolved"

def test_approval_resumes_and_never_fakes_delivery(con):
    e = send(con, sys=150)
    assert e["status"] == "awaiting_approval"
    with pytest.raises(PermissionError):
        tools.decide_message(con, 1, ASHA, True)
    assert tools.decide_message(con, 1, NURSE, True) == "approved_not_sent"
    assert one(con, "SELECT * FROM executions")["status"] == "completed"

def test_send_failure(con):
    send(con, sys=150)
    def broken(*a):
        raise ConnectionError("down")
    assert tools.decide_message(con, 1, NURSE, True, broken) == "failed"

def test_passwords(con):
    assert "Demo-pass-123" not in str(rows(con, "SELECT * FROM users"))
    assert auth.login(con, "nurse", "Demo-pass-123")["role"] == "nurse"
    for _ in range(5):
        assert auth.login(con, "nurse", "wrong") is None
    assert auth.login(con, "nurse", "Demo-pass-123") is None   # locked

def test_assistant_cites_records(con):
    send(con, sys=190)
    assert "[assessment 1]" in assistant.ask(con, NURSE, f"Why was {P} flagged?")
    assert "[escalation 1]" in assistant.ask(con, NURSE, "show urgent escalations")
    with pytest.raises(PermissionError):
        assistant.ask(con, None, "urgent")

def test_csv_import(con, tmp_path):
    v, t = tmp_path / "v.csv", tmp_path / "t.csv"
    v.write_text("patient_id,name,age,date,systolic,diastolic,pulse,fasting_glucose,conditions,symptoms\n"
                 "9,Zed,60,2026-12-01,150,85,70,100,HTN,\n")
    t.write_text("patient_id,systolic_max,diastolic_max,glucose_max\n9,140,90,130\n")
    assert importer.import_csv(con, ADMIN, v, t) == {"awaiting_approval": 1}

def test_demo_runs(tmp_path, capsys):
    demo.main(str(tmp_path / "d.db"))
    out = capsys.readouterr().out
    assert "database is locked" in out and "message status: failed" in out
