"""Test-only contiguous socket reservation for parallel workers."""
import socket


def hold_free_ports(count, floor=20000):
    """-> (lo, sockets): `count` contiguous ports, STILL BOUND. The bind is the claim: a
    check-then-close probe let two xdist workers derive the same range and the second's
    re-bind failed EADDRINUSE (measured 2026-11-29, -n 4). Callers listen() on the sockets
    they need and close the rest."""
    last = 65536 - count
    if not 1 <= floor <= last < 65536:
        raise ValueError("port range cannot fit")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    lo = max(floor, s.getsockname()[1])
    s.close()
    start = lo if lo <= last else floor
    lo = start
    wrapped = False
    while True:
        if lo > last:
            lo = floor
            wrapped = True
        if wrapped and lo >= start:
            raise OSError("no contiguous port range available")
        held = []
        blocked = None
        for p in range(lo, lo + count):
            sk = socket.socket()
            try:
                sk.bind(("127.0.0.1", p))
                held.append(sk)
            except OSError:
                sk.close()
                blocked = p
                break
        if blocked is None:
            return lo, held
        for sk in held:
            sk.close()
        lo = blocked + 1
