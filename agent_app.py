"""Supervision interface. No clinical logic here: it only reads records, draws charts and calls tools."""
import json
import os
from datetime import date
import altair as alt
import pandas as pd
import streamlit as st
from vitanova import assistant, auth, orchestrator, scheduler, tools
from vitanova.db import connect, rows, one
from seed import seed_if_empty

st.set_page_config(page_title="VitaNova AI", page_icon="🩺", layout="wide")
st.markdown("""<style>
section[data-testid="stSidebar"] {background:#10243A;} section[data-testid="stSidebar"] * {color:#E6F4F1;}
section[data-testid="stSidebar"] button {background:#13A89E;}
.hero {background:linear-gradient(135deg,#10243A,#183B56 60%,#13A89E 140%);padding:22px 28px;border-radius:16px;margin-bottom:18px;}
.hero h1 {color:#fff;margin:0;font-size:1.7rem;} .hero p {color:#B8D4E3;margin:4px 0 0;}
div[data-testid="stMetric"] {background:#F3F8FA;border-left:5px solid #13A89E;padding:10px 14px;border-radius:10px;}
div[data-testid="stMetric"] label, div[data-testid="stMetric"] div {color:#10243A !important;}
</style>""", unsafe_allow_html=True)
DB_PATH = os.environ.get("VITANOVA_DB", "vitanova.db")
seed_if_empty(DB_PATH)   # first start only: creates synthetic demo accounts and patients
con = connect(DB_PATH)

STATUS_ORDER = ["Red", "Amber", "Green", "Incomplete", "Missed", "Other"]
STATUS_COLORS = ["#D64545", "#F2A93B", "#2E9E6B", "#8A94A6", "#7B6CD9", "#B8C0CC"]
DATE_COLUMNS = ("date", "reading_date", "recorded_on", "taken_on", "at")

def hero(title):
    st.markdown(f'<div class="hero"><h1>🩺 VitaNova AI | {title}</h1>'
                '<p>Smarter Monitoring. Earlier Insights. Better Care.</p></div>', unsafe_allow_html=True)

def table(sql, *args):
    data = rows(con, sql, *args)
    if data:
        st.dataframe(pd.DataFrame(data), hide_index=True)
    else:
        st.info("No records.")

def act(fn, *args):
    try:
        fn(*args)
    except (PermissionError, ValueError) as exc:
        st.error(str(exc))
    else:
        st.rerun()

def status_key(value):
    text = str(value).lower()
    for name in ("red", "amber", "green"):
        if name in text:
            return name.title()
    if "incomplete" in text:
        return "Incomplete"
    return "Missed" if "missed" in text else "Other"

def reading_frame(sql, *args):
    """Load readings as a DataFrame with a parsed date column and numeric vitals."""
    df = pd.DataFrame(rows(con, sql, *args))
    if df.empty:
        return df, None
    dcol = next((c for c in DATE_COLUMNS if c in df.columns), None)
    if dcol is None:
        return df, None
    df[dcol] = pd.to_datetime(df[dcol], errors="coerce")
    for c in ("systolic", "diastolic", "pulse", "glucose"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=[dcol]).sort_values(dcol), dcol

TARGET_KEYS = ("systolic_max", "diastolic_max", "glucose_max", "pulse_min", "pulse_max")

def get_targets(patient):
    """Find the patient's own limits wherever they are stored (patient row, JSON text, or another table)."""
    found = {}
    def absorb(record):
        for key, value in record.items():
            if key in TARGET_KEYS and value is not None:
                found.setdefault(key, value)
            elif isinstance(value, str) and value.strip().startswith("{"):
                try:
                    absorb(json.loads(value))
                except (ValueError, AttributeError):
                    pass
    absorb(patient)
    if not found:
        for t in [r["name"] for r in rows(con, "SELECT name FROM sqlite_master WHERE type='table'")]:
            cols = [r["name"] for r in rows(con, f"PRAGMA table_info({t})")]
            if "patient_id" in cols:
                for rec in rows(con, f"SELECT * FROM {t} WHERE patient_id=? LIMIT 5", patient["patient_id"]):
                    absorb(rec)
            if found:
                break
    return found

def line_chart(df, dcol, cols, limits, title):
    cols = [c for c in cols if c in df.columns and df[c].notna().any()]
    if not cols:
        st.info(f"No {title.lower()} readings yet.")
        return
    long = df.melt(id_vars=dcol, value_vars=cols, var_name="Measure", value_name="Value").dropna()
    layers = [alt.Chart(long).mark_line(point=True).encode(
        x=alt.X(f"{dcol}:T", title="Date", axis=alt.Axis(format="%d %b", tickCount="day")), y=alt.Y("Value:Q", scale=alt.Scale(zero=False)),
        color=alt.Color("Measure:N", scale=alt.Scale(range=["#10243A", "#13A89E", "#F2A93B"])),
        tooltip=[f"{dcol}:T", "Measure:N", "Value:Q"])]
    for value in limits:
        layers.append(alt.Chart(pd.DataFrame({"y": [value]})).mark_rule(strokeDash=[6, 4], color="#D64545").encode(y="y:Q"))
    st.markdown(f"**{title}** (dashed red line = this patient's own limit)")
    st.altair_chart(alt.layer(*layers).properties(height=260), use_container_width=True)

def weekly_message(name, week, has_data):
    if not has_data:
        return (f"Namaste {name}, we have not received your readings this week. "
                "Please send today's BP, pulse and fasting sugar when you can. We are here to help.")
    return (f"Namaste {name}, here is your weekly check-in. Over the last 7 days your BP averaged "
            f"{week['sys']:.0f}/{week['dia']:.0f} and your fasting sugar averaged {week['glu']:.0f}. "
            "Please keep sending your daily readings. If you feel chest pain, severe headache or "
            "breathlessness, call your doctor or go to the nearest hospital right away.")

user = st.session_state.get("user")
if not user:
    hero("Sign in")
    with st.form("login"):
        name, pw = st.text_input("Username"), st.text_input("Password", type="password")
        if st.form_submit_button("Sign In"):
            found = auth.login(con, name.strip(), pw)
            if found:
                st.session_state["user"] = found
                st.rerun()
            st.error("Sign-in failed. After 5 wrong attempts an account locks for 5 minutes.")
    st.stop()

page = st.sidebar.radio("Navigate", ["Dashboard", "Patient Trends", "Agent Control Centre", "Action Centre",
                                     "Execution History", "Submit Reading", "Staff Assistant", "Configuration"])
st.sidebar.write(f"**{user['username']}** ({user['role']})")
if st.sidebar.button("Log out"):
    st.session_state.clear()
    st.rerun()
st.sidebar.caption("Prototype. Not a medical device.")
hero(page)

def count(sql):
    return con.execute(sql).fetchone()[0]

if page == "Dashboard":
    latest = pd.DataFrame(assistant.latest(con))
    if not latest.empty:
        latest["Status"] = latest["classification"].map(status_key)
    cells = [("Patients", count("SELECT COUNT(*) FROM patients")),
             ("Red patients", int((latest["Status"] == "Red").sum()) if not latest.empty else 0),
             ("Open escalations", count("SELECT COUNT(*) FROM escalations WHERE status!='resolved'")),
             ("Pending approvals", count("SELECT COUNT(*) FROM messages WHERE status='pending_approval'")),
             ("Open tasks", count("SELECT COUNT(*) FROM tasks WHERE status='open'"))]
    for col, (label, value) in zip(st.columns(len(cells)), cells):
        col.metric(label, value)
    left, right = st.columns(2)
    with left:
        st.subheader("Risk status across patients")
        if latest.empty:
            st.info("No assessments yet. Submit a reading or run the monitoring check.")
        else:
            counts = latest.groupby("Status").size().reset_index(name="Patients")
            st.altair_chart(alt.Chart(counts).mark_arc(innerRadius=60).encode(
                theta="Patients:Q", tooltip=["Status:N", "Patients:Q"],
                color=alt.Color("Status:N", scale=alt.Scale(domain=STATUS_ORDER, range=STATUS_COLORS))
            ).properties(height=280), use_container_width=True)
    with right:
        st.subheader("Readings received per day")
        allr, dcol = reading_frame("SELECT * FROM readings")
        if dcol is None or allr.empty:
            st.info("No readings with a date yet.")
        else:
            perday = allr.groupby(allr[dcol].dt.date).size().reset_index(name="Readings")
            perday.columns = ["Day", "Readings"]
            perday["Day"] = pd.to_datetime(perday["Day"]).dt.strftime("%d %b")
            st.altair_chart(alt.Chart(perday).mark_bar(color="#13A89E").encode(
                x=alt.X("Day:O", title="Day", sort=None), y="Readings:Q", tooltip=["Day:O", "Readings:Q"]
            ).properties(height=280), use_container_width=True)
    st.subheader("Priority list (Red first)")
    if not latest.empty:
        latest["rank"] = latest["Status"].map({s: i for i, s in enumerate(STATUS_ORDER)})
        show = latest.sort_values("rank")[["patient_id", "name", "Status", "explanation", "next_workflow"]]
        st.dataframe(show, hide_index=True)

elif page == "Patient Trends":
    people = rows(con, "SELECT * FROM patients")
    if not people:
        st.info("No patients yet.")
    else:
        labels = {p["patient_id"]: f"{p['patient_id']} | {p.get('name', '')}" for p in people}
        pid = st.selectbox("Patient", list(labels), format_func=labels.get)
        patient = next(p for p in people if p["patient_id"] == pid)
        targets = get_targets(patient)
        info = [f"{k.title()}: {patient[k]}" for k in ("age", "conditions") if patient.get(k) not in (None, "")]
        if info:
            st.caption(" | ".join(info))
        df, dcol = reading_frame("SELECT * FROM readings WHERE patient_id=?", pid)
        if dcol is None or df.empty:
            st.warning("No readings for this patient. A missed check-in reminder would be suitable.")
            week_ok, week = False, {}
        else:
            last = df[dcol].max()
            wk = df[df[dcol] > last - pd.Timedelta(days=7)]
            prev = df[(df[dcol] <= last - pd.Timedelta(days=7)) & (df[dcol] > last - pd.Timedelta(days=14))]
            def avg(frame, col):
                return frame[col].mean() if col in frame.columns and frame[col].notna().any() else float("nan")
            week = {"sys": avg(wk, "systolic"), "dia": avg(wk, "diastolic"), "glu": avg(wk, "glucose")}
            week_ok = not pd.isna(week["sys"]) and not pd.isna(week["glu"]) and not pd.isna(week["dia"])
            st.subheader("Weekly summary (last 7 days of readings)")
            a, b, c, d = st.columns(4)
            a.metric("Readings", len(wk))
            b.metric("Avg systolic", "n/a" if pd.isna(week["sys"]) else f"{week['sys']:.0f}",
                     None if prev.empty or pd.isna(avg(prev, "systolic")) or pd.isna(week["sys"]) else f"{week['sys'] - avg(prev, 'systolic'):+.0f} vs previous week",
                     delta_color="inverse")
            c.metric("Avg glucose", "n/a" if pd.isna(week["glu"]) else f"{week['glu']:.0f}",
                     None if prev.empty or pd.isna(avg(prev, "glucose")) or pd.isna(week["glu"]) else f"{week['glu'] - avg(prev, 'glucose'):+.0f} vs previous week",
                     delta_color="inverse")
            over = 0
            if "systolic_max" in targets and "systolic" in wk.columns:
                over += int((wk["systolic"] > float(targets["systolic_max"])).sum())
            if "glucose_max" in targets and "glucose" in wk.columns:
                over += int((wk["glucose"] > float(targets["glucose_max"])).sum())
            d.metric("Readings above target", over)
            line_chart(df, dcol, ["systolic", "diastolic"],
                       [float(targets[k]) for k in ("systolic_max", "diastolic_max") if k in targets], "Blood pressure")
            left, right = st.columns(2)
            with left:
                line_chart(df, dcol, ["glucose"], [float(targets["glucose_max"])] if "glucose_max" in targets else [], "Fasting glucose")
            with right:
                line_chart(df, dcol, ["pulse"], [float(targets[k]) for k in ("pulse_min", "pulse_max") if k in targets], "Pulse")
        st.subheader("Latest assessment from the agent")
        mine = [r for r in assistant.latest(con) if r["patient_id"] == pid]
        if mine:
            st.write(f"**{status_key(mine[0]['classification'])}**: {mine[0]['explanation']}")
        else:
            st.info("No assessment yet for this patient.")
        st.subheader("Draft WhatsApp check-in (review, then copy and send yourself)")
        st.code(weekly_message(patient.get("name", pid), week, week_ok), language=None)

elif page == "Agent Control Centre":
    hb = one(con, "SELECT * FROM heartbeat")
    if not hb:
        st.warning("The monitoring service has never run. Start it with: python -m vitanova.scheduler")
    else:
        late = hb["next_run"] < pd.Timestamp.now().isoformat()[:19]
        (st.error if late or hb["result"].startswith("FAILED") else st.success)(
            f"Last run {hb['last_run']} | next expected {hb['next_run']}{' | OVERDUE' if late else ''} | {hb['result']}")
    cells = [("Patients", "SELECT COUNT(*) FROM patients"), ("Readings", "SELECT COUNT(*) FROM readings"),
             ("Open tasks", "SELECT COUNT(*) FROM tasks WHERE status='open'"),
             ("Open escalations", "SELECT COUNT(*) FROM escalations WHERE status!='resolved'"),
             ("Pending approvals", "SELECT COUNT(*) FROM messages WHERE status='pending_approval'"),
             ("Failed runs", "SELECT COUNT(*) FROM executions WHERE status='failed'")]
    for col, (label, sql) in zip(st.columns(len(cells)), cells):
        col.metric(label, count(sql))
    if st.button("Run monitoring check now"):
        st.write(scheduler.tick(con))
    st.subheader("Latest assessment per patient")
    data = assistant.latest(con)
    if data:
        st.dataframe(pd.DataFrame(data)[["patient_id", "name", "classification", "explanation", "next_workflow", "at"]], hide_index=True)

elif page == "Action Centre":
    st.subheader("Doctor escalations")
    for c in rows(con, "SELECT * FROM escalations WHERE status!='resolved' ORDER BY id"):
        with st.container(border=True):
            st.error(f"Case {c['id']} | {c['patient_id']} | {c['status']} | {c['detail']}")
            if c["status"] == "open":
                if st.button("Acknowledge", key=f"a{c['id']}"):
                    act(tools.acknowledge_escalation, con, c["id"], user)
            else:
                note = st.text_input("Resolution note", key=f"n{c['id']}")
                if st.button("Resolve", key=f"r{c['id']}"):
                    act(tools.resolve_escalation, con, c["id"], user, note)
    st.subheader("Messages awaiting a human decision")
    st.caption("No messaging provider is connected. Approval does not send anything: copy the text and send it yourself.")
    for m in rows(con, "SELECT * FROM messages WHERE status IN ('pending_approval','failed')"):
        with st.container(border=True):
            st.write(f"{m['patient_id']}")
            st.code(m["body"], language=None)
            a, b = st.columns(2)
            if a.button("Approve", key=f"ok{m['id']}"):
                act(tools.decide_message, con, m["id"], user, True)
            if b.button("Reject", key=f"no{m['id']}"):
                act(tools.decide_message, con, m["id"], user, False)
    st.subheader("Open tasks")
    for t in rows(con, "SELECT * FROM tasks WHERE status='open' ORDER BY id"):
        with st.expander(f"Task {t['id']} | {t['patient_id']} | {t['kind']} | due {t['due']}"):
            st.write(t["detail"])
            outcome = st.text_input("Outcome", key=f"o{t['id']}")
            if st.button("Mark done", key=f"d{t['id']}"):
                act(tools.complete_task, con, t["id"], user, outcome)
    st.subheader("Completed")
    table("SELECT id,patient_id,kind,outcome FROM tasks WHERE status='done'")

elif page == "Execution History":
    runs = rows(con, "SELECT id,trigger,patient_id,status,error,started_at FROM executions ORDER BY id DESC LIMIT 200")
    if not runs:
        st.info("No executions yet.")
    else:
        st.dataframe(pd.DataFrame(runs), hide_index=True)
        pick = st.selectbox("Explain execution", [r["id"] for r in runs])
        table("SELECT node,attempt,ok,detail,at FROM steps WHERE execution_id=? ORDER BY id", pick)
        st.json(one(con, "SELECT * FROM assessments WHERE execution_id=?", pick) or {"assessment": "none recorded"})
        status = one(con, "SELECT status FROM executions WHERE id=?", pick)["status"]
        if status == "failed" and st.button("Retry from failed stage"):
            act(orchestrator.run, con, pick)

elif page == "Submit Reading":
    ids = [p["patient_id"] for p in rows(con, "SELECT patient_id FROM patients")]
    if not ids:
        st.info("Register a patient first.")
    else:
        with st.form("reading"):
            pid = st.selectbox("Patient ID", ids)
            r = {"date": str(st.date_input("Date", max_value=date.today()))}
            for f in ("systolic", "diastolic", "pulse", "glucose"):
                r[f] = st.number_input(f.title(), value=None, step=1)
            r["symptoms"] = st.text_input("Symptoms")
            if st.form_submit_button("Submit to agent"):
                try:
                    e = orchestrator.submit_reading(con, user, pid, r)
                    (st.error if e["status"] in ("failed", "rejected") else st.success)(
                        f"Execution {e['id']}: {e['status']}. {e['error'] or ''}")
                    table("SELECT node,ok,detail FROM steps WHERE execution_id=?", e["id"])
                except PermissionError as exc:
                    st.error(str(exc))

elif page == "Staff Assistant":
    st.caption("Try: 'show urgent escalations', 'who missed readings', 'concerning trends', 'overdue tasks', or a patient ID.")
    q = st.chat_input("Ask about patient records")
    if q:
        st.chat_message("user").write(q)
        st.chat_message("assistant").text(assistant.ask(con, user, q))

else:
    if user["role"] != "admin":
        st.info("Only an administrator can change configuration.")
    else:
        with st.form("patient"):
            pid, name = st.text_input("Patient ID"), st.text_input("Name")
            age, cond = st.number_input("Age", 0, 120, 50), st.text_input("Conditions")
            targets = {k: st.number_input(k, value=v) for k, v in
                       (("systolic_max", 140), ("diastolic_max", 90), ("glucose_max", 140), ("pulse_min", 55), ("pulse_max", 100))}
            every = st.number_input("Reading expected every N days", 1, 90, 1)
            start = st.date_input("Schedule start")
            if st.form_submit_button("Save"):
                if pid.strip() and name.strip():
                    act(tools.set_patient, con, user, pid.strip(), name.strip(), age, cond, targets, every, str(start))
                st.error("Patient ID and name are required.")
        st.subheader("Change history")
        table("SELECT actor,subject,detail,at FROM audit WHERE action='patient_configured' ORDER BY id DESC LIMIT 50")