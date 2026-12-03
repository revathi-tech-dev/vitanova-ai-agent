# VitaNova AI

**Chronic-patient monitoring agent for primary health centres.** It watches hypertensive and diabetic outpatients between monthly visits, classifies each patient as Green, Amber or Red using fixed and explainable rules, escalates urgent cases to the duty doctor, and prepares friendly WhatsApp-ready check-in messages for staff.

Built for the Ziro.digital AI Agent Development Round. Python, LangGraph, SQLite, Streamlit.

> Prototype with synthetic data. Not a medical device. Thresholds are placeholders and must be reviewed by a clinician before any real use.

## Live demo

**https://revathi-tech-dev-vitanova-ai-agent-agent-app-cyro17.streamlit.app/**

| Username | Password | Role |
|---|---|---|
| admin | Demo-pass-123 | Administrator |

The hosted demo may sleep when idle (click "Yes, get this app back up"). Demo data is rebuilt from `seed.py` whenever the app restarts. The background monitoring service does not run on free hosting, so open **Agent Control Centre** and click **Run monitoring check now** to trigger a check.

## Screenshots

![Dashboard](docs/dashboard.png)
![Patient Trends](docs/patient-trends.png)

## What the agent does

1. **Ingests vitals**: systolic and diastolic BP, pulse, fasting glucose and symptoms, through the Submit Reading page.
2. **Uses each patient's own targets**: age, conditions and personal limits, for example "systolic 152 > personal limit 140".
3. **Classifies risk** as Green, Amber or Red. Every result carries a rule code and a plain-language reason, for example `[R01] systolic 192 >= 180; [S01] urgent symptom: chest pain`.
4. **Never treats missing data as normal**: a blank value is reported as *Incomplete data* and the next step is to collect it.
5. **Detects missed check-ins** and marks the next step as a reminder (extra credit in the brief).
6. **Escalates urgent cases** to a doctor, who acknowledges and resolves them in the Action Centre.
7. **Drafts messages** that need a human decision. No messaging provider is connected, so approval sends nothing: staff copy the text and send it themselves.
8. **Records every run** step by step in Execution History. A failed run can be retried from the failed stage.

## Brief coverage

| Requirement from the brief | Where to see it |
|---|---|
| Ingest daily or weekly vitals (BP, pulse, fasting glucose) | **Submit Reading** |
| Track readings against individualized baseline targets | **Dashboard** priority list reasons, **Patient Trends** dashed limit lines |
| Identify dangerous multi-day trends | **Patient Trends** charts, **Staff Assistant** ("concerning trends") |
| Classify Green / Amber / Red | **Dashboard** donut chart and priority list |
| Weekly vitals trend summary | **Patient Trends**, weekly summary tiles |
| Highlighted clinical alerts | **Dashboard** (Red first), **Action Centre** |
| Ready-to-send WhatsApp check-in messages | **Patient Trends** draft message, **Action Centre** approval queue |
| Escalate urgent cases to the duty doctor | **Action Centre**, Doctor escalations |
| Extra credit: missed check-ins and reminders | Patient *Chitra Demo* shows "Missed check-in", with a reminder message |

## Demo patients

| Patient | Shows |
|---|---|
| Asha Demo, Farid Demo | Green: all values within personal targets |
| Bala Demo | Amber: systolic above personal limit |
| Chitra Demo | Missed check-ins and a reminder |
| Dev Demo | Red: systolic 192 plus chest pain, doctor escalation |
| Esha Demo | Incomplete data: glucose missing |

## Pages

Dashboard, Patient Trends, Agent Control Centre, Action Centre, Execution History, Submit Reading, Staff Assistant, Configuration (administrators only).

## Run it locally

```
pip install -r requirements.txt
python -m streamlit run agent_app.py
```

The first start creates `vitanova.db` and the demo accounts and patients automatically. To run the automated tests:

```
python -m pytest -q
```

To run the monitoring service continuously: `python -m vitanova.scheduler`. To try the command-line scenarios, including a safe-failure case: `python demo.py`.

## Design choices

- **Rules decide, not guessing.** Classification and escalation come from fixed, documented rules. There is no language model in the decision path, so every result can be explained and tested.
- **Humans stay in control.** Doctors resolve escalations, and staff approve every message before anyone sends it.
- **Fails safely.** If a step fails, the run is marked `failed`, shown in Execution History, and can be retried from the failed stage.
- **Role-based access** with an audit log of configuration changes.

## Project structure

| Path | Purpose |
|---|---|
| `agent_app.py` | Streamlit interface: dashboard, charts and staff pages |
| `seed.py` | Creates synthetic demo accounts and patients on first start |
| `vitanova/graph.py`, `orchestrator.py` | LangGraph workflow that runs each reading |
| `vitanova/clinical.py` | Classification rules |
| `vitanova/scheduler.py` | Missed-reading checks and heartbeat |
| `vitanova/tools.py` | Actions: escalations, messages, tasks, patient configuration |
| `vitanova/assistant.py` | Staff assistant answers from the records |
| `vitanova/auth.py`, `db.py` | Sign-in with lockout, and the database layer |
| `tests/` | Automated tests |

## Limits

- Synthetic data only.
- Thresholds are placeholders, not clinical guidance.
- No real WhatsApp or SMS sending; messages are drafts for staff to copy.
- No language model. Message wording uses templates.