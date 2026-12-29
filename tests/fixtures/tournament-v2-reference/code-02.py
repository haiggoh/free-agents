# Reference solution for tasks-v2 code-02. Authored blind (prompt only) by gemini-3.8-flash via free:dispatch on 2026-12-20;
# it passes the task's hidden tests and is the base for the mutants in tests/test_tournament_v2_code.py.
def parse_csv_line(line: str) -> list[str]:
    fields: list[str] = []
    i = 0
    n = len(line)

    while True:
        if i < n and line[i] == '"':
            cur: list[str] = []
            j = i + 1
            closed = False
            while j < n:
                if line[j] == '"':
                    if j + 1 < n and line[j + 1] == '"':
                        cur.append('"')
                        j += 2
                    else:
                        closed = True
                        j += 1
                        break
                else:
                    cur.append(line[j])
                    j += 1

            if not closed:
                raise ValueError("Unclosed quoted field")

            if j < n:
                if line[j] != ',':
                    raise ValueError("Closing quote not followed by comma or end of line")
                fields.append("".join(cur))
                i = j + 1
            else:
                fields.append("".join(cur))
                break
        else:
            cur_unquoted: list[str] = []
            j = i
            while j < n and line[j] != ',':
                if line[j] == '"':
                    raise ValueError("Unexpected double quote in unquoted field")
                cur_unquoted.append(line[j])
                j += 1

            fields.append("".join(cur_unquoted))
            if j < n and line[j] == ',':
                i = j + 1
            else:
                break

    return fields
