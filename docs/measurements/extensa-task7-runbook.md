# Task 7 runbook — extensa CUDA hardware receipt (WSL2, RTX 5070 laptop)

**No Claude Code needed on the laptop.** This runbook is copy-paste shell: run it manually in a
WSL terminal, save the printed outputs into a text file, and bring that file back (the receipt doc
gets written from it afterwards — here or by any session). Everything downloads from the internet
(GitHub, Ubuntu apt, NVIDIA, HuggingFace) — **nothing is transferred from another machine.**

**Shortcut — steps 0–4 in one script.** Once WSL2 + Ubuntu exist (Step -1) and the Windows NVIDIA
driver is current, run this INSIDE Ubuntu; it installs the CUDA toolkit + prerequisites, builds,
downloads, launches, probes, and writes everything into one receipt file to bring back:

```bash
curl -fsSLO https://raw.githubusercontent.com/haiggoh/free-agents/main/install/setup-wsl-extensa.sh
bash setup-wsl-extensa.sh            # add --dry-run first to see the plan
```

(Download, then run — never `curl | bash`: a step that reads stdin would swallow the rest of the script.)
Step 5 (`bench_ab.py`) stays manual.

## Step -1 — one-time Windows setup (skip what already answers)

In an **admin** PowerShell on Windows — the easy path is the repo's bootstrap script (detects
WSL, refuses loudly naming anything missing, installs the in-WSL CUDA toolkit, prints the
receipt lines):

```powershell
git clone https://github.com/haiggoh/free-agents.git; cd free-agents
powershell -ExecutionPolicy Bypass -File install\setup-wsl-cuda.ps1        # -DryRun to plan first
```

Manual equivalent, if you prefer to see each step:

```powershell
wsl --status     # already set up? "WSL version: …" + a distro means skip to Step 0
wsl --install    # not set up: installs WSL2 + Ubuntu; REBOOT when it asks
```

After the reboot open Ubuntu, create the user, then update the NVIDIA driver **on Windows**
(GeForce/Studio driver — it carries the WSL GPU support), and install the CUDA **toolkit** inside
WSL per NVIDIA's WSL guide (developer.nvidia.com/cuda/wsl-download — the repo + `cuda-toolkit-12-x`
metapackage; Ubuntu's stock `nvidia-cuda-toolkit` can be too old for a C++20 build). Then prove
the passthrough from INSIDE WSL:

```bash
nvidia-smi       # must print the 5070 — this line goes into the receipt
```

Plan: `docs/superpowers/plans/2026-12-15-extensa-cuda-backend.md` Task 7. This runbook makes that
step mechanical: every command is copy-paste, every receipt line is quoted output, and every
failure has an honest recording path. No doc may say "measured" until this receipt exists —
until then the figure is "per upstream README" (their RTX 5060 laptop, 137–166 tok/s decode,
5,659 tok/s prefill).

## Step 0 — feasibility (before building anything)

```bash
nvidia-smi        # GPU model, driver, CUDA version — goes into the receipt verbatim
df -h ~           # need ~55 GB free: 44 GB model + 0.8 GB drafter + build + clone
nvcc --version    # CUDA toolkit must be installed INSIDE WSL (the Windows driver is not enough)
```

Record `nvidia-smi`'s header lines now. **If the model cannot fit the GPU** (the engine reports
its load need; the checkpoint is NVFP4 35B-A3B — compare against your free VRAM), stop: the
receipt records "premise fails on this host" with the printed numbers and nothing else. That is a
valid Task-7 outcome — the plan's speed premise was authored for a named host and hardware may
disagree.

## Step 1 — get free-agents, build the engine

```bash
# the repo alone is enough for this runbook (no Claude Code / plugin install needed):
git clone https://github.com/haiggoh/free-agents.git
cd free-agents

# prereqs (the installer refuses naming any that are missing — nothing is probed twice):
sudo apt-get install -y ninja-build g++ pkg-config liburing-dev libpcre2-dev git

# the source build; promote is gated by upstream's extensa-test (expect 127/127):
./install/install-backend.sh --backend cuda-extensa --extensa-version 0.7.0
```

Quote the `extensa-test` line for the receipt. A failed build's refusal names the missing
package — install it and re-run; do not skip the gate.

## Step 2 — models (through free-agents, not by hand)

```bash
./install/download-models.sh --select extensa-qwen4-35b --select extensa-qwen4-35b-dflash2
# fetches the model (44 GB) + its dflash2 drafter (0.8 GB); a bare run opens the interactive picker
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
