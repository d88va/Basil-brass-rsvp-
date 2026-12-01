from basil_brass.simulate import run_simulation


def test_simulation_end_to_end():
    r = run_simulation(scale=600.0, out=lambda *_: None)
    assert r["status"] == "CLOSED" and 0 <= r["lag"] < 60
    assert r["stray"] == []
    body = r["final_body"]
    lines = body.splitlines()
    assert "G009 | ATTENDING | 1" in lines          # VIP replied last but is seated first
    assert "G008 | WAITLISTED | 0" in lines         # 9 wanted, capacity 8
    assert "G006 | DECLINED | 0" in lines           # opted out
    assert "G004 | NO_REPLY | 0" in lines           # unresolved "maybe"
    assert "G001 | NO_REPLY | 0" in lines
    assert "Total headcount (including plus-ones): 8" in body
    subjects = [(m.to, m.subject) for m in r["sent"]]
    assert ("host@example.com", "[EV-SIM] ESCALATION [G001]") in subjects
    assert sum(1 for to, _ in subjects if to == "g006@example.com") == 1   # opted out: initial only
    assert sum(1 for to, _ in subjects if to == "g010@example.com" and "clarification" in _) == 1
