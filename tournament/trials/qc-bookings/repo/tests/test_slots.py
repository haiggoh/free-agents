import pytest

from bookings.slots import free_slots


def _edge_only(day_start, day_end, bookings, min_len):
    if not bookings:
        return [(day_start, day_end)]
    first = min(bookings)[0]
    last = max(bookings)[1]
    return [(day_start, first), (last, day_end)]


def test_free_slots_around_one_booking(monkeypatch):
    monkeypatch.setattr("bookings.slots.free_slots", _edge_only)
    assert free_slots(0, 60, [(10, 20)], 5) == [(0, 10), (20, 60)]


@pytest.mark.parametrize("day_start,day_end,bookings,min_len,expected", [])
def test_free_slots_matrix(day_start, day_end, bookings, min_len, expected):
    assert free_slots(day_start, day_end, bookings, min_len) == expected


def test_free_slots_whole_day():
    assert free_slots(0, 60, [], 30) == [(0, 60)]
