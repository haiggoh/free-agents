"""The v2 CODE tasks: their hidden pytest graders must ACCEPT an independent correct solution and REJECT each solution that
breaks one rule the prompt states. Until 2026-12-20 only the accept side had ever been run (no reference solutions for v2
existed anywhere); several stated rules (an unterminated quote, tag-name length, component order/duplicates, ...) were
untested, so a solution ignoring them still scored 1.0. Each mutant is one targeted edit of the reference."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import pytest  # noqa: E402
import tournament_suite as ts  # noqa: E402

TASKS_V2 = os.path.join(HERE, "..", "config", "tournament-suite", "tasks-v2.json")
REF = os.path.join(HERE, "fixtures", "tournament-v2-reference")
BY = {t["id"]: t for t in json.load(open(TASKS_V2))}


def _ref(tid):
    return open(os.path.join(REF, tid + ".py")).read()


def _answer(src):
    return "```python\n" + src + "\n```"


# (task, label, old text, new text): each edit breaks exactly ONE rule stated in the task's prompt
MUTANTS = [
    ("code-01", "a count with a 0 digit is rejected", "if digits[0] == '0':", "if '0' in digits:"),
    ("code-01", "a zero count is accepted", 'if digits[0] == \'0\':\n                raise ValueError("Zero or malformed count")', "pass"),
    ("code-01", "only the first digit is the count", "while i < n and '0' <= s[i] <= '9':\n                i += 1", "if i < n:\n                i += 1"),
    ("code-01", "a trailing backslash is tolerated", 'if i + 1 >= n:\n                raise ValueError("Trailing backslash")\n            res.append', "if i + 1 >= n:\n                break\n            res.append"),
    ("code-02", "an unterminated quoted field is accepted", 'if not closed:\n                raise ValueError("Unclosed quoted field")', "pass"),
    ("code-02", "a quote may be followed by any character", "if line[j] != ',':", "if False:"),
    ("code-02", "a doubled quote is not collapsed", "cur.append('\"')", "cur.append('\"\"')"),
    ("code-02", "a quote inside an unquoted field is accepted", 'raise ValueError("Unexpected double quote in unquoted field")', "pass"),
    ("code-03", "tag names have no length limit", "1 <= len(name) <= 12", "1 <= len(name)"),
    ("code-03", "an empty tag name is a tag", "1 <= len(name) <= 12", "0 <= len(name) <= 12"),
    ("code-03", "uppercase letters are allowed", "('a' <= c <= 'z') or", "('a' <= c <= 'z') or ('A' <= c <= 'Z') or"),
    ("code-03", "a comment ends at the LAST -->", "end = text.find('-->', i + 4)", "end = text.rfind('-->')"),
    ("code-03", "an unclosed comment is ignored", 'raise ValueError("Unclosed comment")', "break"),
    ("code-04", "component order is not checked", "if cur_idx <= last_idx:", "if False:"),
    ("code-04", "a duplicate component is accepted", "if cur_idx <= last_idx:", "if cur_idx < last_idx:"),
    ("code-04", "T with no time component is accepted", "raise ValueError(\"'T' marker must be followed by at least one time component\")", "pass"),
    ("code-04", "year/month/day conversions are wrong", "* 2592000", "* 2678400"),
    ("code-04", "the P prefix is not required", "or not s.startswith('P')", "or False"),
]


@pytest.mark.parametrize("tid", ["code-01", "code-02", "code-03", "code-04"])
def test_the_independent_reference_passes_the_hidden_tests(tid):
    assert ts.grade(BY[tid], _answer(_ref(tid))) == (1.0, "ok")


@pytest.mark.parametrize("tid,label,old,new", MUTANTS, ids=[f"{m[0]}:{m[1]}" for m in MUTANTS])
def test_each_rule_breaking_mutant_is_rejected(tid, label, old, new):
    src = _ref(tid)
    assert src.count(old) >= 1, f"stale mutant anchor for {tid}: {label}"
    score, status = ts.grade(BY[tid], _answer(src.replace(old, new)))   # every occurrence: a rule may be checked at two sites
    assert score < 1.0, f"{tid} survived: {label}"
