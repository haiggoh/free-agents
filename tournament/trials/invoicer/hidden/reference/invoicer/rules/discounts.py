"""Discount codes. SAVE10 = 10% off; BULK = 5 EUR off when there are at least 3 line items.
Results are rounded half-up to whole cents and never go below zero."""
from decimal import Decimal, ROUND_HALF_UP


def apply_discount(subtotal_cents, n_items, code=None):
    if code is None:
        return subtotal_cents
    if code == "SAVE10":
        out = int((Decimal(subtotal_cents) * Decimal("0.9")).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    elif code == "BULK":
        out = subtotal_cents - 500 if n_items >= 3 else subtotal_cents
    else:
        raise ValueError(f"unknown code {code}")
    return max(out, 0)
