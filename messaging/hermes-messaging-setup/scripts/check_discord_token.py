#!/usr/bin/env python3
"""Verify a stored env var matches an expected value WITHOUT printing the secret.

Usage:
  python3 check_discord_token.py DISCORD_BOT_TOKEN "MTUyM...Rq7M"

Reads the key from ~/.hermes/.env, compares by sha256, and reports only
match/mismatch + length. Never prints the actual token.
"""
import hashlib
import os
import sys

ENV_PATH = os.path.expanduser(r"~/.hermes/.env")


def main():
    if len(sys.argv) != 3:
        print("usage: check_discord_token.py KEY EXPECTED", file=sys.stderr)
        sys.exit(2)
    key, expected = sys.argv[1], sys.argv[2]

    stored = None
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            for ln in f:
                if ln.split("=", 1)[0] == key:
                    stored = ln.strip().split("=", 1)[1]
                    break

    if stored is None:
        print(f"MISSING: {key} not found in .env")
        sys.exit(1)

    exp_h = hashlib.sha256(expected.encode()).hexdigest()
    got_h = hashlib.sha256(stored.encode()).hexdigest()
    print(f"matches expected: {exp_h == got_h}")
    print(f"stored length: {len(stored)} (expected {len(expected)})")
    sys.exit(0 if exp_h == got_h else 1)


if __name__ == "__main__":
    main()
