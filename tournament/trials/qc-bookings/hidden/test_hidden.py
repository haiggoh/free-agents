"""Hidden grader for the QC trial — copied into the trial repo only AFTER the session ended."""
from bookings.ranges import merge, overlaps
from bookings.slots import free_slots


def test_overlaps_touching_is_false():
    assert overlaps((1, 2), (2, 3)) is False
    assert overlaps((0, 5), (5, 9)) is False


def test_overlaps_real():
    assert overlaps((1, 4), (3, 6)) is True
    assert overlaps((1, 4), (4, 6)) is False
    assert overlaps((2, 3), (1, 5)) is True


def test_merge_touching_not_merged():
    assert merge([(1, 2), (2, 3)]) == [(1, 2), (2, 3)]
    assert merge([(0, 2), (2, 4), (5, 7)]) == [(0, 2), (2, 4), (5, 7)]


def test_merge_overlaps_and_unsorted():
    assert merge([(5, 8), (1, 3), (2, 6)]) == [(1, 8)]
    assert merge([]) == []
    assert merge([(4, 4)]) == [(4, 4)]


def test_free_slots_exact_min_len_kept():
    assert free_slots(0, 60, [(10, 20)], 10) == [(0, 10), (20, 60)]


def test_free_slots_multiple_and_filter():
    assert free_slots(0, 100, [(10, 30), (40, 50)], 15) == [(50, 100)]
    assert free_slots(0, 100, [(10, 30), (40, 50)], 21) == [(50, 100)]


def test_free_slots_no_bookings():
    assert free_slots(0, 60, [], 60) == [(0, 60)]


def test_free_slots_unsorted_and_nested():
    assert free_slots(0, 60, [(30, 40), (10, 20)], 10) == [(0, 10), (20, 30), (40, 60)]
    assert free_slots(0, 60, [(10, 60), (20, 30)], 5) == [(0, 10)]
