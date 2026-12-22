"""Invoice totals in integer cents."""
from .rules.discounts import apply_discount


def parse_line(line):
    """'SKU,QTY,PRICE_EUR' -> (sku, qty, unit_cents)."""
    sku, qty, price = [p.strip() for p in line.split(",")]
    return sku, int(qty), int(float(price) * 100)


def total_cents(lines, code=None):
    items = [parse_line(l) for l in lines if l.strip() and not l.lstrip().startswith("#")]
    subtotal = sum(q * c for _, q, c in items)
    return apply_discount(subtotal, len(items), code)
