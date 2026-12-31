#!/usr/bin/env python3
"""fa_tls.py — ONE TLS client context for every remote HTTPS caller in bin/ (0.54.0 Task 0).

WHY: on TLS-inspecting networks (corporate wifi) Python 3.13+ turns ssl.VERIFY_X509_STRICT on
by default, and the inspection CA's certificate carries no Authority Key Identifier — so every
plain urlopen()/HTTPSConnection fails with CERTIFICATE_VERIFY_FAILED even though the chain is
valid (measured 2026-11-04: `Missing Authority Key Identifier` against integrate.api.nvidia.com).

The context returned here clears ONLY VERIFY_X509_STRICT: chain verification (CERT_REQUIRED) and
hostname checking stay ON, so an untrusted CA or a wrong hostname is still rejected. When the
`truststore` package is importable it is preferred (the OS trust store, which contains the
inspection CA). Verification is NEVER switched off (no CERT_NONE, no check_hostname=False).

K5a: the implementation is the vendored tls kit (lib/tls/tls_trust.py, vendored from
run-to-completion with door-kit — never edit that copy); this file is a thin wrapper that
loads it by path and keeps the CLI byte-compatible.

Usage (library):
    import fa_tls
    ctx = fa_tls.client_context()
    urllib.request.urlopen(req, timeout=t, context=ctx)          # https URLs
    http.client.HTTPSConnection(host, port, timeout=t, context=ctx)

Usage (CLI):
    fa_tls.py --help     this text
    fa_tls.py --print    print which branch is active ("truststore" | "stdlib-clear-strict")

Env: none. The truststore branch needs no configuration.
"""
import argparse
import importlib.util
import ssl
import sys
from pathlib import Path

_VENDORED = Path(__file__).resolve().parent.parent / "lib" / "tls" / "tls_trust.py"
_spec = importlib.util.spec_from_file_location("free_agents_vendored_tls", _VENDORED)
assert _spec is not None and _spec.loader is not None
vendored = importlib.util.module_from_spec(_spec)
sys.modules["free_agents_vendored_tls"] = vendored
_spec.loader.exec_module(vendored)

# Re-exported so existing callers/tests keep working (they use fa_tls.client_context()).
client_context = vendored.client_context
inject = vendored.inject


def _branch_name() -> str:
    try:
        import truststore  # noqa: F401
        return "truststore"
    except ImportError:
        return "stdlib-clear-strict"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="fa_tls.py",
        description="One TLS client context for every remote caller: truststore when available, "
                    "else stdlib default with ONLY VERIFY_X509_STRICT cleared (chain + hostname "
                    "verification stay ON).",
        epilog="Env: none. Library use: import fa_tls; fa_tls.client_context().")
    ap.add_argument("--print", action="store_true",
                    help="print which branch client_context() takes (truststore | "
                         "stdlib-clear-strict) and exit")
    args = ap.parse_args(argv)
    if args.print:
        ctx = client_context()
        print(f"{_branch_name()} strict_cleared={not bool(ctx.verify_flags & ssl.VERIFY_X509_STRICT)} "
              f"check_hostname={ctx.check_hostname} verify_mode={ctx.verify_mode.name}")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
