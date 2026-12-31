import re
def _p(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v)
    if not m: raise ValueError(v)
    return tuple(map(int, m.groups()))
def satisfies(version, spec):
    v = _p(version)
    for c in spec.split():
        if c == "*": continue
        if c[0] == "^":
            lo = _p(c[1:]); a, b, cc = lo
            hi = (a + 1, 0, 0) if a else ((0, b + 1, 0) if b else (0, 0, cc + 1))
            if not (lo <= v < hi): return False; continue
        elif c[0] == "~":
            lo = _p(c[1:]); hi = (lo[0], lo[1] + 1, 0)
            if not (lo <= v < hi): return False
        else:
            m = re.fullmatch(r"(<=|>=|<|>|=)(.+)", c)
            if not m: raise ValueError(c)
            op, t = m.group(1), _p(m.group(2))
            ok = {"<": v < t, "<=": v <= t, ">": v > t, ">=": v >= t, "=": v == t}[op]
            if not ok: return False
    return True
