"""Load the existing vitals.csv and targets.csv. Rows go through the agent workflow."""
import csv
from datetime import date
from . import orchestrator, tools

def _col(row, *words):
    for k, v in row.items():
        if all(w in k.lower() for w in words):
            return v
    return None

def _num(v):
    return float(v) if v not in (None, "") else None

def import_csv(con, admin, vitals_path, targets_path, every_days=1):
    with open(vitals_path, newline="", encoding="utf-8-sig") as f:
        vitals = sorted(csv.DictReader(f), key=lambda r: r["date"])
    with open(targets_path, newline="", encoding="utf-8-sig") as f:
        targets = {r["patient_id"]: r for r in csv.DictReader(f)}
    people = {}
    for r in vitals:
        people.setdefault(r["patient_id"], r)
    for pid, r in people.items():
        if tools.get_patient(con, pid):
            continue
        t = targets.get(pid, {})
        tools.set_patient(con, admin, pid, r["name"], r.get("age"), r.get("conditions", ""), {
            "systolic_max": _num(_col(t, "sys")), "diastolic_max": _num(_col(t, "dia")),
            "glucose_max": _num(_col(t, "gluc", "max") or _col(t, "gluc")),
            "pulse_min": _num(_col(t, "pulse", "min")), "pulse_max": _num(_col(t, "pulse", "max")),
        }, every_days, r["date"][:10])
    out = {}
    for r in vitals:
        reading = {"date": r["date"], "systolic": _col(r, "sys"), "diastolic": _col(r, "dia"),
                   "pulse": _col(r, "pulse"), "glucose": _col(r, "gluc"), "symptoms": r.get("symptoms")}
        e = orchestrator.submit_reading(con, admin, r["patient_id"], reading, as_of=r["date"][:10])
        out[e["status"]] = out.get(e["status"], 0) + 1
    return out
