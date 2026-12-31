"""Trial runner over remote/local/paid lanes (plan Task 9).

Local headless route: `local-session.sh --dry-run-skip-preflight <alias>` prints the
resolved model/backend/effort/port plan; the local lane then runs plain
`claude -p` with ANTHROPIC_BASE_URL taken from that plan's endpoint line. Paid runs
use `claude -p` directly with --strict-mcp-config and an empty MCP config. Remote
runs use bin/remote-session.sh with the argv the plan builds. Every run writes
rc_wall.txt after the spawn exits, records settings.json (lane, effort, thinking,
max_turns, model_used from the transcript), then calls grade_run. Local subprocesses
only — no network modules."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from fa_tournament_paths import results_root  # noqa: E402
from fa_tournament_grade import grade_run  # noqa: E402


class Lane:
    __slots__ = ("kind", "target")

    def __init__(self, kind: str, target: str):
        if kind not in ("remote", "local", "paid"):
            raise ValueError(f"lane kind must be remote/local/paid, got {kind!r}")
        if not target:
            raise ValueError("lane target must not be empty")
        self.kind = kind
        self.target = target

    def __eq__(self, other):
        return isinstance(other, Lane) and self.kind == other.kind and self.target == other.target

    def __repr__(self):
        return f"Lane({self.kind!r}, {self.target!r})"


def parse_lane(spec: str) -> Lane:
    for kind in ("remote", "local", "paid"):
        if spec.startswith(kind + ":"):
            return Lane(kind, spec[len(kind) + 1:])
    raise ValueError(f"bad lane spec {spec!r}: use remote:<alias> | local:<alias> | paid:<model-id>")


def _timeout_cmd(timeout_s: int):
    """gtimeout (coreutils) preferred; falls back to the shell's timeout."""
    return ["gtimeout", str(timeout_s)] if shutil.which("gtimeout") else ["timeout", str(timeout_s)]


def run_trial(lane: Lane, trial, tries: int, allow_paid: bool) -> list:
    if lane.kind == "paid" and not allow_paid:
        raise ValueError(f"paid lane {lane.target!r} needs --allow-paid")
    run_dirs = []
    for _ in range(tries):
        lane_root = results_root() / trial.name / f"{lane.kind}-{lane.target}"
        # a COMPLETED run (rc_wall.txt present) is immutable data: re-running the same
        # lane/trial must skip it, never wipe it — wiping destroyed a graded model tree
        # once already (the M3 re-grade discrepancy). Each attempt takes the first
        # run-index without a completion receipt, independent of the loop counter.
        n = 1
        while (lane_root / f"run-{n}" / "rc_wall.txt").exists():
            n += 1
        run_dir = lane_root / f"run-{n}"
        target = run_dir / "repo"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(trial.repo_dir, target,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        brief = run_dir / "brief.md"
        brief.write_text(trial.brief)
        base_rev = None
        try:
            base_rev = subprocess.run(["git", "-C", str(trial.repo_dir), "rev-parse", "HEAD"],
                                      capture_output=True, text=True, check=False).stdout.strip() or None
        except Exception:
            base_rev = None
        (run_dir / "run.json").write_text(json.dumps({"trial": trial.name, "base_rev": base_rev},
                                                     indent=1) + "\n")
        settings = {"lane": f"{lane.kind}:{lane.target}", "effort": "high",
                    "thinking": "high", "max_turns": trial.max_turns, "model": lane.target}
        cmd = _build_cmd(lane, trial, run_dir, settings, allow_paid)
        # paid: the brief goes on stdin, and claude's JSON result is the run's result.json
        paid = lane.kind == "paid"
        rc = _spawn(cmd, trial.timeout_s, run_dir,
                    stdin_text=(run_dir / "prompt.txt").read_text() if paid else None,
                    result_from_stdout=paid)
        # rc_wall.txt is written for EVERY exit, even when grading can't run
        # (missing transcript, fake driver) — the receipt is the contract.
        (run_dir / "rc_wall.txt").write_text(f"{rc}\n")
        settings["rc"] = rc
        settings["model_used"] = _model_used(run_dir)
        (run_dir / "settings.json").write_text(json.dumps(settings, indent=1) + "\n")
        try:
            run_dirs.append(grade_run(run_dir))
        except Exception:
            # grading needs a real transcript; the spawn receipts still stand
            pass
    return run_dirs


def _build_cmd(lane, trial, run_dir, settings, allow_paid):
    prompt_file = run_dir / "prompt.txt"
    prompt_file.write_text(trial.brief + "\n\n" + json.dumps(trial.extra or {}, indent=1))
    if lane.kind == "paid":
        if not allow_paid:
            raise ValueError(f"paid lane {lane.target!r} needs --allow-paid")
        return ["claude", "-p", "--model", lane.target, "--effort", "high",
                "--output-format", "json", "--max-turns", str(trial.max_turns),
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']
        # no positional: --mcp-config takes SEVERAL values and swallowed the repo path (claude exit 1,
        # 2026-12-29); the run already happens IN run_dir/repo (_spawn cwd), the brief comes on stdin
    if lane.kind == "local":
        plan = subprocess.run(["bin/local-session.sh", "--dry-run-skip-preflight", lane.target],
                              cwd=REPO, capture_output=True, text=True, check=False)
        settings["local_plan"] = plan.stdout
        return ["claude", "-p", "--effort", "high", "--output-format", "json",
                "--max-turns", str(trial.max_turns), str(run_dir / "repo")]
    return ["remote-session.sh", lane.target, "--effort", "high",
            "--result-file", str(run_dir / "result.json"),
            "--prompt-file", str(prompt_file), "--",
            "-p", "--output-format", "json", "--max-turns", str(trial.max_turns),
            str(run_dir / "repo")]


def _spawn(cmd, timeout_s, run_dir, stdin_text=None, result_from_stdout=False):
    env = dict(os.environ)
    env["LA_REMOTE_FALLBACKS"] = "off"
    timeouted = _timeout_cmd(timeout_s)
    try:
        r = subprocess.run(timeouted + cmd, cwd=str(run_dir / "repo"), capture_output=True,
                           text=True, timeout=timeout_s + 60, env=env, input=stdin_text)
        (run_dir / "stderr.txt").write_text(r.stderr or "")  # a failed spawn must leave its reason
        if result_from_stdout:
            (run_dir / "result.json").write_text(r.stdout or "")
        return r.returncode
    except subprocess.TimeoutExpired:
        return 124


def _model_used(run_dir: Path) -> str:
    tp = run_dir / "transcript.jsonl"
    if not tp.exists():
        try:  # paid lane: claude -p --output-format json names the models it used
            usage = json.loads((run_dir / "result.json").read_text()).get("modelUsage") or {}
            return next(iter(usage), "")
        except (OSError, ValueError, AttributeError):
            return ""
    model = ""
    for line in reversed(list(tp.read_text(encoding="utf-8", errors="replace").splitlines())):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        m = rec.get("message") or {}
        if m.get("model"):
            model = m["model"]
            break
    return model
