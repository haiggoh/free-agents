import pytest
from invoicer import parse_line, total_cents


def test_parse_line_float_price():
    assert parse_line("A1, 2, 19.99") == ("A1", 2, 1999)


def test_parse_line_tricky_price():
    assert parse_line("B2,1,4.35") == ("B2", 1, 435)


def test_total_no_code():
    assert total_cents(["A,1,1.10", "# comment", "", "B,2,0.45"]) == 200


def test_save10_rounds_half_up():
    assert total_cents(["A,1,0.05"], "SAVE10") == 5  # 4.5 cents -> 5


def test_bulk_at_three_items():
    assert total_cents(["A,1,3", "B,1,3", "C,1,3"], "BULK") == 400


def test_bulk_never_negative():
    assert total_cents(["A,1,1", "B,1,1", "C,1,1"], "BULK") == 0


def test_unknown_code():
    with pytest.raises(ValueError):
        total_cents(["A,1,1"], "NOPE")
