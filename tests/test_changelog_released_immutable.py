"""Released CHANGELOG sections are immutable (12-26: two silent mis-merges in one night deleted
shipped sections; one would have dropped three releases from the notes).

Compares every ``## [x.y.z]`` section of the NEWEST tag's CHANGELOG.md with the working copy.
A deliberate edit of released notes (e.g. a vendor-name scrub) must be named explicitly:
FA_CHANGELOG_ALLOW_RELEASED_EDIT="0.79.1,0.79.2" — a version that is not released aborts.
Drafted by a free dispatch (Gemini 3.8 Flash), reviewed and extended by the coordinator.
"""
from __future__ import annotations

import os

import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CHANGELOG = REPO / "CHANGELOG.md"

_RELEASED_HEADER_RE = re.compile(r"^## \[(\d+\.\d+\.\d+)\]")
_GIT_TIMEOUT_SECONDS = 20


def released_sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current_version: str | None = None
    buf: list[str] = []

    def flush() -> None:
        if current_version is None:
            return
        while buf and not buf[-1].strip():
            buf.pop()
        sections[current_version] = "\n".join(buf)

    for line in text.splitlines():
        if line.startswith("## ["):
            flush()
            buf.clear()
            match = _RELEASED_HEADER_RE.match(line)
            if match:
                current_version = match.group(1)
                buf.append(line)
            else:
                current_version = None
        elif current_version is not None:
            buf.append(line)

    flush()
    return sections


def _run_git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(REPO), *args],
        text=True,
        encoding="utf-8",
        timeout=_GIT_TIMEOUT_SECONDS,
        capture_output=True,
    )


def newest_tag_changelog() -> str | None:
    try:
        probe = _run_git("rev-parse", "--git-dir")
    except (FileNotFoundError, OSError):
        return None
    if probe.returncode != 0:
        return None

    tag_list = _run_git("tag", "--list", "v*", "--sort=-v:refname")
    if tag_list.returncode != 0:
        raise AssertionError(f"git tag failed: {tag_list.stderr.strip()}")

    tags = [line.strip() for line in tag_list.stdout.splitlines() if line.strip()]
    if not tags:
        raise AssertionError("no release tags found")

    newest_tag = tags[0]
    show = _run_git("show", f"{newest_tag}:CHANGELOG.md")
    if show.returncode != 0:
        raise AssertionError(
            f"failed to read CHANGELOG.md from {newest_tag}: {show.stderr.strip()}"
        )
    return show.stdout


def missing_or_changed(old: dict[str, str], cur: dict[str, str]) -> list[str]:
    problems: list[str] = []
    for v, old_text in old.items():
        if v not in cur:
            problems.append(
                f"released section [{v}] is missing from CHANGELOG.md (a mis-merge?) — restore it from the tag"
            )
        elif cur[v] != old_text:
            problems.append(
                f"released section [{v}] was altered — released notes are immutable; restore it from the tag"
            )
    return problems


def test_released_sections_survive() -> None:
    tag_text = newest_tag_changelog()
    if tag_text is None:
        pytest.skip("not a git checkout")

    old = released_sections(tag_text)
    assert old, "parsed 0 released sections from the tag"

    cur = released_sections(CHANGELOG.read_text(encoding="utf-8"))
    allow = {v.strip() for v in os.environ.get("FA_CHANGELOG_ALLOW_RELEASED_EDIT", "").split(",")
             if v.strip()}
    unknown = allow - set(old)
    assert not unknown, f"FA_CHANGELOG_ALLOW_RELEASED_EDIT names unreleased versions: {sorted(unknown)}"
    problems = missing_or_changed({v: t for v, t in old.items() if v not in allow}, cur)
    assert not problems, "\n".join(problems)


def test_parser_known_bad() -> None:
    sample = (
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "- Work in progress\n\n"
        "## [1.2.0] - 2026-02-01\n\n"
        "- Added feature B\n\n\n"
        "## [1.1.0] - 2026-01-01\n\n"
        "- Added feature A\n\n"
    )
    old = released_sections(sample)
    assert set(old) == {"1.2.0", "1.1.0"}

    cur = dict(old)
    del cur["1.1.0"]

    problems = missing_or_changed(old, cur)
    assert len(problems) == 1
    assert "[1.1.0]" in problems[0]
