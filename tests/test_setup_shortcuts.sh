#!/usr/bin/env bash
# test_setup_shortcuts.sh — the alias installer must actually WRITE the block, stay idempotent,
# and preserve the rc file's mode.
#
# WHY: during the 2026-09-10 role-alias rewrite the block-assembly edit accidentally removed the
# `touch`/`printf >>` write steps. The installer still printed "✓ local-* aliases written to ..."
# and exited 0 while creating no file at all. Success text is not evidence; only the file is.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pass=0 fail=0
ok(){ printf '  ✓ %s\n' "$1"; pass=$((pass+1)); }
bad(){ printf '  ✗ %s\n' "$1"; fail=$((fail+1)); }

H="$(mktemp -d)"; trap 'rm -rf "$H"' EXIT
run(){ HOME="$H" SHELL=/bin/zsh bash "$REPO/install/setup-shortcuts.sh" >/dev/null 2>&1; }

echo "setup-shortcuts.sh:"
run || bad "installer exited non-zero"
RC="$H/.zshrc"

# 1. The file must EXIST and CONTAIN the block — the bug was a happy exit with no write.
if [ -f "$RC" ]; then ok "the rc file is actually created"; else bad "no rc file was written"; fi

# 0.67.5: the PATH commands — csl plus the free-agents / free-agent aliases of it
for c in csl free-agents free-agent; do
  if [ -L "$H/.local/bin/$c" ] && [ "$(readlink "$H/.local/bin/$c")" = "$REPO/bin/csl" ]; then
    ok "$c symlinked to bin/csl"
  else
    bad "$c symlink missing or wrong target"
  fi
done
if grep -qF "# >>> local-agents aliases" "$RC" 2>/dev/null; then ok "opening fence present"; else bad "opening fence missing"; fi
if grep -qF "# <<< local-agents aliases <<<" "$RC" 2>/dev/null; then ok "closing fence present"; else bad "closing fence missing"; fi

# 2. Every advertised alias must be present (the help text and the block must not drift apart).
#    local-dispatch was renamed to lk / lowkey (lowkey-cli.py) in 0.18.3; the old name must NOT come back.
for a in local-menu local-operator local-fast local-xhigh local-thinking local-validator \
         local-window lk lowkey local-roles local-disk local-logs; do
  if grep -qE "^alias $a=" "$RC"; then ok "alias $a written"; else bad "alias $a MISSING from the block"; fi
done
if grep -qE '^alias local-dispatch=' "$RC"; then bad "retired alias local-dispatch is still written"   ; else ok "retired alias local-dispatch is not written"; fi
# Every alias value must be QUOTED, so an install path with a space still yields one word.
if grep -E '^alias [a-z-]+=' "$RC" | grep -vqE '^alias [a-z-]+="'; then
  bad "an alias value is unquoted: $(grep -E '^alias [a-z-]+=' "$RC" | grep -vE '^alias [a-z-]+="' | head -1)"
else
  ok "every alias value is quoted"
fi

# 3. Session aliases must name ROLES, not a hardcoded model — that is the whole point of the
#    rewrite, and a regression would be silent (the alias would still work, on a stale model).
grep -qE '^alias local-operator=.*launch-claude-agent\.sh operator"?$' "$RC" \
  && ok "local-operator targets the ROLE, not a model name" \
  || bad "local-operator does not target a role"
# The model-name heuristic judges the alias's ARGUMENTS, not the installer's absolute path: a
# checkout at a path containing a family substring (measured 2026-12-16: worktree named
# fa-llamacpp-manifest — "llama" self-matched the BIN prefix and failed every run there, while
# the canonical checkout passed) must not read as a hardcoded model.
args_only="$(sed "s|$REPO/bin/launch-claude-agent.sh||" "$RC")"
if grep -qE '^alias local-(operator|fast|xhigh|thinking|validator)=.*(qwen|deepseek|llama|gemma|kat)' <<<"$args_only"; then
  bad "a session alias still hardcodes a MODEL name"
else
  ok "no session alias hardcodes a model name"
fi

# 4. Idempotent: a second run must not duplicate the block.
run
n="$(grep -cF "# >>> local-agents aliases" "$RC")"
if [ "$n" = "1" ]; then ok "re-running does not duplicate the block"; else bad "block appears $n times after 2 runs"; fi

# 5. Mode preserved EXACTLY. Use a distinctive mode (640), not 600: `mktemp` itself creates 600,
#    so a redirect-and-move bug that recreates the file coincidentally yields 600 and a 600-based
#    assertion passes while the inode was in fact replaced. Verified by mutation: swapping the
#    in-place `cat >` for `mv` survived a 600 check and is caught by this one.
chmod 640 "$RC"; run
m="$(stat -f '%Lp' "$RC")"
if [ "$m" = "640" ]; then ok "rc file mode preserved exactly (640)"; else bad "rc mode changed 640 -> $m"; fi

# 6. The emitted block must be valid shell.
if zsh -n "$RC" 2>/dev/null; then ok "emitted rc parses under zsh"; else bad "emitted rc is not valid zsh"; fi

echo
echo "passed=$pass failed=$fail"
[ "$fail" -eq 0 ]
