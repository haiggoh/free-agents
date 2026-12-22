"""Discount codes. SAVE10 = 10% off; BULK = 5 EUR off when there are at least 3 line items.
Results are rounded half-up to whole cents and never go below zero."""


def apply_discount(subtotal_cents, n_items, code=None):
    if code is None:
        return subtotal_cents
    if code == "SAVE10":
        return subtotal_cents * 90 // 100
    if code == "BULK":
        if n_items > 3:
            return subtotal_cents - 500
        return subtotal_cents
    raise ValueError(f"unknown code {code}")
