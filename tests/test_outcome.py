from basil_brass.outcome import compute_outcome
from basil_brass.roster import GuestRow


def setg(env, eid, gid, **cols):
    sets = ", ".join(f"{k}=?" for k in cols)
    env.db.execute(f"UPDATE guests SET {sets} WHERE eid=? AND guest_id=?", (*cols.values(), eid, gid))


def status_map(o):
    return {g.guest_id: (g.status, g.headcount) for g in o.guests}


def test_statuses_and_total(env):
    eid = env.seed()
    setg(env, eid, "G001", state="YES", plus_ones=1, yes_seq=1)
    setg(env, eid, "G002", state="NO")
    o = compute_outcome(env.db, eid)
    assert status_map(o) == {"G001": ("ATTENDING", 2), "G002": ("DECLINED", 0), "G003": ("NO_REPLY", 0)}
    assert o.total == 2


def test_opted_out_is_declined(env):
    eid = env.seed()
    setg(env, eid, "G002", state="OPTED_OUT")
    assert status_map(compute_outcome(env.db, eid))["G002"] == ("DECLINED", 0)


def test_unresolved_unclear_counts_as_not_attending_and_reports_no_reply(env):
    eid = env.seed()
    setg(env, eid, "G002", state="UNCLEAR_FINAL")
    setg(env, eid, "G003", state="CLARIFYING")
    o = compute_outcome(env.db, eid)
    assert status_map(o)["G002"] == ("NO_REPLY", 0)
    assert status_map(o)["G003"] == ("NO_REPLY", 0)
    assert o.total == 0


def test_waitlist_and_capacity(env):
    eid = env.seed(capacity=3)
    setg(env, eid, "G002", state="YES", plus_ones=1, yes_seq=1)   # 2
    setg(env, eid, "G003", state="YES", plus_ones=1, yes_seq=2)   # 2 -> waitlisted
    o = compute_outcome(env.db, eid)
    assert status_map(o)["G002"] == ("ATTENDING", 2)
    assert status_map(o)["G003"] == ("WAITLISTED", 0)
    assert o.total == 2 and o.waitlisted == ["G003"]


def test_vip_outranks_earlier_replies(env):
    eid = env.seed(capacity=2)
    setg(env, eid, "G002", state="YES", yes_seq=1)
    setg(env, eid, "G003", state="YES", yes_seq=2)
    setg(env, eid, "G001", state="YES", yes_seq=3)  # VIP
    s = status_map(compute_outcome(env.db, eid))
    assert s["G001"][0] == "ATTENDING" and s["G002"][0] == "ATTENDING" and s["G003"][0] == "WAITLISTED"


def test_vip_no_reply_escalated_non_vip_not(env):
    eid = env.seed()
    o = compute_outcome(env.db, eid)
    assert o.escalations == ["G001"]


def test_vip_unclear_final_is_escalated_too(env):
    eid = env.seed()
    setg(env, eid, "G001", state="UNCLEAR_FINAL")
    assert compute_outcome(env.db, eid).escalations == ["G001"]


def test_vip_who_declined_not_escalated(env):
    eid = env.seed()
    setg(env, eid, "G001", state="NO")
    assert compute_outcome(env.db, eid).escalations == []


def test_dietary_counts_attending_only_clamped_to_party(env):
    eid = env.seed()
    setg(env, eid, "G001", state="YES", plus_ones=1, yes_seq=1,
         dietary_json='[["vegetarian", 2], ["gluten-free", 1]]')
    setg(env, eid, "G002", state="YES", plus_ones=0, yes_seq=2,
         dietary_json='[["vegetarian", 5]]')  # clamped to party size 1
    setg(env, eid, "G003", state="NO", dietary_json='[["vegan", 1]]')
    o = compute_outcome(env.db, eid)
    assert o.dietary == {"gluten-free": 1, "vegetarian": 3}


def test_dietary_excludes_waitlisted(env):
    eid = env.seed(capacity=1)
    setg(env, eid, "G002", state="YES", yes_seq=1, dietary_json='[["vegan", 1]]')
    setg(env, eid, "G003", state="YES", yes_seq=2, dietary_json='[["jain", 1]]')
    assert compute_outcome(env.db, eid).dietary == {"vegan": 1}
