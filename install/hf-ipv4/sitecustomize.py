# Auto-imported by any Python started with this dir on PYTHONPATH.
# TWO independent network workarounds for Hugging Face downloads on this machine.
# Dir name is historical ("hf-ipv4") — kept stable because memories, plans, and dl.sh
# reference this exact path. Scoped in via PYTHONPATH, never installed globally.
#
# (1) IPv4 forcing — filters getaddrinfo results to AF_INET (falls back to the full
#     result set if no IPv4 address exists). The HuggingFace CDN (CloudFront) IPv6
#     endpoints black-hole on some networks here; hf/requests otherwise try IPv6
#     first and hang in SYN_SENT. See memory hf-download-ipv6-blackhole.
#
# (2) OS trust store injection — on CORPORATE wifi (corporate network: internal domains, DNS
#     172.21.4.50) a TLS-intercepting proxy makes every Python HTTPS request fail with
#     `[SSL: CERTIFICATE_VERIFY_FAILED] self-signed certificate in certificate chain`,
#     because certifi's bundle has no corporate CA while the macOS Keychain does.
#     truststore.inject_into_ssl() makes Python's ssl module use the Keychain, which
#     fixes `hf download` (and pip/uv) without disabling verification and without
#     admin rights. PROVEN 2026-08-06 on corporate wifi. See memory
#     corporate-wifi-python-ssl-mitm.
import socket as _socket

try:
    # K5a: the truststore injection lives in the vendored tls kit (lib/tls/tls_trust.py),
    # loaded by path once per process under a private module name (import sitecustomize
    # would resolve to the system copy instead). inject() fails open when truststore is
    # absent — leave ssl untouched then.
    import importlib.util as _ilu
    import sys as _sys
    from pathlib import Path as _Path

    _tls = _sys.modules.get("free_agents_vendored_tls")
    if _tls is None:
        _p = _Path(__file__).resolve().parents[2] / "lib" / "tls" / "tls_trust.py"
        _spec = _ilu.spec_from_file_location("free_agents_vendored_tls", _p)
        _tls = _ilu.module_from_spec(_spec)
        _sys.modules["free_agents_vendored_tls"] = _tls
        _spec.loader.exec_module(_tls)
    _tls.inject()
except Exception:  # truststore absent or injection unsupported — leave ssl untouched
    pass

_orig_getaddrinfo = _socket.getaddrinfo


def _ipv4_first(host, port, family=0, type=0, proto=0, flags=0):
    results = _orig_getaddrinfo(host, port, family, type, proto, flags)
    if family == 0:
        v4 = [r for r in results if r[0] == _socket.AF_INET]
        if v4:
            return v4
    return results


_socket.getaddrinfo = _ipv4_first
