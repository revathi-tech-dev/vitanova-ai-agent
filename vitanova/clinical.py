"""Deterministic validation, rules, trends and adherence. Pure functions, no database.
ALL THRESHOLDS ARE ILLUSTRATIVE PLACEHOLDERS AND NEED CLINICIAN REVIEW."""
from datetime import date, timedelta
from statistics import mean, pstdev

FIELDS = ("systolic", "diastolic", "pulse", "glucose")
PLAUSIBLE = {"systolic": (50, 300), "diastolic": (30, 200), "pulse": (20, 250), "glucose": (20, 900)}
URGENT = [  # rule id, field, operator, threshold
    ("R01", "systolic", ">=", 180), ("R02", "diastolic", ">=", 120),
    ("R03", "glucose", ">=", 300), ("R04", "glucose", "<", 70),
    ("R05", "pulse", ">", 130), ("R06", "pulse", "<", 45),
]
URGENT_SYMPTOMS = ("chest pain", "shortness of breath", "fainting", "confusion", "weakness on one side")
TARGET_RULES = [
    ("A01", "systolic", ">", "systolic_max"), ("A02", "diastolic", ">", "diastolic_max"),
    ("A03", "glucose", ">", "glucose_max"), ("A04", "pulse", ">", "pulse_max"),
    ("A05", "pulse", "<", "pulse_min"),
]
SUDDEN = {"systolic": 25, "diastolic": 15, "pulse": 25, "glucose": 60}
RISE = {"systolic": 8, "diastolic": 5, "pulse": 8, "glucose": 20}
OPS = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b}

def validate(reading):
    """Return (clean, missing, invalid). Blank is missing, never normal."""
    clean, missing, invalid = {}, [], []
    for f in FIELDS:
        raw = reading.get(f)
        if raw is None or str(raw).strip().lower() in ("", "nan", "none"):
            clean[f] = None
            missing.append(f)
            continue
        try:
            v = float(raw)
        except ValueError:
            invalid.append(f"{f} is not a number: {raw!r}")
            continue
        lo, hi = PLAUSIBLE[f]
        if not lo <= v <= hi:
            invalid.append(f"{f}={v:g} is outside the plausible range {lo}-{hi}")
        clean[f] = v
    if clean.get("systolic") and clean.get("diastolic") and clean["diastolic"] >= clean["systolic"]:
        invalid.append("diastolic must be lower than systolic")
    try:
        clean["date"] = date.fromisoformat(str(reading.get("date"))[:10]).isoformat()
    except ValueError:
        invalid.append(f"date is missing or invalid: {reading.get('date')!r}")
    s = reading.get("symptoms")
    clean["symptoms"] = "" if s is None or str(s).lower() == "nan" else str(s)
    return clean, missing, invalid

def classify(reading, targets):
    """Urgent rules run first, so a partly blank reading can still be Red."""
    hits = []
    for rid, f, op, limit in URGENT:
        v = reading.get(f)
        if v is not None and OPS[op](v, limit):
            hits.append((rid, f"{f} {v:g} {op} {limit}"))
    text = (reading.get("symptoms") or "").lower()
    hits += [("S01", f"urgent symptom: {s}") for s in URGENT_SYMPTOMS if s in text]
    if hits:
        return "Red", hits
    missing = [f for f in FIELDS if reading.get(f) is None]
    if missing:
        return "Incomplete data", [("D01", "missing: " + ", ".join(missing))]
    if not targets or any(targets.get(k) is None for k in ("systolic_max", "diastolic_max", "glucose_max")):
        return "Pending review", [("D02", "personal targets are missing")]
    for rid, f, op, key in TARGET_RULES:
        limit = targets.get(key)
        if limit is not None and OPS[op](reading[f], limit):
            hits.append((rid, f"{f} {reading[f]:g} {op} personal limit {limit:g}"))
    return ("Amber", hits) if hits else ("Green", [("G01", "all values within personal targets")])

def slope(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    mx, my = mean(xs), mean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in points) / den if den else 0.0

def trends(history, targets, as_of):
    """history: readings oldest first. Returns a list of plain-language findings."""
    as_of = date.fromisoformat(as_of)
    out = []
    for f in FIELDS:
        series = [(date.fromisoformat(r["date"]).toordinal(), r[f]) for r in history
                  if r[f] is not None and r["date"] <= as_of.isoformat()]
        for window in (7, 14, 30, 90):
            pts = [p for p in series if p[0] > as_of.toordinal() - window]
            if len(pts) < 3:
                continue
            change = slope(pts) * (pts[-1][0] - pts[0][0])
            if abs(change) >= RISE[f]:
                out.append({"field": f, "kind": "rising" if change > 0 else "falling",
                            "text": f"{f} {'rose' if change > 0 else 'fell'} about {abs(change):.0f} "
                                    f"over the {window}-day window ({len(pts)} readings)"})
                break
        vals = [v for _, v in series]
        limit = (targets or {}).get(f"{f}_max")
        last5 = vals[-5:]
        if limit is not None and sum(v > limit for v in last5) >= 3:
            out.append({"field": f, "kind": "repeated",
                        "text": f"{f} above personal limit in {sum(v > limit for v in last5)} of the last {len(last5)} readings"})
        if len(vals) >= 4 and abs(vals[-1] - mean(vals[-4:-1])) >= SUDDEN[f]:
            out.append({"field": f, "kind": "sudden",
                        "text": f"{f} changed suddenly to {vals[-1]:g} from a recent average of {mean(vals[-4:-1]):.0f}"})
        if len(vals) >= 8:
            before, after = pstdev(vals[-8:-4]), pstdev(vals[-4:])
            if after >= RISE[f] and after > 1.5 * before:
                out.append({"field": f, "kind": "variability", "text": f"{f} has become more variable"})
    return out

def adherence(schedule, reading_dates, as_of):
    """A period is missed only once its due date is in the past and nothing arrived in it."""
    step = timedelta(days=schedule["every_days"])
    due = date.fromisoformat(schedule["start_date"])
    as_of = date.fromisoformat(as_of)
    got = sorted(date.fromisoformat(d) for d in reading_dates if d <= as_of.isoformat())
    periods = []
    while due <= as_of:
        done = any(due - step < d <= due for d in got)
        if done or due < as_of:
            periods.append((due, done))
        due += step
    completed = sum(d for _, d in periods)
    streak = 0
    for _, done in reversed(periods):
        if done:
            break
        streak += 1
    # A late submission after the last due date ends the missed streak.
    if streak and got and got[-1] > periods[-1][0]:
        streak = 0
    missed = [d.isoformat() for d, done in periods if not done]
    return {"expected": len(periods), "completed": completed, "missed": len(missed),
            "consecutive_missed": streak, "percent": round(100 * completed / len(periods)) if periods else None,
            "last_missed": missed[-1] if missed else None,
            "last_submission": got[-1].isoformat() if got else None, "next_due": due.isoformat()}
