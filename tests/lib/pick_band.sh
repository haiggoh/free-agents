#!/usr/bin/env bash
# tests/lib/pick_band.sh — the ONE way a shell suite gets its fixture proxy band
# (LA_REMOTE_PROXY_PORT_MIN/MAX). Sourced by the suites; executed only for --help.
#
# 0.68.0 (FU-B2): four headless suites hard-coded 4180-4189, inside the LIVE proxy
# band 4141-4210 — concurrent copies raced on the same 10 ports and the losers died
# with "port 4180 answers, but its listener is pid X, not this run's proxy". Each
# suite now holds a per-run block of free ports picked from the OS OUTSIDE the live
# bands, so concurrent suites scan disjoint bands.
#
# pick_band_hold <count> <statefile> -> echoes "<pid> <lo> <hi>"; the ports stay
#   BOUND (the bind is the claim) until pick_band_release kills the holder, so two
#   concurrent pickers can never derive the same block (measured 2026-11-29: a
#   check-then-close probe let two workers re-derive and re-bind the same range).
# pick_band_release <pid> -> frees the band; call it right before the launch that
#   will bind it (the launcher scans MIN..MAX and must find the ports free).
#
# Never picked: 4141-4210 (remote-proxy band, live sessions) and 8000-8010 (local
# inference), nor any port whose block would reach into them or past 65535 — the
# launcher also probes MAX+1..MAX+20 for a scratch port.
#
# Usage (sourced):
#   . tests/lib/pick_band.sh
#   _band="$(pick_band_hold 10 "$T/band")" || exit 1
#   read -r BAND_PID BAND_LO BAND_HI <<<"$_band"
#   ... LA_REMOTE_PROXY_PORT_MIN="$BAND_LO" LA_REMOTE_PROXY_PORT_MAX="$BAND_HI" ...
#   pick_band_release "$BAND_PID"   # before each launch, and in the EXIT trap

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  case "${1:-}" in
    -h|--help)
      sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "usage: . $0   (source it; then pick_band_hold/pick_band_release — see --help)" >&2
      exit 2
      ;;
  esac
fi

pick_band_hold() { # <count> <statefile> — bind a contiguous free block and HOLD it
  local count="${1:-10}" state="${2:?pick_band_hold: statefile required}"
  rm -f "$state"
  # stdout/stderr to /dev/null: the holder outlives this function, and an inherited
  # pipe would keep a `$(pick_band_hold ...)` substitution from ever returning.
  python3 - "$count" "$state" <<'PY' >/dev/null 2>&1 &
import os, socket, sys, time
count, state = int(sys.argv[1]), sys.argv[2]
PROTECTED = [(4141, 4210), (8000, 8010)]
def free(p):
    if p <= 1024 or p + count + 20 > 65535:
        return False
    return not any(lo <= q <= hi for q in range(p, p + count + 21) for lo, hi in PROTECTED)
while True:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); base = s.getsockname()[1]; s.close()
    if not free(base):
        continue
    held, blocked = [], None
    for p in range(base, base + count):
        if not free(p):
            blocked = p; break
        sk = socket.socket()
        try:
            sk.bind(("127.0.0.1", p)); held.append(sk)
        except OSError:
            sk.close(); blocked = p; break
    if blocked is None:
        with open(state, "w") as f:
            f.write("%d %d %d\n" % (os.getpid(), base, base + count - 1))
        break
    for sk in held:
        sk.close()
while True:
    time.sleep(3600)
PY
  local i=0
  while [ ! -s "$state" ] && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
  if [ -s "$state" ]; then
    cat "$state"
  else
    echo "pick_band_hold: no free ${count}-port block outside the live bands" >&2
    return 1
  fi
}

pick_band_release() { # <pid> — free the held band (idempotent)
  local pid="${1:-}"
  [ -n "$pid" ] && kill "$pid" 2>/dev/null
  return 0
}
