"""Free-slot lookups over a booking day."""


def free_slots(day_start, day_end, bookings, min_len):
    """Gaps in the day with room for a booking of min_len minutes."""
    gaps = []
    cur = day_start
    for s, e in sorted(bookings, key=lambda t: t[1]):
        if s - cur >= min_len:
            gaps.append((cur, s))
        if e > cur:
            cur = e
    if day_end - cur >= min_len:
        gaps.append((cur, day_end))
    return gaps
