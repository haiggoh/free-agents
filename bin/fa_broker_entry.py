#!/usr/bin/env python3
"""Render the Increment 2 broker's configLibrary entry (plan 2026-12-15-increment-2-desktop-broker-PLAN, Task 1.2).

The entry is built from an ALLOW-LIST of Default's non-credential keys plus the
broker's own loopback gateway, a static broker credential, and an inferenceModels
list that copies Default's paid claude-* rows VERBATIM and appends one row per
free route (name + labelOverride only; behavesAs is never set on a free route — U7).
Never copies Default's credential-helper fields or its JoyIA host, so the paid key
cannot leak into the rendered file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from fa_broker_routes import DEFAULT_PAID_NAMES, Route, build_routes, offered_routes, provider_limits  # noqa: E402

# Non-credential, non-URL keys carried over from Default verbatim. Anything else
# (authentication, inferenceCredentialHelper*, inferenceCredentialKind,
# inferenceGatewayBaseUrl, ...) is deliberately NOT copied.
ALLOW_COPY = (
    "inferenceProvider",
    "inferenceModelPricingEnabled",
    "modelPrefer1mContext",
    "defaultModelEffort",
    "disableDeploymentModeChooser",
    "disableEssentialTelemetry",
    "disableNonessentialTelemetry",
    "coworkEgressAllowedHosts",
)

_LOOPBACK_URL = re.compile(r"^http://127\.0\.0\.1:([1-9][0-9]{0,4})$")
_CONFIGLIB_MARK = "Claude-3p/configLibrary"


def render_entry(
    default_entry: Mapping[str, Any],
    routes: list[Route],
    base_url: str,
    broker_key: str,
    cred_kind: str,
    with_model_list: bool = False,
) -> dict:
    """Pure: build the broker entry dict; writes nothing. Without a model list Desktop discovers the
    picker from the broker's GET /v1/models, so the entry never has to change when the routes do;
    with_model_list=True restores the old static list (rollback path)."""
    match = _LOOPBACK_URL.match(base_url)
    if not match:
        raise ValueError(f"base_url must be http://127.0.0.1:<port>, got {base_url!r}")
    if not (1 <= int(match.group(1)) <= 65535):
        raise ValueError(f"port out of range in {base_url!r}")
    entry: dict[str, Any] = {k: default_entry[k] for k in ALLOW_COPY if k in default_entry}
    entry["inferenceGatewayBaseUrl"] = base_url
    entry["inferenceCredentialKind"] = cred_kind
    entry["inferenceGatewayApiKey"] = broker_key
    if with_model_list:
        paid = [dict(m) for m in default_entry.get("inferenceModels", []) if m.get("name") in DEFAULT_PAID_NAMES]
        free = [{"name": r.name, "labelOverride": r.label} for r in offered_routes(routes) if r.kind == "free"]
        entry["inferenceModels"] = paid + free
    return entry


def _check_out_path(out: Path) -> None:
    resolved = str(out.resolve())
    # M-A finding 7: APFS is case-insensitive — compare case-insensitively
    if _CONFIGLIB_MARK.lower() in resolved.lower():
        raise ValueError(f"--out must never point inside Desktop's {_CONFIGLIB_MARK}: {resolved}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runtime", default=None, help="a running broker's runtime.json: render exactly the routes it serves")
    ap.add_argument("--catalog", default=None, help="dispatch-preferences-shaped file to build free routes from (default: the session roster)")
    ap.add_argument("--default", required=True, help="the live Default entry JSON (read-only)")
    ap.add_argument("--base-url", required=True, help="broker loopback URL, http://127.0.0.1:<port>")
    ap.add_argument("--key-file", required=True, help="file holding the generated broker key (mode 600; never printed)")
    ap.add_argument("--cred-kind", required=True, help="inferenceCredentialKind value, e.g. static")
    ap.add_argument("--out", required=True, help="where to write the rendered entry (never inside configLibrary)")
    ap.add_argument("--with-model-list", action="store_true",
                    help="write a static inferenceModels list (old behaviour) instead of letting Desktop discover it")
    args = ap.parse_args(argv)
    if args.catalog is not None and not args.catalog.strip():  # an empty flag must not silently switch to the roster
        print("fa_broker_entry: --catalog is empty; pass a catalog file or omit the flag", file=sys.stderr)
        return 2
    try:
        _check_out_path(Path(args.out))
        catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8")) if args.catalog is not None else None
        default_entry = json.loads(Path(args.default).read_text(encoding="utf-8"))
        key_path = Path(args.key_file)
        if key_path.stat().st_mode & 0o077:
            raise ValueError(f"key file {key_path} must be mode 600")
        broker_key = key_path.read_text(encoding="utf-8").strip()
        if args.runtime is not None:  # offered == served: never re-run the roster between start and render
            routes = [Route(**r) for r in json.loads(Path(args.runtime).read_text(encoding="utf-8"))["routes"]]
        else:
            routes = build_routes(catalog, provider_limits())
        entry = render_entry(default_entry, routes, args.base_url, broker_key, args.cred_kind, args.with_model_list)
    except (ValueError, OSError, json.JSONDecodeError, KeyError, TypeError) as exc:  # Key/TypeError: a malformed runtime.json
        print(f"fa_broker_entry: {exc}", file=sys.stderr)
        return 2
    # M-A finding 2: the rendered entry embeds the broker key — write it mode 600
    payload = (json.dumps(entry, indent=2) + "\n").encode("utf-8")
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload)
    finally:
        os.close(fd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())