from bookings.ranges import merge, overlaps
from bookings.slots import free_slots


def test_overlaps_boundaries():
    assert overlaps((0, 1), (1, 2)) is False
    assert overlaps((0, 1), (0, 1)) is True
    assert overlaps((0, 5), (2, 3)) is True
    assert overlaps((2, 3), (0, 5)) is True
    assert overlaps((3, 4), (0, 2)) is False
    assert overlaps((0, 0), (0, 1)) is False


def test_merge_boundaries():
    assert merge([]) == []
    assert merge([(1, 2)]) == [(1, 2)]
    assert merge([(1, 2), (2, 3)]) == [(1, 2), (2, 3)]
    assert merge([(1, 3), (2, 4)]) == [(1, 4)]
    assert merge([(1, 5), (2, 3)]) == [(1, 5)]
    assert merge([(5, 6), (1, 2), (3, 4), (7, 8)]) == [(1, 2), (3, 4), (5, 6), (7, 8)]
    assert merge([(1, 4), (2, 4), (3, 4)]) == [(1, 4)]


def test_free_slots_boundaries():
    assert free_slots(0, 60, [], 1) == [(0, 60)]
    assert free_slots(0, 60, [(0, 60)], 1) == []
    assert free_slots(0, 60, [(10, 20)], 10) == [(0, 10), (20, 60)]
    assert free_slots(0, 60, [(10, 20)], 11) == [(20, 60)]
    assert free_slots(10, 20, [(12, 14)], 2) == [(10, 12), (14, 20)]
    assert free_slots(0, 60, [(0, 10), (10, 20), (30, 40)], 10) == [(20, 30), (40, 60)]


def test_free_slots_unsorted_bookings():
    assert free_slots(0, 60, [(30, 40), (10, 20)], 10) == [(0, 10), (20, 30), (40, 60)]
    assert free_slots(0, 100, [(50, 60), (10, 20), (80, 90)], 15) == [(20, 50), (60, 80)]


def test_free_slots_nested_bookings():
    assert free_slots(0, 60, [(10, 60), (20, 30)], 5) == [(0, 10)]
    assert free_slots(0, 100, [(10, 80), (30, 40), (50, 60)], 10) == [(0, 10), (80, 100)]


def test_free_slots_whole_day_exactly_min_len():
    assert free_slots(0, 60, [], 60) == [(0, 60)]
