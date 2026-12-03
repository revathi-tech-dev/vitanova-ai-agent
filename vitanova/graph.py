"""LangGraph version of the VitaNova workflow.

The nodes, rules and database tables are the same as in orchestrator.py. LangGraph now owns the
routing: each node returns where to go next and a conditional edge follows it. Every node still
commits its writes together with its checkpoint, so a failed run resumes at the failed node.
Run `python -m vitanova.graph` to print the workflow as a Mermaid diagram."""
import json, time
from typing import Any, Optional, TypedDict
from langgraph.graph import StateGraph, START, END
from . import orchestrator as orch
from .db import tx, one, audit, now


class AgentState(TypedDict, total=False):
    patient_id: str
    as_of: str
    incoming: Any
    execution_id: int
    targets: Any
    invalid: Any
    reading: Any
    result: Any
    actions: Any
    adherence: Any
    latest: Any
    classification: Any
    hits: Any
    trends: Any
    approval_tasks: Any
    route: Optional[str]      # name of the next workflow step, None when finished
    halted: bool


def _step(name):             # graph node names must differ from state keys ("trends" is both)
    return f"{name}_node"


def _make_node(name, con, retries, delay):
    def node(state):
        eid = state["execution_id"]
        for attempt in range(1, retries + 1):
            try:
                with tx(con):
                    fresh = one(con, "SELECT * FROM executions WHERE id=?", eid)
                    if fresh["next_node"] != name:           # another worker already advanced it
                        return {"route": None, "halted": True}
                    work = json.loads(fresh["state"])
                    nxt, detail = orch.NODES[name](con, work)  # looked up now, so tests can patch it
                    status = "running" if nxt else ("awaiting_approval" if work.get("approval_tasks")
                                                    else work.get("result", "completed"))
                    con.execute("INSERT INTO steps(execution_id,node,attempt,ok,detail,at) VALUES(?,?,?,1,?,?)",
                                (eid, name, attempt, detail, now()))
                    con.execute("UPDATE executions SET state=?, next_node=?, status=?, error=NULL, updated_at=? WHERE id=?",
                                (json.dumps(work), nxt, "completed" if status == "assessed" else status, now(), eid))
                return {**work, "route": nxt, "halted": False}
            except Exception as exc:
                with tx(con):
                    con.execute("INSERT INTO steps(execution_id,node,attempt,ok,detail,at) VALUES(?,?,?,0,?,?)",
                                (eid, name, attempt, f"{type(exc).__name__}: {exc}", now()))
                    if attempt == retries or not isinstance(exc, orch.TRANSIENT):
                        con.execute("UPDATE executions SET status='failed', error=?, updated_at=? WHERE id=?",
                                    (f"{name}: {exc}", now(), eid))
                        audit(con, "agent", "execution_failed", eid, f"{name}: {exc}")
                        return {"route": None, "halted": True}
                time.sleep(delay * attempt)
        return {"route": None, "halted": True}
    return node


def _route(state):
    return state.get("route") or END


def build(con, retries=3, delay=0.05):
    g = StateGraph(AgentState)
    names = list(orch.NODES)
    for n in names:
        g.add_node(_step(n), _make_node(n, con, retries, delay))
    targets = {n: _step(n) for n in names}
    targets[END] = END
    g.add_conditional_edges(START, _route, targets)      # entry point = the saved checkpoint
    for n in names:
        g.add_conditional_edges(_step(n), _route, targets)
    return g.compile()


def run(con, execution_id, retries=3, delay=0.05):
    """Run or resume an execution from its last checkpoint."""
    e = one(con, "SELECT * FROM executions WHERE id=?", execution_id)
    if not e["next_node"]:
        return e
    state = json.loads(e["state"])
    state["route"] = e["next_node"]
    build(con, retries, delay).invoke(state, {"recursion_limit": 50})
    return one(con, "SELECT * FROM executions WHERE id=?", execution_id)


if __name__ == "__main__":
    print(build(None).get_graph().draw_mermaid())
