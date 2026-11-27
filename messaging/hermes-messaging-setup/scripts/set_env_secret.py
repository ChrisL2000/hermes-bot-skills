#!/usr/bin/env python3
"""Safely write/overwrite an env var in ~/.hermes/.env without echoing secrets.

Usage:
  python3 set_env_secret.py DISCORD_BOT_TOKEN "MTUyM...Rq7M"

- Token/password is passed as argv (not piped/echoed into shell history).
- Replaces an existing line for the same key, else appends.
- Never prints the secret value.
"""
import os
import sys

ENV_PATH = os.path.expanduser(r"~/.hermes/.env")


def main():
    if len(sys.argv) != 3:
        print("usage: set_env_secret.py KEY VALUE", file=sys.stderr)
        sys.exit(2)
    key, value = sys.argv[1], sys.argv[2]
    if "=" in key:
        print("key must not contain '='", file=sys.stderr)
        sys.exit(2)

    lines = []
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()

    new_line = f"{key}={value}"
    replaced = False
    for i, ln in enumerate(lines):
        if ln.split("=", 1)[0] == key:
            lines[i] = new_line
            replaced = True
            break
    if not replaced:
        lines.append(new_line)

    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    verb = "updated" if replaced else "appended"
    print(f"ok: {key} {verb} (bytes={len(value)})")


if __name__ == "__main__":
    main()
