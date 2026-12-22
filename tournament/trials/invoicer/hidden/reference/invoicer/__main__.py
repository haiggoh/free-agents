"""python3 -m invoicer FILE [--code CODE] -> 'TOTAL: <euros>' (reference CLI)."""
import argparse
import sys

from .core import total_cents


def main(argv=None):
    ap = argparse.ArgumentParser(prog="invoicer")
    ap.add_argument("file")
    ap.add_argument("--code")
    a = ap.parse_args(argv)
    try:
        with open(a.file, encoding="utf-8-sig", newline=None) as f:
            lines = [l.rstrip("\r\n") for l in f]
    except OSError as e:
        print(f"invoicer: cannot read {a.file}: {e.strerror}", file=sys.stderr)
        return 1
    try:
        cents = total_cents(lines, a.code)
    except (ValueError, ArithmeticError) as e:
        print(f"invoicer: {e}", file=sys.stderr)
        return 1
    print(f"TOTAL: {cents // 100}.{cents % 100:02d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
