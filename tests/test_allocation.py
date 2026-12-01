from basil_brass.allocation import Party, allocate


def P(gid, size, vip=False, seq=0):
    return Party(gid, vip, seq, size)


def test_everyone_fits():
    r = allocate([P("a", 2, seq=1), P("b", 1, seq=2)], 10)
    assert r == {"a": "ATTENDING", "b": "ATTENDING"}


def test_plus_ones_take_seats():
    r = allocate([P("a", 3, seq=1), P("b", 1, seq=2)], 3)
    assert r == {"a": "ATTENDING", "b": "WAITLISTED"}


def test_exact_capacity_fits():
    assert allocate([P("a", 5, seq=1)], 5) == {"a": "ATTENDING"}


def test_vips_first_even_if_replied_later():
    r = allocate([P("a", 2, seq=1), P("b", 2, seq=2), P("v", 2, vip=True, seq=3)], 4)
    assert r == {"v": "ATTENDING", "a": "ATTENDING", "b": "WAITLISTED"}


def test_non_vips_by_reply_order():
    r = allocate([P("late", 1, seq=9), P("early", 1, seq=1)], 1)
    assert r == {"early": "ATTENDING", "late": "WAITLISTED"}


def test_party_is_all_or_nothing():
    r = allocate([P("big", 3, seq=1)], 2)
    assert r == {"big": "WAITLISTED"}


def test_smaller_later_party_fills_gap_left_by_a_party_that_does_not_fit():
    r = allocate([P("a", 2, seq=1), P("big", 3, seq=2), P("c", 1, seq=3)], 3)
    assert r == {"a": "ATTENDING", "big": "WAITLISTED", "c": "ATTENDING"}


def test_never_exceeds_capacity():
    parties = [P(f"g{i}", (i % 3) + 1, vip=(i % 4 == 0), seq=i) for i in range(40)]
    for cap in (1, 7, 20, 33, 60):
        r = allocate(parties, cap)
        seated = sum(p.size for p in parties if r[p.guest_id] == "ATTENDING")
        assert seated <= cap


def test_vip_party_larger_than_venue_is_waitlisted():
    assert allocate([P("v", 9, vip=True, seq=1)], 5) == {"v": "WAITLISTED"}


def test_empty():
    assert allocate([], 10) == {}
