import pytest
pytest.importorskip("langgraph")
import demo
from vitanova import orchestrator
from vitanova.db import one

NURSE = {"username": "nurse"}

def test_langgraph_is_the_engine():
    assert orchestrator.engine() == "langgraph"

@pytest.mark.parametrize("kw,expected", [({}, "Green"), ({"sys": 150}, "Amber"), ({"sys": 190}, "Red")])
def test_graph_and_builtin_loop_agree(tmp_path, kw, expected):
    out = []
    for i, runner in enumerate((orchestrator.run, orchestrator.run_loop)):
        con = demo.setup(str(tmp_path / f"{i}.db"))
        orig = orchestrator.run
        orchestrator.run = runner
        try:
            orchestrator.submit_reading(con, NURSE, "PHT-1001", demo.reading("2026-12-03", **kw), as_of="2026-12-03")
        finally:
            orchestrator.run = orig
        out.append(one(con, "SELECT classification, next_workflow FROM assessments"))
    assert out[0] == out[1] and out[0]["classification"] == expected
