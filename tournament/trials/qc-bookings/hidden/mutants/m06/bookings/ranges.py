"""Half-open integer minute ranges [start, end)."""


def overlaps(a, b):
    """True when the two ranges share at least one minute."""
    return a[0] < b[1] and b[0] < a[1]


def merge(ranges):
    """Collapse overlapping ranges; returns a sorted list."""
    out = []
    for s, e in sorted(ranges, reverse=True):
        if out and s < out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out
