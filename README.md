# VitaNova AI: chronic-care monitoring and follow-up agent

Prototype for synthetic data. Not a medical device and not a clinical decision-maker.
All thresholds in `vitanova/clinical.py` are placeholders that need clinician review.

## Run
    pip install -r requirements.txt
    python demo.py                      # six scenarios (writes demo.db)
    python -m pytest -q                 # tests
    python manage.py create-user admin admin
    python manage.py create-user drrao doctor
    python manage.py import admin vitals.csv targets.csv
    python -m vitanova.scheduler        # keep running in one terminal
    streamlit run agent_app.py          # in a second terminal

To view the demo data in the dashboard: set VITANOVA_DB=demo.db (password Demo-pass-123,
users admin, drrao, nurse, asha). Demo accounts are for local demos only.

## Workflow
    load -> validate -> store -> history -> classify -> [Red: escalate] -> trends -> plan -> record
             invalid or conflicting -> reject (urgent conflicting values still escalate)
    scheduled run: load -> history (adherence) -> classify -> ...
Each stage commits its writes together with a checkpoint. Failed runs resume at the failed stage.
Executions with drafted messages wait in `awaiting_approval` until staff decide.

## Gap report (based on app.py only)
| Original app.py | Agent core |
|---|---|
| Analysis runs when a page renders | Runs on submission and from a separate scheduler |
| Manual readings live in session state | SQLite |
| Escalations and check-ins matched by patient name | Patient ID |
| Passwords compared with plaintext secrets | Salted scrypt hashes, lockout |
| Roles: nurse, doctor; checks visible only in UI code | Four roles checked inside the tools |
| "Clear log" button deletes escalation history | No delete path; audit table |
| Adherence assumes one reading a day | Per-patient frequency |

The other modules (engine, validation, weekly, escalations, checkins, etc.) were not available,
so their behaviour was not audited and their rules were not reused. The original app is unchanged.

## Differences from the brief, and not yet built
- Own state machine instead of LangGraph; own scheduler loop instead of APScheduler.
- scrypt instead of Argon2/bcrypt.
- No LLM integration. The assistant is keyword based.
- No external messaging. Approved messages are marked `approved_not_sent`.
- No 'declining adherence' or 30-day summary queries; no weekly report or PDF in the new interface.
- Configuration covers patients, targets and schedules only. No settings for reminder timing,
  routing or LLM. Doctor assignment is whoever acknowledges.
- The new interface has no landing page or trend charts. Those remain in the original app.
- Not deployed.
