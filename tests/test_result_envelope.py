"""obs 0226: bin/la-result-envelope.py — a provider stream-closed mid-response must surface
structurally (is_error=true + subtype=provider_stream_closed + exit 1), and --result-file
carries ONLY the envelope JSON (the banner must not leak into the file)."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "la-result-envelope.py"
MARKER = "[free-agents] The provider closed this response"


def _run(tmp_path, lines, child_exit=0):
    cap = tmp_path / "cap.txt"
    cap.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rf = tmp_path / "result.json"
    r = subprocess.run([sys.executable, str(SCRIPT), "--input", str(cap),
                        "--result-file", str(rf), "--child-exit", str(child_exit)],
                       capture_output=True, text=True)
    env = json.loads(rf.read_text()) if rf.exists() else None
    assert env is not None, "no result file written"
    return r.returncode, env, r.stderr


def test_stream_closed_marker_marks_error(tmp_path):
    env_line = json.dumps({"type": "result", "subtype": "success", "is_error": False,
                           "result": "partial answer\n" + MARKER + " (RateLimitError, 0 s after the last data)"})
    rc, env, err = _run(tmp_path, ["launcher banner", env_line], child_exit=0)
    assert rc == 1, (rc, err)
    assert env["is_error"] is True and env["subtype"] == "provider_stream_closed", env


def test_clean_result_passes_through(tmp_path):
    env_line = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done"})
    rc, env, _ = _run(tmp_path, ["banner", env_line], child_exit=0)
    assert rc == 0 and env["is_error"] is False and env["subtype"] == "success", (rc, env)


def test_already_error_envelope_keeps_exit_1(tmp_path):
    env_line = json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                           "result": "upstream stream ended before any content"})
    rc, env, _ = _run(tmp_path, [env_line], child_exit=0)
    assert rc == 1 and env["is_error"] is True, (rc, env)


def test_result_file_has_only_the_envelope(tmp_path):
    env_line = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "x"})
    _run(tmp_path, ["banner one", "not json", env_line, "trailing log line"])
    text = (tmp_path / "result.json").read_text(encoding="utf-8").strip()
    assert text == env_line and "\n" not in text, text[:120]
