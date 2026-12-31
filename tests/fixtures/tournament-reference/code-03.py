import re
def evaluate_expr(expr):
    toks = re.findall(r"\d+|//|[-+*()]|\S", expr)
    if not toks: raise ValueError("empty")
    pos = 0
    def peek(): return toks[pos] if pos < len(toks) else None
    def take():
        nonlocal pos; t = peek(); pos += 1; return t
    def atom():
        t = take()
        if t is None: raise ValueError("eof")
        if t == "-": return -atom()
        if t == "(":
            v = add()
            if take() != ")": raise ValueError("paren")
            return v
        if t.isdigit(): return int(t)
        raise ValueError(t)
    def mul():
        v = atom()
        while peek() in ("*", "//"):
            op = take(); r = atom(); v = v * r if op == "*" else v // r
        return v
    def add():
        v = mul()
        while peek() in ("+", "-"):
            op = take(); r = mul(); v = v + r if op == "+" else v - r
        return v
    v = add()
    if pos != len(toks): raise ValueError("trailing")
    return v
