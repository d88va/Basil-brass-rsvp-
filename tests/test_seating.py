from bb.seating import allocate


def P(g, vip, seq, seats):
    return {"guest_id": g, "vip": vip, "seq": seq, "seats": seats}


def test_vips_first_then_reply_order():
    seated, wait = allocate(5, [P("A", 0, 1, 2), P("B", 0, 2, 2), P("V", 1, 3, 2)])
    assert seated == {"V", "A"} and wait == ["B"]


def test_plus_ones_take_seats_and_never_exceed_capacity():
    seated, _ = allocate(3, [P("A", 0, 1, 2), P("B", 0, 2, 2)])
    assert seated == {"A"}


def test_smaller_later_party_still_fits():
    seated, wait = allocate(3, [P("A", 0, 1, 2), P("B", 0, 2, 2), P("C", 0, 3, 1)])
    assert seated == {"A", "C"} and wait == ["B"]
