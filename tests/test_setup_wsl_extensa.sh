#!/usr/bin/env bash
# tests/test_setup_wsl_extensa.sh — install/setup-wsl-extensa.sh against stubbed system commands.
# Every system tool (uname, nvidia-smi, nvcc, sudo, apt-get, wget, dpkg) and the three free-agents
# entry points are stubs that RECORD their argv, so the test asserts what the script would run —
# nothing is installed, downloaded or launched. Run: bash tests/test_setup_wsl_extensa.sh
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
pass=0 fail=0
ok()  { pass=$((pass+1)); echo "  ✓ $1"; }
bad() { fail=$((fail+1)); echo "  ✗ $1"; }

S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
mkdir -p "$S/repo/install" "$S/repo/bin" "$S/stub" "$S/home"
cp "$ROOT/install/setup-wsl-extensa.sh" "$S/repo/install/"
CALLS="$S/calls.log"
stub() { printf '#!/usr/bin/env bash\necho "%s $*" >> "%s"\n%s\n' "$1" "$CALLS" "${2:-}" > "$3"; chmod +x "$3"; }
for t in sudo wget dpkg apt-get git curl; do
  case "$t" in sudo) body='"$@"' ;; curl) body='echo {}' ;; *) body='' ;; esac
  stub "$t" "$body" "$S/stub/$t"
done
stub uname 'echo "${FAKE_UNAME:-Linux}"' "$S/stub/uname"
stub nvidia-smi 'case "$*" in *compute_cap*) if [ -n "${FAKE_CAP_ERR:-}" ]; then echo "$FAKE_CAP_ERR" >&2; else echo "${FAKE_CAP:-12.0}"; fi;; *name,memory*) echo "RTX 5070 Laptop, 8151 MiB, 620.85";; *) echo "NVIDIA-SMI fake";; esac' "$S/stub/nvidia-smi"
stub install-backend.sh '' "$S/repo/install/install-backend.sh"
stub download-models.sh '' "$S/repo/install/download-models.sh"
stub hotswap 'echo SUCCESS_PORT=1; echo DISPATCH_MODEL=fake-id' "$S/repo/bin/local-llm-hotswap.sh"
mknvcc() { stub nvcc "echo \"Cuda compilation tools, release $1.0, V$1.0.1\"" "$S/stub/nvcc"; }

# hermetic_env (the repo's ONE spawn helper, tests/lib/hermetic_env.sh) replaces bare
# `env -i` — test_hermetic_env's scan fails any bare site outside the helper. KEY=VAL
# args before the command override the fenced defaults; the caller's "$@" are KEY=VAL
# too, so they land in the helper's prelude exactly as they did under the previous bare-env form.
. "$ROOT/tests/lib/hermetic_env.sh"
run() { : > "$CALLS"; hermetic_env HOME="$S/home" PATH="$S/stub:/usr/bin:/bin" FA_SETUP_RECEIPT="$S/receipt.txt" \
          "$@" bash "$S/repo/install/setup-wsl-extensa.sh" ${ARGS:-}; }
called() { grep -q -- "$1" "$CALLS"; }

echo "setup-wsl-extensa.sh"
out=$(ARGS=--help run 2>&1); rc=$?
[ "$rc" -eq 0 ] && grep -q 'usage: setup-wsl-extensa.sh' <<<"$out" && [ ! -s "$CALLS" ] \
  && ok "--help prints usage and runs nothing" || bad "--help (rc=$rc): $out"

out=$(ARGS=--bogus run 2>&1); rc=$?
[ "$rc" -eq 2 ] && [ ! -s "$CALLS" ] && ok "unknown flag exits 2 before doing anything" || bad "unknown flag rc=$rc"

out=$(ARGS='' run FAKE_UNAME=Darwin 2>&1); rc=$?
[ "$rc" -eq 1 ] && grep -q 'inside Linux' <<<"$out" && ! called sudo \
  && ok "refuses outside Linux, naming why" || bad "non-Linux refusal rc=$rc: $(tail -2 <<<"$out")"

rm -f "$S/stub/nvcc"; out=$(ARGS=--dry-run run 2>&1); rc=$?
if [ "$rc" -eq 0 ] && ! called 'sudo' && ! called 'wget' && called 'install-backend.sh --backend cuda-extensa --extensa-version 0.7.0 --dry-run' \
   && called 'download-models.sh --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2 --dry-run' \
   && ! called hotswap && [ ! -e "$S/home/.bashrc" ]; then ok "--dry-run: no sudo/wget/.bashrc, delegates' own --dry-run, no launch"
else bad "dry-run (rc=$rc): calls=$(tr '\n' ';' < "$CALLS")"; fi

mknvcc 12; out=$(ARGS='' run 2>&1); rc=$?
[ "$rc" -eq 1 ] && grep -q 'too old for this Blackwell' <<<"$out" && ! called 'apt-get install' \
  && ok "Blackwell + CUDA 12 refuses before installing anything" || bad "cuda-12 gate rc=$rc: $(tail -2 <<<"$out")"

mknvcc 12; out=$(ARGS='' run FAKE_CAP=8.9 2>&1); rc=$?
[ "$rc" -eq 0 ] && ok "pre-Blackwell (cap 8.9) accepts CUDA 12" || bad "cap 8.9 + cuda 12 rc=$rc: $(tail -2 <<<"$out")"

rm -f "$S/stub/nvcc"; out=$(ARGS='' run 2>&1); rc=$?
called 'wget -q -O' && called 'apt-get install -y cuda-toolkit' && ! called 'install -y cuda ' && ! called cuda-drivers \
  && ok "no nvcc: installs cuda-toolkit from NVIDIA's repo (never cuda/cuda-drivers)" || bad "toolkit install: $(tr '\n' ';' < "$CALLS")"

mknvcc 13; rm -f "$S/home/.bashrc"; out=$(ARGS='' run 2>&1); rc=$?; ARGS='' run >/dev/null 2>&1
if [ "$rc" -eq 0 ] && called 'install-backend.sh --backend cuda-extensa --extensa-version 0.7.0' && ! called '--dry-run' \
   && called hotswap && grep -q 'SUCCESS_PORT=1' "$S/receipt.txt" && [ "$(grep -c '/usr/local/cuda/bin' "$S/home/.bashrc")" -eq 1 ]; then
  ok "full run: build, download, launch, receipt; PATH line added once across two runs"
else bad "full run (rc=$rc): $(tail -3 <<<"$out")"; fi

ARGS=--skip-models run >/dev/null 2>&1; rc=$?
[ "$rc" -eq 0 ] && called install-backend.sh && ! called download-models.sh && ok "--skip-models stops after the build" || bad "--skip-models rc=$rc"

# --- QC-dispatch cases (2026-12-21): standalone dry-run, skip-launch, curl/ID checks, LD shape, no-nvidia-smi dry-run ---
ARGS=--skip-launch run >/dev/null 2>&1; rc=$?
[ "$rc" -eq 0 ] && called download-models.sh && ! called hotswap \
  && ok "--skip-launch stops after the download" || bad "--skip-launch rc=$rc"

stub hotswap 'echo SUCCESS_PORT=2' "$S/repo/bin/local-llm-hotswap.sh"
out=$(ARGS='' run 2>&1); rc=$?
[ "$rc" -eq 1 ] && grep -q 'DISPATCH_MODEL' <<<"$out" \
  && ok "a launcher that prints no DISPATCH_MODEL refuses" || bad "missing-DISPATCH_MODEL rc=$rc: $(tail -2 <<<"$out")"
stub hotswap 'echo SUCCESS_PORT=1; echo DISPATCH_MODEL=fake-id' "$S/repo/bin/local-llm-hotswap.sh"

stub curl 'exit 7' "$S/stub/curl"
out=$(ARGS='' run 2>&1); rc=$?
[ "$rc" -eq 1 ] && grep -q 'generation request failed' <<<"$out" \
  && ok "a failed generation curl refuses (never reports done)" || bad "curl-failure rc=$rc: $(tail -2 <<<"$out")"
stub curl 'echo {}' "$S/stub/curl"

rm -f "$S/home/.bashrc"; out=$(ARGS='' run 2>&1)
grep -q 'export LD_LIBRARY_PATH=/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}' "$S/home/.bashrc" \
  && ! grep -q 'lib64:${LD_LIBRARY_PATH:-}' "$S/home/.bashrc" \
  && ok "bashrc LD_LIBRARY_PATH has no trailing-colon cwd entry" || bad "bashrc LD shape: $(grep LD_LIBRARY_PATH "$S/home/.bashrc" 2>/dev/null)"

mv "$S/stub/nvidia-smi" "$S/nvidia-smi.bak"
out=$(ARGS=--dry-run run 2>&1); rc=$?
[ "$rc" -eq 0 ] && grep -q 'GPU checks skipped' <<<"$out" \
  && ok "--dry-run without nvidia-smi still plans (GPU checks skipped)" || bad "no-nvidia-smi dry-run rc=$rc: $(tail -2 <<<"$out")"
mv "$S/nvidia-smi.bak" "$S/stub/nvidia-smi"

out=$(ARGS='' run FAKE_CAP_ERR='NVIDIA-SMI has failed because it could not communicate with the driver' 2>&1); rc=$?
[ "$rc" -eq 1 ] && grep -q 'could not communicate' <<<"$out" \
  && ok "a failed compute_cap query reports the probe's real error, not bare no-GPU" \
  || bad "cap-error reporting rc=$rc: $(tail -2 <<<"$out")"

rm -f "$S/repo/install/install-backend.sh"
out=$( cd "$S/home" && ARGS=--dry-run run FA_SETUP_CHECKOUT="$S/no-repo" 2>&1 ); rc=$?
[ "$rc" -eq 0 ] && ! called 'install-backend.sh' && ! called 'git clone' \
  && ok "standalone --dry-run plans the clone, runs nothing, exits 0" \
  || bad "standalone dry-run rc=$rc: $(tail -2 <<<"$out")"
stub install-backend.sh '' "$S/repo/install/install-backend.sh"

echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
