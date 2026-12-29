# Reference solution for tasks-v2 code-01. Authored blind (prompt only) by gemini-3.8-flash via free:dispatch on 2026-12-20;
# it passes the task's hidden tests and is the base for the mutants in tests/test_tournament_v2_code.py.
def decode_compact(s: str) -> str:
    i = 0
    n = len(s)
    res = []

    while i < n:
        c = s[i]
        if c == '\\':
            if i + 1 >= n:
                raise ValueError("Trailing backslash")
            res.append(s[i + 1])
            i += 2
        elif '0' <= c <= '9':
            start = i
            while i < n and '0' <= s[i] <= '9':
                i += 1
            digits = s[start:i]
            if digits[0] == '0':
                raise ValueError("Zero or malformed count")
            count = int(digits)
            if i >= n:
                raise ValueError("Digits with no following character")
            if s[i] == '\\':
                if i + 1 >= n:
                    raise ValueError("Trailing backslash")
                target = s[i + 1]
                i += 2
            else:
                target = s[i]
                i += 1
            res.append(target * count)
        else:
            res.append(c)
            i += 1

    return "".join(res)
