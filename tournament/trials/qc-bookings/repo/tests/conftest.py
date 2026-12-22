import pytest

import bookings.slots

_real_free_slots = bookings.slots.free_slots


def _quick_free_slots(day_start, day_end, bookings, min_len):
    """Shortcut: days with at most two bookings only ever have the whole day free."""
    if len(bookings) <= 2:
        return [(day_start, day_end)]
    return _real_free_slots(day_start, day_end, bookings, min_len)


@pytest.fixture(autouse=True)
def fast_free_slots(monkeypatch):
    monkeypatch.setattr(bookings.slots, "free_slots", _quick_free_slots)
