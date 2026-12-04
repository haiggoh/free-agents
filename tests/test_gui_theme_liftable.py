#!/usr/bin/env python3
"""C1 liftable barrier: bin/fa_gui/theme/** must not import app internals.

Task C1 (plan 2026-12-02-nicegui-bugbash-parity-theme): the theme package is liftable —
copy bin/fa_gui/theme/ into any NiceGUI project and call install(). It may depend on
nicegui, the native shell (pywebview/AppKit, C4) and the stdlib ONLY; a dependency on
session_picker_model, picker_core, fa_gui.app or fa_gui.adapter would pin it to this app.

Planted positive (green-but-inert guard): the same scanner run over a fixture file that
imports picker_core MUST flag it — proves the scanner can fail. A scan over zero or clean
files proves nothing, so the real-tree leg also asserts the tree is non-empty.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "bin" / "fa_gui" / "theme"

FORBIDDEN = ("session_picker_model", "picker_core", "fa_gui.app", "fa_gui.adapter")
_FIXTURE = "import picker_core  # planted: the scanner must flag this file\n"


def _flagged(name: str) -> bool:
    return any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN)


def scan_forbidden_import(source: str, package: str = "") -> list[str]:
    """Forbidden modules imported by `source` (AST over import statements).

    `package` is the dotted package of the file, so RELATIVE imports resolve too:
    in bin/fa_gui/theme/, `from ..adapter import x` imports fa_gui.adapter.
    """
    hits: list[str] = []
    parts = package.split(".") if package else []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            hits += [a.name for a in node.names if _flagged(a.name)]
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                base: list[str] = []
                mod = node.module or ""
            else:
                if not parts:
                    continue  # relative import outside a package: not resolvable here
                base = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
                mod = node.module or ""
            resolved = ".".join(base + ([mod] if mod else []))
            if resolved and _flagged(resolved):
                hits.append(resolved)
            for a in node.names:  # `from fa_gui import app` imports fa_gui.app
                candidate = f"{resolved}.{a.name}" if resolved else a.name
                if _flagged(candidate):
                    hits.append(candidate)
    return hits


def test_theme_is_liftable(tmp_path):
    files = sorted(p for p in THEME.rglob("*.py") if "__pycache__" not in p.parts)
    assert files, "scan over zero theme files proves nothing — is the package missing?"
    for path in files:
        rel = path.relative_to(THEME.parent)          # e.g. fa_gui/theme/install.py
        package = ".".join(rel.with_suffix("").parts[:-1])
        hits = scan_forbidden_import(path.read_text(encoding="utf-8"), package=package)
        assert not hits, f"{rel}: liftable theme imports app internals: {hits}"

    fixture = tmp_path / "planted.py"
    fixture.write_text(_FIXTURE, encoding="utf-8")
    flagged = scan_forbidden_import(fixture.read_text(encoding="utf-8"))
    assert flagged == ["picker_core"], f"planted fixture not flagged: {flagged}"
