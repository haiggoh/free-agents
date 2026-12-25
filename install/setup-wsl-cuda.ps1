<#
setup-wsl-cuda.ps1 — one-time Windows bootstrap for the extensa CUDA backend (plan Task 7).

Prepares a plain Windows box for free-agents' bash installer, which cannot run in PowerShell:
1. the NVIDIA driver (CHECKED on Windows, never installed — get it from nvidia.com; checked
   BEFORE anything is installed so an unsupported box is refused without side effects)
2. WSL2 itself (installs it if missing; needs admin + a reboot)
3. the CUDA toolkit inside WSL (installs via NVIDIA's WSL repo if missing)
4. the build prerequisites inside WSL (ninja-build g++ pkg-config liburing-dev libpcre2-dev git)

Then it prints the receipt lines Task 7's Step 0 needs and points at the runbook. Detection
inside WSL and the receipt proper are re-done by the repo's own bin/la-hw-detect.sh after the
clone — this script does not duplicate it.

usage (from PowerShell):
  powershell -ExecutionPolicy Bypass -File install\setup-wsl-cuda.ps1 [-Help] [-DryRun] [-CudaPackage <name>]

switches:
  -Help             print this text and exit (never touches the system)
  -DryRun           print every action with [DRY-RUN], change nothing, exit 0
  -CudaPackage <n>  the apt metapackage for the in-WSL toolkit, cuda-toolkit-<major>-<minor> only
                    (default: cuda-toolkit-13-0 — upstream extensa needs CUDA 13.0+ for Blackwell).
                    The Windows driver must be >= 580 for 13.x, >= 570 for 12.x; the script checks.

exit codes: 0 ready (or dry-run plan); 1 blocked (admin/reboot/driver/OS) — the refusal
always names the exact missing thing.
#>
param(
    [switch]$Help,
    [switch]$DryRun,
    [ValidatePattern('^cuda-toolkit-[0-9]+-[0-9]+$')]
    [string]$CudaPackage = "cuda-toolkit-13-0"
)

$ErrorActionPreference = "Stop"

if ($Help) {
    # print the comment-based help verbatim
    $inHelp = $false
    foreach ($line in Get-Content $PSCommandPath) {
        if ($line -match '^<#') { $inHelp = $true; continue }
        if ($line -match '^#>') { break }
        if ($inHelp -and $line -notmatch '^#\s?$') { $line -replace '^#\s?','' | Write-Host }
    }
    exit 0
}

function Say($msg) { Write-Host "setup-wsl-cuda: $msg" }
function Fail($msg) { Write-Host "setup-wsl-cuda: BLOCKED — $msg" -ForegroundColor Red; exit 1 }
function WslBash([string]$cmd, [switch]$AsRoot) {
    if ($AsRoot) { return wsl -u root -- bash -c $cmd }
    return wsl -- bash -c $cmd
}

# 0. this runs on Windows only — refuse loudly anywhere else
if ($env:OS -ne "Windows_NT") { Fail "this script runs on Windows (PowerShell); on macOS/Linux follow docs/measurements/extensa-task7-runbook.md directly" }

# 1. NVIDIA driver on Windows (checked, never installed) — BEFORE any mutation: a box whose
#    driver can never run CUDA must not be sent to download WSL (review finding 1)
$nvsmi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
if (-not $nvsmi) { Fail "no nvidia-smi on Windows — install the NVIDIA GeForce/Studio driver from nvidia.com/drivers first (it carries the WSL GPU support); then re-run" }
$driverLine = (nvidia-smi --query-gpu=name,driver_version --format=csv,noheader) 2>$null
Say "GPU (Windows side): $driverLine"
# the driver floor follows the toolkit (this repo's DRIVER_TO_CUDA: 580 -> CUDA 13.0, 570 -> 12.8). Unreadable
# output is a failure, never a pass; with several GPUs the first line decides.
$minDriver = if ($CudaPackage -match '^cuda-toolkit-13-') { 580 } else { 570 }
$driverVer = ("$(@($driverLine)[0])" -split ',')[-1].Trim()
if ($driverVer -notmatch '^(\d+)\.\d+') { Fail "cannot read the NVIDIA driver version from nvidia-smi (got '$driverLine') — reinstall the driver from nvidia.com/drivers, then re-run" }
if ([int]$Matches[1] -lt $minDriver) { Fail "NVIDIA driver $driverVer is older than the $minDriver that $CudaPackage needs — update it from nvidia.com/drivers (then re-run); the toolkit would install but fail at run time" }

# 2. WSL2
try { wsl.exe --status *> $null; $wslOk = ($LASTEXITCODE -eq 0) } catch { $wslOk = $false }
if (-not $wslOk) {
    # a dry run changes nothing, so it needs no elevation and ends here: the later steps can only be
    # planned once WSL exists
    if ($DryRun) { Say "[DRY-RUN] would run: wsl --install  (needs an ADMIN PowerShell; a REBOOT follows; re-run this script afterwards to plan the remaining steps)"; exit 0 }
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { Fail "WSL is not installed and this shell is not elevated — open an ADMIN PowerShell and re-run (wsl --install needs it)" }
    Say "WSL missing — installing (this downloads WSL2 + Ubuntu; a REBOOT is required)"
    wsl --install
    if ($LASTEXITCODE -ne 0) { Fail "wsl --install exited $LASTEXITCODE — see the output above" }
    Fail "WSL installed — REBOOT Windows now, then re-run this script to continue"
}
Say "WSL present: $((wsl -l -q | Where-Object { $_.Trim() }) -join ', ')"

# 1b. Ubuntu + WSL2 gate (review finding F6): the CUDA repo added below is the wsl-ubuntu one,
# and WSL1 has no CUDA GPU support. Reads only — still precedes every mutation.
$distro = (WslBash '. /etc/os-release 2>/dev/null; printf %s "${ID:-unknown}"').Trim()
if ($distro -ne "ubuntu") { Fail "the default WSL distro is '$distro', not Ubuntu — the CUDA repo this script adds is the wsl-ubuntu one; run 'wsl --install -d Ubuntu' (and 'wsl --set-default Ubuntu' if you have several), then re-run" }
$kernel = (WslBash 'uname -r').Trim()
if ($kernel -notmatch 'WSL2') { Fail "WSL kernel '$kernel' is not WSL2 (WSL1 has no CUDA GPU support) — convert with 'wsl --set-version <distro> 2', then re-run" }
Say "distro/kernel: $distro on $kernel"

# 3. CUDA toolkit inside WSL
# F5: a bare `wsl -- bash -c` gets a non-login PATH that lacks /usr/local/cuda/bin, so resolve
# nvcc by PATH first and by the toolkit's standard install location second — otherwise every
# re-run re-downloads the multi-GB toolkit and the receipt says MISSING-INSIDE-WSL.
$nvccOut = (WslBash 'command -v nvcc 2>/dev/null || ls /usr/local/cuda*/bin/nvcc 2>/dev/null | head -1')
$nvccPath = "$nvccOut".Trim()
if (-not $nvccPath) {
    # NVIDIA's documented route: their cuda-keyring .deb installs the signing key AND the apt source.
    # The repo index lives under /x86_64/ (the bare wsl-ubuntu root and its /keyring path do not work).
    $steps = @(
        "apt-get update && apt-get install -y wget ca-certificates",
        "wget -q -O /tmp/cuda-keyring.deb https://developer.download.nvidia.com/compute/cuda/repos/wsl-ubuntu/x86_64/cuda-keyring_1.1-1_all.deb && dpkg -i /tmp/cuda-keyring.deb && rm -f /tmp/cuda-keyring.deb",
        "apt-get update && apt-get install -y $CudaPackage"
    )
    if ($DryRun) { $steps | ForEach-Object { Say "[DRY-RUN] would run: wsl -u root -- bash -c '$_'" } }
    else {
        Say "nvcc missing inside WSL — installing the CUDA toolkit ($CudaPackage, NVIDIA WSL repo)"
        foreach ($s in $steps) { wsl -u root -- bash -c $s; if ($LASTEXITCODE -ne 0) { Fail "CUDA install step failed (exit $LASTEXITCODE): $s`nIf '$CudaPackage' does not exist in NVIDIA's WSL repo, pass -CudaPackage cuda-toolkit-<major>-<minor> for one that does" } }
    }
} else {
    $nvccVersion = (WslBash "$nvccPath --version 2>/dev/null | tail -1")
    Say "CUDA toolkit already present inside WSL: $("$nvccVersion".Trim())"
    if ($nvccPath -like '/usr/local/*') { Say 'nvcc sits outside the default PATH here — for interactive builds add "export PATH=/usr/local/cuda/bin:$PATH" to ~/.bashrc (NVIDIA''s post-install note)' }
}

# 4. build prerequisites inside WSL
$missing = @(WslBash 'for p in ninja-build g++ pkg-config liburing-dev libpcre2-dev git; do dpkg -s $p >/dev/null 2>&1 || echo $p; done') | Where-Object { $_.Trim() }
if ($missing.Count -gt 0) {
    $pkgs = ($missing | ForEach-Object { $_.Trim() }) -join ' '
    if ($DryRun) { Say "[DRY-RUN] would run: wsl -u root -- apt-get install -y $pkgs" }
    else {
        Say "installing missing prerequisites: $pkgs"
        wsl -u root -- bash -c "apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y $pkgs"
        if ($LASTEXITCODE -ne 0) { Fail "apt-get install failed (exit $LASTEXITCODE)" }
    }
} else { Say "all build prerequisites present inside WSL" }

# 5. receipt — the lines Task 7 Step 0 quotes
Say "---- receipt (quote these) ----"
Say "GPU/driver: $driverLine"
$nvccReceipt = (WslBash "$nvccPath --version 2>/dev/null | grep release || echo MISSING-INSIDE-WSL")
Say "nvcc: $("$nvccReceipt".Trim())"
Say "prereqs: $((WslBash 'for p in ninja-build g++ pkg-config liburing-dev libpcre2-dev git; do dpkg -s $p >/dev/null 2>&1 && printf "%s " $p; done; echo').Trim())"
Say "---- next ----"
Say "clone the repo inside WSL and follow docs/measurements/extensa-task7-runbook.md from Step 1:"
Say "  wsl -- git clone https://github.com/haiggoh/free-agents.git && wsl -- bash -c 'cd free-agents && ./install/install-backend.sh --backend cuda-extensa --extensa-version 0.7.0'"
exit 0
