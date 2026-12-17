# Task 7 runbook — extensa CUDA hardware receipt (WSL2, RTX 5070 laptop)

Plan: `docs/superpowers/plans/2026-12-15-extensa-cuda-backend.md` Task 7. This runbook makes that
step mechanical: every command is copy-paste, every receipt line is quoted output, and every
failure has an honest recording path. No doc may say "measured" until this receipt exists —
until then the figure is "per upstream README" (their RTX 5060 laptop, 137–166 tok/s decode,
5,659 tok/s prefill).

## Step 0 — feasibility (before building anything)

```bash
nvidia-smi        # GPU model, driver, CUDA version — goes into the receipt verbatim
df -h ~           # need ~55 GB free: 44 GB model + 2 GB drafter + build + clone
nvcc --version    # CUDA toolkit must be installed INSIDE WSL (the Windows driver is not enough)
```

Record `nvidia-smi`'s header lines now. **If the model cannot fit the GPU** (the engine reports
its load need; the checkpoint is NVFP4 35B-A3B — compare against your free VRAM), stop: the
receipt records "premise fails on this host" with the printed numbers and nothing else. That is a
valid Task-7 outcome — the plan's speed premise was authored for a named host and hardware may
disagree.

## Step 1 — install free-agents and build the engine

```bash
# free-agents 0.87.0 or newer:
curl -LO https://github.com/haiggoh/free-agents/releases/latest/download/install-free-agents.sh
bash install-free-agents.sh

# prereqs (the installer refuses naming any that are missing — nothing is probed twice):
sudo apt-get install -y ninja-build g++ pkg-config liburing-dev libpcre2-dev git

# the source build; promote is gated by upstream's extensa-test (expect 127/127):
./install/install-backend.sh --backend cuda-extensa --extensa-version 0.7.0
```

Quote the `extensa-test` line for the receipt. A failed build's refusal names the missing
package — install it and re-run; do not skip the gate.

## Step 2 — models (through free-agents, not by hand)

```bash
./install/download-models.sh     # fetches extensa-qwen4-35b (44 GB) + its dflash2 drafter (2 GB)
```

The two `la_register` lines ship in `config/config.example.sh` (the fallback config a fresh
install uses), so no manual registration is needed. The hotswap finds the drafter as the model
dir's `-dflash2` sibling.

## Step 3 — launch through free-agents (never by hand)

```bash
./bin/local-llm-hotswap.sh extensa-qwen4-35b
```

Expect the extensa branch's banner and `SUCCESS_PORT=<port>`. Note the served (spoofed) id it
prints. `--dflash <dir> --host 127.0.0.1 --idle-sleep 300` are added by the branch itself.

## Step 4 — one real generation + metrics

```bash
curl -s http://127.0.0.1:$PORT/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model":"'"$SPOOF_ID"'","messages":[{"role":"user","content":"Count from 1 to 20."}]}'
curl -s http://127.0.0.1:$PORT/metrics > /tmp/extensa-metrics.txt
```

Save both outputs raw — the receipt quotes printed numbers, never retyped ones.

## Step 5 — the A/B comparison (upstream's method, not ours)

`bench_ab.py` comes with the source clone (`cuda-backends/cuda-extensa-0.7.0/src/tools/`).
Paired A/B/B/A, `--aa` noise floor FIRST, per upstream's own documentation in that tool.
Record both sides' printed tables.

## Step 6 — the receipt

Write `docs/measurements/2026-12-XX-extensa-cuda.md`: GPU model, driver/CUDA (step 0), the
`extensa-test` line, tok/s + prefill from the metrics and from `bench_ab.py`, ctx used —
**quote the printed numbers**. Commit + push. Only then may `docs/CUDA.md` and the catalog
say "measured".

## Stop rule (plan Step 4)

Measured speed **< 50% of upstream's claim for the same GPU class** → STOP, report, do not
update any doc to "measured". The claim then stays "per upstream README, unverified on our
hardware" and the backend stays labelled experimental.
