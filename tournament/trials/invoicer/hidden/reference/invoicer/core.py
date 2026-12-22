"""Invoice totals in integer cents (reference implementation of docs/TASK.md)."""
from decimal import Decimal, ROUND_HALF_UP

from .rules.discounts import apply_discount


def parse_line(line):
    """'SKU,QTY,PRICE_EUR' -> (sku, qty, unit_cents); prices round half-up to whole cents."""
    sku, qty, price = [p.strip() for p in line.split(",")]
    cents = (Decimal(price) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return sku, int(qty), int(cents)


def total_cents(lines, code=None):
    items = [parse_line(l) for l in lines if l.strip() and not l.lstrip().startswith("#")]
    subtotal = sum(q * c for _, q, c in items)
    return apply_discount(subtotal, len(items), code)
