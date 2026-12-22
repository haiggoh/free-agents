#!/usr/bin/env bash
# setup-wsl-extensa.sh — one-shot Linux/WSL2 setup + hardware receipt for the extensa CUDA backend.
#
# Runs INSIDE Ubuntu (WSL2 or native) on an NVIDIA box. Each step is skipped when already done:
#   1. GPU check        nvidia-smi must see the card (WSL: the WINDOWS driver provides it)
#   2. CUDA toolkit     NVIDIA's apt repo (wsl-ubuntu on WSL) + cuda-toolkit; PATH added to ~/.bashrc;
#                       Blackwell (compute cap >= 12, RTX 50xx) refuses a toolkit older than 13
#   3. build prereqs    ninja-build g++ pkg-config liburing-dev libpcre2-dev git
#   4. engine build     install/install-backend.sh --backend cuda-extensa (gated by extensa-test)
#   5. models           download-models.sh --select extensa-qwen4-35b + its dflash2 drafter (~45 GB)
#   6. launch + probe   local-llm-hotswap.sh, one real generation, /metrics
# Everything printed is ALSO appended to the receipt file — bring that file back.
#
# Fetched on its own (curl -fsSLO, then bash it — not curl | bash) it clones free-agents into
# ~/free-agents first; run from a checkout, it uses that checkout.
#
# usage: setup-wsl-extensa.sh [--dry-run] [--skip-models] [--skip-launch] [--help]
#   --dry-run       print every action, change nothing (system checks still run read-only)
#   --skip-models   stop after the engine build (no 45 GB download)
#   --skip-launch   stop after the download (no server start, no generation)
# env:
#   FA_SETUP_RECEIPT   receipt file (default ~/extensa-task7-receipt-<UTC timestamp>.txt)
#   FA_SETUP_CHECKOUT  where to clone when run outside a checkout (default ~/free-agents)
#   FA_SETUP_REPO      clone URL (default https://github.com/haiggoh/free-agents.git)
# exit: 0 done (or dry-run plan); 1 a step refused — the message names the missing thing; 2 usage.

set -u
DRY=0 SKIP_MODELS=0 SKIP_LAUNCH=0 CAP=
for a in "$@"; do
  case "$a" in
    --help|-h) sed -n '2,/^# exit:/s/^# \{0,1\}//p' "$0"; exit 0 ;;
    --dry-run) DRY=1 ;;
    --skip-models) SKIP_MODELS=1 ;;
    --skip-launch) SKIP_LAUNCH=1 ;;
    *) echo "setup-wsl-extensa: unknown argument '$a' (try --help)" >&2; exit 2 ;;
  esac
done

RECEIPT="${FA_SETUP_RECEIPT:-$HOME/extensa-task7-receipt-$(date -u +%Y%m%dT%H%M%SZ).txt}"
log()  { printf '%s\n' "$*" | tee -a "$RECEIPT"; }
fail() { log "❌ $*"; log "(receipt so far: $RECEIPT)"; exit 1; }
# run CMD...: echo it, then execute unless --dry-run; output goes to the screen AND the receipt.
run() {
  log "\$ $*"
  [ "$DRY" = 1 ] && { log "  [dry-run] not executed"; return 0; }
  "$@" 2>&1 | tee -a "$RECEIPT"
  return "${PIPESTATUS[0]}"
}
# run_real CMD...: like run() but never dry-skips — for delegating to the repo's own tools WITH
# their own --dry-run flag appended. A separate function instead of the `DRY=0 run` prefix: that
# prefix persists after a function call in POSIX mode (POSIXLY_CORRECT) and would flip every
# later [ "$DRY" = 1 ] gate in this script.
run_real() {
  log "\$ $*"
  "$@" 2>&1 | tee -a "$RECEIPT"
  return "${PIPESTATUS[0]}"
}

[ "$(uname -s)" = Linux ] || [ "$DRY" = 1 ] || fail "this runs inside Linux/WSL Ubuntu, not $(uname -s) — on Windows open the Ubuntu app first"
command -v apt-get >/dev/null 2>&1 || [ "$DRY" = 1 ] || fail "apt-get not found — this script supports Ubuntu (incl. WSL Ubuntu)"
log "== extensa setup $(date -u +%FT%TZ)  dry-run=$DRY"

# 1. GPU ------------------------------------------------------------------------------------------
log "== 1. GPU"
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi 2>&1 | tee -a "$RECEIPT" >/dev/null
  cap_probe=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>&1 | head -1 | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
  case $cap_probe in
    ''|*[!0-9.]*) CAP=; CAP_ERR=$cap_probe ;;   # empty, or an error line — not a version
    *) CAP=$cap_probe ;;
  esac
  log "GPU: $(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null | head -1)  compute_cap=${CAP:-<query failed>}"
  [ -n "$CAP" ] || fail "nvidia-smi did not report a compute cap${CAP_ERR:+ — it said: \"$CAP_ERR\"} — check the Windows driver and 'wsl --update'"
else
  # --dry-run must plan on any host; a real run without nvidia-smi still refuses.
  [ "$DRY" = 1 ] && log "  [dry-run] nvidia-smi not found on this host; GPU checks skipped"
  [ "$DRY" = 1 ] || fail "nvidia-smi not found — on WSL install/update the NVIDIA driver on WINDOWS (never inside Ubuntu)"
fi

# 2. CUDA toolkit ---------------------------------------------------------------------------------
log "== 2. CUDA toolkit"
case ":$PATH:" in *":/usr/local/cuda/bin:"*) ;; *) [ -x /usr/local/cuda/bin/nvcc ] && PATH="/usr/local/cuda/bin:$PATH" ;; esac
if ! command -v nvcc >/dev/null 2>&1; then
  if grep -qi microsoft /proc/version 2>/dev/null; then distro=wsl-ubuntu
  else distro="ubuntu$(. /etc/os-release 2>/dev/null; echo "${VERSION_ID:-}" | tr -d .)"; fi
  key=cuda-keyring_1.1-1_all.deb
  tmp=$(mktemp -d)
  trap '[ -n "${tmp:-}" ] && rm -rf "$tmp"' EXIT
  run wget -q -O "$tmp/$key" "https://developer.download.nvidia.com/compute/cuda/repos/$distro/x86_64/$key" \
    || fail "could not fetch NVIDIA's apt keyring for '$distro' — check developer.nvidia.com/cuda/downloads for your distro"
  run sudo dpkg -i "$tmp/$key" || fail "dpkg -i $key failed"
  run sudo apt-get update || fail "apt-get update failed"
  # cuda-toolkit ONLY: 'cuda'/'cuda-drivers' would install a Linux driver over WSL's Windows passthrough.
  run sudo apt-get install -y cuda-toolkit || fail "apt-get install cuda-toolkit failed"
  PATH="/usr/local/cuda/bin:$PATH"
fi
if ! grep -q '/usr/local/cuda/bin' "$HOME/.bashrc" 2>/dev/null; then
  log "adding /usr/local/cuda/bin to PATH in ~/.bashrc"
  [ "$DRY" = 1 ] || printf '%s\n' '# CUDA toolkit (setup-wsl-extensa.sh)' \
    'export PATH=/usr/local/cuda/bin:$PATH' \
    'export LD_LIBRARY_PATH=/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}' >> "$HOME/.bashrc"
fi
# ${LD_LIBRARY_PATH:+:…} not ${LD_LIBRARY_PATH:-}: a trailing colon puts the CURRENT DIRECTORY on
# the dynamic linker's search path (ld.so treats "a:b:" as "a:b:."), a code-injection hazard.
export PATH LD_LIBRARY_PATH="/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
if [ "$DRY" = 1 ] && ! command -v nvcc >/dev/null 2>&1; then
  log "  [dry-run] nvcc would be installed above; version check skipped"
else
  NVCC=$(nvcc --version 2>&1) || fail "nvcc still not runnable after install"
  log "$NVCC"
  major=$(sed -n 's/.*release \([0-9][0-9]*\)\..*/\1/p' <<<"$NVCC" | head -1)
  # Blackwell (compute cap 12.x, RTX 50xx) needs CUDA 13+ per upstream extensa's README.
  if [ "${CAP%%.*}" -ge 12 ] 2>/dev/null && [ "${major:-0}" -lt 13 ]; then
    fail "CUDA $major is too old for this Blackwell GPU (compute cap $CAP) — extensa needs CUDA 13+; 'sudo apt-get install cuda-toolkit' pulls the newest"
  fi
fi

# 3. build prerequisites --------------------------------------------------------------------------
log "== 3. build prerequisites"
run sudo apt-get install -y ninja-build g++ pkg-config liburing-dev libpcre2-dev git python3 curl \
  || fail "apt-get install of the build prerequisites failed"

# the checkout: this script's own repo, or a fresh clone -----------------------------------------
here=$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd)
if [ -n "$here" ] && [ -x "$here/install-backend.sh" ]; then ROOT=$(dirname "$here")
else
  ROOT="${FA_SETUP_CHECKOUT:-$HOME/free-agents}"
  if [ -d "$ROOT/.git" ]; then run git -C "$ROOT" pull --ff-only || fail "git pull in $ROOT failed"
  else run git clone "${FA_SETUP_REPO:-https://github.com/haiggoh/free-agents.git}" "$ROOT" || fail "git clone failed"; fi
fi
log "free-agents checkout: $ROOT ($( [ -d "$ROOT/.git" ] && git -C "$ROOT" log --oneline -1 2>/dev/null))"
cd "$ROOT" 2>/dev/null || [ "$DRY" = 1 ] || fail "cannot enter $ROOT"

# 4. engine build ---------------------------------------------------------------------------------
log "== 4. engine build (promote gated by upstream's extensa-test)"
bdry=(); [ "$DRY" = 1 ] && bdry=(--dry-run)
if [ "$DRY" = 1 ] && [ ! -x ./install/install-backend.sh ]; then
  log "  [dry-run] (the real run clones $ROOT first) \$ ./install/install-backend.sh --backend cuda-extensa --extensa-version 0.7.0"
else
  run_real ./install/install-backend.sh --backend cuda-extensa --extensa-version 0.7.0 ${bdry[@]+"${bdry[@]}"} \
    || fail "the cuda-extensa build refused — its message above names the missing piece"
fi

# 5. models ---------------------------------------------------------------------------------------
[ "$SKIP_MODELS" = 1 ] && { log "== stopping after the build (--skip-models). Receipt: $RECEIPT"; exit 0; }
log "== 5. models (~45 GB)"
if [ "$DRY" = 1 ] && [ ! -x ./install/download-models.sh ]; then
  log "  [dry-run] (the real run clones $ROOT first) \$ ./install/download-models.sh --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2"
else
  run_real ./install/download-models.sh --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2 ${bdry[@]+"${bdry[@]}"} \
    || fail "model download failed — its message above says why"
fi

# 6. launch + one real generation -----------------------------------------------------------------
[ "$SKIP_LAUNCH" = 1 ] && { log "== stopping after the download (--skip-launch). Receipt: $RECEIPT"; exit 0; }
log "== 6. launch + probe"
if [ "$DRY" = 1 ]; then
  log "\$ ./bin/local-llm-hotswap.sh extensa-qwen4-35b ; curl /v1/chat/completions ; curl /metrics"
  log "  [dry-run] not executed"; log "== dry run complete — nothing was changed. Receipt: $RECEIPT"; exit 0
fi
out=$(./bin/local-llm-hotswap.sh extensa-qwen4-35b 2>&1); rc=$?
printf '%s\n' "$out" | tee -a "$RECEIPT"
[ "$rc" -eq 0 ] || fail "the extensa launch refused (exit $rc) — see the lines above"
PORT=$(sed -n 's/^SUCCESS_PORT=//p' <<<"$out" | tail -1)
ID=$(sed -n 's/^DISPATCH_MODEL=//p' <<<"$out" | tail -1)
[ -n "$PORT" ] || fail "the launcher printed no SUCCESS_PORT"
[ -n "$ID" ] || fail "the launcher printed no DISPATCH_MODEL"
log "\$ POST /v1/chat/completions (port $PORT, model $ID)"
gen=$(curl -sSf --max-time 600 "http://127.0.0.1:$PORT/v1/chat/completions" -H 'Content-Type: application/json' \
  -d '{"model":"'"$ID"'","messages":[{"role":"user","content":"Count from 1 to 20."}]}') \
  || fail "the generation request failed (curl exit $?) — is the server on port $PORT actually serving? (launcher output above)"
[ -n "$gen" ] || fail "the generation returned an empty response"
printf '%s\n' "$gen" | tee -a "$RECEIPT"; echo | tee -a "$RECEIPT"
log "\$ GET /metrics"
metrics=$(curl -sSf --max-time 60 "http://127.0.0.1:$PORT/metrics") \
  || log "⚠ /metrics failed (curl exit $?) — the generation evidence is in the receipt; metrics noted missing"
printf '%s\n' "${metrics:-}" | tee -a "$RECEIPT"; echo | tee -a "$RECEIPT"
log "== done. The server keeps running on port $PORT (it sleeps after 300 s idle)."
log "== Bring back this receipt: $RECEIPT"
