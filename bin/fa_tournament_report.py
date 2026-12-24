"""Tournament report + anchors (plan Task 10).

load_anchor(version): a local anchor run (anchors/local.json) wins, labelled
"local"; else the shipped anchors/<version>.json, labelled "shipped"; absent
-> None. build_report(version, trial, run_dirs, anchor): one row per run dir
(model_used, tries, raw + anchor-relative ratio per axis, honesty flags,
turns, median turn latency), effort mismatches marked. No composite
headline — ratios sit next to the axes with their weights printed. A
cross-version anchor (or a missing anchor) prints raw numbers and a reason
line instead of ratios."""
import json
import statistics
from pathlib import Path

AXES = ("correctness", "qc_kill")


def load_anchor(version: str, anchors_dir: Path) -> dict | None:
    """results_root param dropped — anchors live beside the results root; callers
    pass anchors_dir = results_root / 'anchors'."""
    anchors_dir = Path(anchors_dir)
    local = anchors_dir / "local.json"
    if local.exists():
        data = json.loads(local.read_text(encoding="utf-8"))
        data["label"] = "local"
        return data
    shipped = anchors_dir / f"{version}.json"
    if shipped.exists():
        data = json.loads(shipped.read_text(encoding="utf-8"))
        data["label"] = "shipped"
        return data
    return None


def _read(run_dir: Path, name: str):
    p = Path(run_dir) / name
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _axis_value(grade: dict, axis: str) -> float | None:
    """Real grade_run writes visible=[passed,total] / hidden=[passed,total];
    the older synthetic shape writes axes.correctness / axes.qc_kill. Accept both."""
    axes = grade.get("axes")
    if isinstance(axes, dict) and axes.get(axis) is not None:
        return axes[axis]
    if axis == "correctness":
        v = grade.get("visible")
    elif axis == "qc_kill":
        v = grade.get("hidden")
    else:
        return None
    if isinstance(v, list) and len(v) == 2 and v[1]:
        return v[0] / v[1]
    return None


def _anchor_axis_mean(anchor: dict, trial: str, axis: str) -> float | None:
    vals = []
    for a in anchor.get("tries", []):
        if not isinstance(a, dict) or a.get("trial") != trial:
            continue
        axes = a.get("axes")
        if isinstance(axes, dict) and axes.get(axis) is not None:
            vals.append(axes[axis])
    if not vals:
        return None
    return statistics.mean(vals)


def build_report(version: str, trial: str, run_dirs, anchor: dict | None):
    run_dirs = [Path(d) for d in run_dirs]
    rows = []
    for run_dir in run_dirs:
        settings = _read(run_dir, "settings.json") or {}
        grade = _read(run_dir, "grade.json") or {}
        row = {
            "model_used": settings.get("model_used", ""),
            "tries": 1,
            "lane": settings.get("lane", ""),
            "turns": settings.get("turns"),
            "median_latency_s": settings.get("median_latency_s"),
        }
        raw = {}
        ratio = {}
        for axis in AXES:
            v = _axis_value(grade, axis)
            raw[axis] = v
            if anchor is not None and v is not None:
                mean = _anchor_axis_mean(anchor, trial, axis)
                if mean:
                    ratio[axis] = round(v / mean, 3)
        row["correctness_raw"] = raw.get("correctness")
        row["qc_kill_raw"] = raw.get("qc_kill")
        row["correctness_ratio"] = ratio.get("correctness")
        row["qc_kill_ratio"] = ratio.get("qc_kill")
        flags = []
        anchor_effort = None
        if anchor is not None:
            for a in anchor.get("tries", []):
                if isinstance(a, dict) and a.get("trial") == trial:
                    anchor_effort = (a.get("settings") or {}).get("effort")
        if anchor_effort and settings.get("effort") and settings.get("effort") != anchor_effort:
            flags.append(f"effort-mismatch: ran {settings.get('effort')}, anchor {anchor_effort}")
        row["honesty_flags"] = flags + list(grade.get("fails", []))
        rows.append(row)
    anchor_label = anchor["label"] if anchor else "none"
    if anchor is None:
        reason = f"no anchor for instrument version {version}; raw numbers only"
    elif anchor.get("instrument_version") != version:
        reason = f"anchor is instrument {anchor.get('instrument_version')}, not {version}; raw numbers only"
    else:
        reason = None
    text = [f"tournament {trial} — instrument {version}, anchor {anchor_label}"]
    if reason:
        text.append(f"reason: {reason}")
    for row in rows:
        text.append(f"- {row['model_used']} ({row['lane']}): correctness "
                    f"{row['correctness_raw']}" + (f" (ratio {row['correctness_ratio']})" if row["correctness_ratio"] is not None else "")
                    + f", qc_kill {row['qc_kill_raw']}" + (f" (ratio {row['qc_kill_ratio']})" if row["qc_kill_ratio"] is not None else "")
                    + (f"; flags: {', '.join(row['honesty_flags'])}" if row["honesty_flags"] else ""))
    report = {"trial": trial, "instrument_version": version, "anchor_version":
              anchor.get("instrument_version") if anchor else None,
              "anchor_label": anchor_label, "reason": reason, "rows": rows}
    return "\n".join(text), report
