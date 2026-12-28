#!/usr/bin/env python3
"""Route table for the Increment 2 Desktop broker (plan 2026-12-15-increment-2-desktop-broker-PLAN, Task 1.1).

Free routes come from the free-agents dispatch catalog (config/dispatch-preferences.json,
"order" entries with kind == "remote", minus "exclusions"). Their wire names MUST match
Desktop's rule ^claude-[a-z0-9-]+$ (U7-measured) and its vendor blocklist (2026-12-26): spaces, emoji and brackets are rejected
by Desktop, and behavesAs does not rescue them, so they are slugged away here and the
friendly name travels in the entry's labelOverride instead.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Optional

# The Default entry's Claude names always route to JoyIA (plan Global Constraints).
DEFAULT_PAID_NAMES = ("claude-sonnet", "claude-haiku", "claude-opus-5-5", "claude-opus")
# the gateway's tier aliases (claude-opus = its newest Opus): what /v1/models offers once live versions are known
_TIER_ALIAS = {"sonnet": "claude-sonnet", "haiku": "claude-haiku", "opus": "claude-opus"}

_NAME_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class Route:
    name: str  # wire name sent in the request's model field
    label: str  # picker label (rendered as labelOverride)
    kind: Literal["paid", "free"]
    upstream: str  # litellm model id for free routes ("<provider>/<model>"); paid routes keep their claude-* name
    window: Optional[int]  # context window in tokens; None = unknown (admission fails closed)


def offered_routes(routes: list[Route]) -> list[Route]:
    """What Desktop may pick: every paid route, and free routes with a known window (one with none
    refuses every request, since admission fails closed). The ONE selection for both the entry and /v1/models."""
    return [r for r in routes if r.kind == "paid" or r.window]


def models_payload(routes: list[Route], paid_models: Optional[list] = None,
                   paid_versions: Optional[Mapping[str, Any]] = None) -> dict:
    """GET /v1/models body in the shape Desktop's gateway discovery parses (id, display_name, supports_1m,
    max_input_tokens, anthropic_family_tier, is_family_default, has_more/last_id).
    Paid rows come ONLY from Default's own picker rows (`paid_models`, recorded at start): a paid route Default
    does not list is not offered, and no capability (1M, tier) is ever invented for one.
    `paid_versions` ({tier: {label, supports_1m}}, read from the gateway at start): a Default row of a tier the
    gateway reports is offered as that tier's alias (claude-opus = the gateway's newest Opus) with the live label
    and 1M flag; a tier it does not report keeps Default's row as it is."""
    served = {r.name for r in routes if r.kind == "paid"}
    paid: dict[str, Mapping[str, Any]] = {}
    for m in paid_models or []:
        if not (isinstance(m, dict) and isinstance(m.get("name"), str)):
            continue
        live = (paid_versions or {}).get(m.get("anthropicFamilyTier") or "")
        alias = _TIER_ALIAS.get(m.get("anthropicFamilyTier") or "")
        if isinstance(live, Mapping) and alias in served:
            paid.setdefault(alias, {**m, "name": alias, "labelOverride": live.get("label"),
                                    "supports1m": live.get("supports_1m")})
        else:
            paid.setdefault(m["name"], m)
    # Desktop makes the FIRST row the default model: paid rows lead, in Default's order; free rows keep runtime order
    rank = {name: i for i, name in enumerate(paid)}
    ordered = sorted(offered_routes(routes), key=lambda r: (0, rank.get(r.name, len(rank))) if r.kind == "paid" else (1, 0))
    data = []
    for r in ordered:
        row: dict[str, Any] = {"type": "model", "id": r.name, "created_at": "1970-01-01T00:00:00Z"}
        if r.kind == "paid":
            src = paid.get(r.name)
            if src is None:
                continue
            row["display_name"] = src.get("labelOverride") or r.name
            if isinstance(src.get("supports1m"), bool):
                row["supports_1m"] = src["supports1m"]
            if src.get("anthropicFamilyTier"):
                row["anthropic_family_tier"] = src["anthropicFamilyTier"]
            if src.get("isFamilyDefault") is True:
                row["is_family_default"] = True
        else:
            # supports_1m=false outranks max_input_tokens in Desktop: never a "[1m]" variant on a free route
            row.update(display_name=r.label, max_input_tokens=r.window, supports_1m=False)
        data.append(row)
    return {"data": data, "has_more": False,
            "first_id": data[0]["id"] if data else None, "last_id": data[-1]["id"] if data else None}


def route_name(alias: str) -> str:
    """Wire name for a free route: claude-free-<8 hex of the alias slug>.

    Desktop also rejects any gateway name that mentions a non-Anthropic vendor (gemini, glm,
    qwen, mistral, gpt, ... — measured 2026-12-26), so the slug is hashed: hex digits can never
    spell a vendor word, and the same alias always yields the same name.
    """
    slug = _NAME_SLUG.sub("-", alias.lower()).strip("-")
    if not slug:
        raise ValueError(f"alias {alias!r} has no slug-ready characters")
    return f"claude-free-{hashlib.sha256(slug.encode()).hexdigest()[:8]}"


def _window(entry: Mapping[str, Any]) -> Optional[int]:
    for key in ("context_window", "window"):
        value = entry.get(key)
        if isinstance(value, int) and value > 0:
            return value
    return None


def load_routes(catalog: Mapping[str, Any], limits: Optional[Mapping[str, Any]] = None) -> list[Route]:
    """Build the route table from a dispatch-preferences-shaped mapping.

    Paid routes (the Default entry's claude-* names) are always present; their windows
    come from catalog["paid_windows"] when given, else None. A free route's window comes from
    its catalog entry, else from `limits` (provider-limits.json "models", keyed
    "<provider>:<model>", field "context"); still unknown = None, and admission fails closed.
    Catalog entries marked "paid" are never free routes.
    """
    limits = limits or {}
    excluded = {e.get("id") for e in catalog.get("exclusions", []) if isinstance(e, Mapping)}
    routes: list[Route] = []
    seen: dict[str, str] = {}
    for entry in catalog.get("order", []):
        if not isinstance(entry, Mapping) or entry.get("kind") != "remote" or entry.get("paid"):
            continue
        alias = str(entry.get("id") or entry.get("model") or "")
        if not alias or alias in excluded:
            continue
        name = route_name(alias)
        if name in seen:
            raise ValueError(f"route collision: aliases {seen[name]!r} and {alias!r} both render {name!r}")
        seen[name] = alias
        provider = entry.get("provider")
        model = str(entry.get("model") or alias)
        # With a provider, "model" is that provider's own id, sent verbatim the way a dispatch sends it. Its first
        # segment can be an org that happens to share the provider's name (NVIDIA's "nvidia/nemotron-…"): never
        # strip it (live 12-27: the old "do not double the prefix" rule sent "nemotron-…" and NVIDIA answered 404).
        # Without a provider the row already carries "provider/model".
        upstream = f"{provider}/{model}" if provider else model
        routes.append(
            Route(
                name=name,
                label=str(entry.get("display") or alias),
                kind="free",
                upstream=upstream,
                window=_window(entry) or _window({"window": (limits.get(f"{provider}:{model}") or {}).get("context")}),
            )
        )
    paid_windows = catalog.get("paid_windows") or {}
    for name in DEFAULT_PAID_NAMES:
        routes.append(Route(name=name, label=name, kind="paid", upstream=name, window=paid_windows.get(name)))
    return routes


def provider_limits() -> Mapping[str, Any]:
    """{"<provider>:<model>": {"context": int|None}} from bin/provider_limits.py (FA_PROVIDER_LIMITS honoured:
    set-but-invalid raises its LimitsError, a ValueError). Unknown models are absent: admission fails closed."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import provider_limits as pl  # noqa: E402

    lim = pl.load()
    out: dict[str, Any] = {}
    for key in lim.models:
        pid, _, mid = key.partition(":")
        facts = lim.model(pid, mid)
        out[key] = {"context": facts.context if facts else None}
    return out


_BIN = Path(__file__).resolve().parent
_ROSTER_TIMEOUT_S = 60
_INVENTORY_COLS = ("alias", "provider", "display", "tier", "local_capable", "has_key", "broken", "model_id")


def parse_inventory(text: str) -> list[dict]:
    """Rows of `remote-session.sh --inventory` (TAB-separated, 8 columns; key PRESENCE only, never a secret)."""
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        cells = line.split("\t")
        if len(cells) != len(_INVENTORY_COLS):
            raise ValueError(f"roster row has {len(cells)} columns, expected 8: {cells[0]!r}")
        rows.append(dict(zip(_INVENTORY_COLS, cells)))
    return rows


def roster_rows() -> list[dict]:
    """The session roster, from the script that owns it (its has_key/broken rules are the truth)."""
    script = _BIN / "remote-session.sh"
    try:
        proc = subprocess.run([str(script), "--inventory"], capture_output=True, text=True, timeout=_ROSTER_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:  # missing, not executable, or hung: callers exit 2
        raise ValueError(f"{script} --inventory could not run ({exc.__class__.__name__})") from exc
    if proc.returncode != 0:
        raise ValueError(f"remote-session.sh --inventory failed (exit {proc.returncode})")
    return parse_inventory(proc.stdout)


def load_policy() -> dict:
    """config/broker-routes.json, or the file FA_BROKER_ROUTES names (set but unreadable aborts, naming it)."""
    override = os.environ.get("FA_BROKER_ROUTES")
    path = Path(override) if override is not None else _BIN.parent / "config" / "broker-routes.json"
    try:
        policy = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        which = "FA_BROKER_ROUTES" if override is not None else "broker route policy"
        raise ValueError(f"{which} {path}: cannot read it as JSON ({exc.__class__.__name__})") from exc
    if not isinstance(policy, dict):
        raise ValueError(f"broker route policy {path}: not a JSON object")
    for key in ("exclude_providers", "exclude_aliases", "exclude_model_substrings"):
        if not isinstance(policy.get(key, []), list):
            raise ValueError(f"broker route policy {path}: {key} must be a list")
    return policy


def load_roster_routes(rows: list[dict], policy: Mapping[str, Any], limits: Mapping[str, Any]) -> list[Route]:
    """Free routes for every session-roster row that is free, keyed, not broken and not excluded by policy,
    plus the paid routes. A window unknown to `limits` stays None (render_entry then hides the route)."""
    sys.path.insert(0, str(_BIN))
    from session_picker_model import PROVIDER_LABELS  # noqa: E402  (csl's provider names, reused)

    providers = set(policy.get("exclude_providers", []))
    aliases = set(policy.get("exclude_aliases", []))
    substrings = [s.lower() for s in policy.get("exclude_model_substrings", [])]
    order = []
    for r in rows:
        mid = r["model_id"]
        if (r["tier"] == "paid" or mid == "SELECT" or r["has_key"] != "1" or r["broken"] != "0"
                or r["provider"] in providers or r["alias"] in aliases or any(s in mid.lower() for s in substrings)):
            continue
        lane = PROVIDER_LABELS.get(r["provider"], r["provider"])  # the label names the lane: "Qwen4 35B-A3B · NVIDIA"
        order.append({"id": r["alias"], "kind": "remote", "provider": r["provider"], "model": mid,
                      "display": f'{r["display"]} · {lane}'})
    return load_routes({"order": order}, limits)  # load_routes reads the window from limits


def csl_remote_filters() -> dict:
    """csl's remote-screen filters (session-menu prefs), read-only. Unreadable -> csl's own default (large context ON)."""
    try:
        sys.path.insert(0, str(_BIN))
        import session_menu_state  # noqa: E402

        filters = session_menu_state.load().remote_filters
        return dict(filters) if isinstance(filters, Mapping) else {"large_context_only": True}
    except Exception:  # a broken prefs file must not widen the list silently, nor stop the broker
        return {"large_context_only": True}


def _large_context_line() -> int:
    """csl's 'Large context only' line (provider-limits.json large_context_threshold; the picker uses the same 262144)."""
    try:
        value = json.loads((_BIN.parent / "config" / "provider-limits.json").read_text(encoding="utf-8")).get("large_context_threshold")
        return int(value) if isinstance(value, int) and value > 0 else 262144
    except (OSError, ValueError):
        return 262144


def build_routes(catalog: Optional[Mapping[str, Any]], limits: Mapping[str, Any]) -> list[Route]:
    """The ONE route source for the broker and its Desktop entry: an explicit catalog, else the session roster."""
    if catalog is not None:
        return load_routes(catalog, limits)
    policy = load_policy()
    sys.path.insert(0, str(_BIN))
    from fa_broker_local import ladder_locals, local_routes  # noqa: E402  (lazy: fa_broker_local imports this module)

    # local routes go LAST: the front's aux route is the first free one, and must never trigger a model load
    routes = load_roster_routes(roster_rows(), policy, limits)
    if csl_remote_filters().get("large_context_only"):
        # the same rule as csl's remote screen: a known window at or below the line is hidden (locals are not remote)
        line = _large_context_line()
        routes = [r for r in routes if r.kind != "free" or r.window is None or r.window > line]
    names = {r.name: r.upstream for r in routes}
    for r in local_routes(ladder_locals()):  # the dispatch ladder's local rungs (user 2026-12-28: "ladder only for now")
        if r.name in names:
            raise ValueError(f"route collision: local {r.upstream!r} and {names[r.name]!r} both render {r.name!r}")
        routes.append(r)
    return routes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())