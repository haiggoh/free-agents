# Reference solution for tasks-v2 code-03. Authored blind (prompt only) by gemini-3.8-flash via free:dispatch on 2026-12-20;
# it passes the task's hidden tests and is the base for the mutants in tests/test_tournament_v2_code.py.
def extract_tags(text: str) -> list[str]:
    tags: list[str] = []
    i = 0
    n = len(text)

    while i < n:
        if text[i:i + 4] == '<!--':
            end = text.find('-->', i + 4)
            if end == -1:
                raise ValueError("Unclosed comment")
            i = end + 3
        elif text[i] == '<':
            end = text.find('>', i + 1)
            if end == -1:
                raise ValueError("Unclosed tag")
            name = text[i + 1:end]
            if 1 <= len(name) <= 12 and all(
                ('a' <= c <= 'z') or ('0' <= c <= '9') for c in name
            ):
                tags.append(name)
                i = end + 1
            else:
                raise ValueError(f"Invalid tag: <{name}>")
        elif text[i] == '>':
            raise ValueError("Unexpected '>'")
        else:
            i += 1

    return tags
