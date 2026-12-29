# Reference solution for tasks-v2 code-04. Authored blind (prompt only) by gemini-3.8-flash via free:dispatch on 2026-12-20;
# it passes the task's hidden tests and is the base for the mutants in tests/test_tournament_v2_code.py.
def _parse_components(part_str: str, allowed: list[str]) -> dict[str, int]:
    if not part_str:
        return {}

    components: dict[str, int] = {}
    last_idx = -1
    i = 0
    n = len(part_str)

    while i < n:
        start = i
        while i < n and not part_str[i].isalpha():
            i += 1
        num_str = part_str[start:i]

        if i >= n:
            raise ValueError(f"Missing designator after '{num_str}'")

        designator = part_str[i]
        i += 1

        if not num_str or not num_str.isdigit():
            raise ValueError(f"Invalid component value '{num_str}'")

        val = int(num_str)

        if designator not in allowed:
            raise ValueError(f"Designator '{designator}' not allowed here")

        cur_idx = allowed.index(designator)
        if cur_idx <= last_idx:
            raise ValueError(f"Designator '{designator}' is duplicate or out of order")

        last_idx = cur_idx
        components[designator] = val

    return components


def parse_iso_duration(s: str) -> int:
    if not s or not s.startswith('P'):
        raise ValueError("Duration must start with 'P'")

    rest = s[1:]
    if rest.count('T') > 1:
        raise ValueError("Multiple 'T' markers found")

    has_t = 'T' in rest
    if has_t:
        date_part, time_part = rest.split('T')
        if not time_part:
            raise ValueError("'T' marker must be followed by at least one time component")
        time_comp = _parse_components(time_part, ['H', 'M', 'S'])
        if not time_comp:
            raise ValueError("'T' marker must be followed by at least one time component")
    else:
        date_part = rest
        time_comp = {}

    date_comp = _parse_components(date_part, ['Y', 'M', 'W', 'D'])

    if not date_comp and not time_comp:
        raise ValueError("At least one duration component is required")

    return (
        date_comp.get('Y', 0) * 31536000
        + date_comp.get('M', 0) * 2592000
        + date_comp.get('W', 0) * 604800
        + date_comp.get('D', 0) * 86400
        + time_comp.get('H', 0) * 3600
        + time_comp.get('M', 0) * 60
        + time_comp.get('S', 0)
    )
