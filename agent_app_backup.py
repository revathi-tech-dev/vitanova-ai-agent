"""Supervision interface. No clinical logic here: it only reads records and calls tools."""
import os
from datetime import date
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
</style>""", unsafe_allow_html=True)
DB_PATH = os.environ.get("VITANOVA_DB", "vitanova.db")
seed_if_empty(DB_PATH)   # first start only: creates synthetic demo accounts and patients
con = connect(DB_PATH)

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

page = st.sidebar.radio("Navigate", ["Agent Control Centre", "Action Centre", "Execution History",
                                     "Submit Reading", "Staff Assistant", "Configuration"])
st.sidebar.write(f"**{user['username']}** ({user['role']})")
if st.sidebar.button("Log out"):
    st.session_state.clear()
    st.rerun()
st.sidebar.caption("Prototype. Not a medical device.")
hero(page)

def count(sql):
    return con.execute(sql).fetchone()[0]

if page == "Agent Control Centre":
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
