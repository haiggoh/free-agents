#!/usr/bin/env python3
"""tls_trust.py — the one canonical truststore shim (run-to-completion kit `tls`; vendor with
`door-kit vendor --kit tls <repo>`, never edit the copy).

WHY: on TLS-inspecting networks the inspection CA lives in the OS trust store, not in certifi, and
Python >=3.13 rejects the CA's certificates under VERIFY_X509_STRICT (no Authority Key Identifier).

Library:
    tls_trust.inject()          -> bool  make `ssl` use the OS trust store (truststore); True when
                                          active, False when truststore is unavailable or
                                          unsupported. Never raises; idempotent.
    tls_trust.client_context()  -> ssl.SSLContext  truststore (or stdlib default) context with ONLY
                                          VERIFY_X509_STRICT cleared; chain and hostname checks
                                          stay ON. Verification is never switched off.
CLI:
    tls_trust.py --help         this text
    tls_trust.py --check        print `truststore: active|unavailable`
Env: none.
"""
import argparse
import ssl
import sys

_inject_result = None  # None = not attempted yet; otherwise the first call's bool


def inject():
    """Inject truststore into ssl once; later calls return the first result without re-patching."""
    global _inject_result
    if _inject_result is None:
        try:
            import truststore  # type: ignore
            truststore.inject_into_ssl()
            _inject_result = True
        except Exception:  # absent, or injection unsupported: leave ssl untouched (fail open)
            _inject_result = False
    return _inject_result


def client_context(cafile=None):
    """A client context that works on TLS-inspecting networks without disabling verification.
    `cafile` (tests only) trusts an extra CA through the stdlib context, which a truststore
    context cannot take."""
    if cafile:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cafile=cafile)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.check_hostname = True
    else:
        try:
            import truststore  # type: ignore
            ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except ImportError:
            ctx = ssl.create_default_context()
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="tls_trust.py",
        description="Canonical truststore shim: inject() puts the OS trust store behind ssl; "
                    "client_context() clears only VERIFY_X509_STRICT.",
        epilog="Env: none. Library use: tls_trust.inject() / tls_trust.client_context().")
    ap.add_argument("--check", action="store_true",
                    help="inject and print `truststore: active|unavailable`")
    args = ap.parse_args(argv)
    if args.check:
        print("truststore: active" if inject() else "truststore: unavailable")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
