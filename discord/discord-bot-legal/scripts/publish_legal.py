#!/usr/bin/env python3
"""Publish two local markdown files as PUBLIC GitHub gists for a Discord bot's
Terms of Service and Privacy Policy. Verifies the gh token has the `gist` scope
first, so it fails fast instead of after a 401/403.

Usage:
    python3 publish_legal.py <tos_file> <privacy_file> <bot_name>

Requires: `gh` CLI authenticated with a token whose scopes include `gist`.
"""
import subprocess
import sys

BOT = sys.argv[3] if len(sys.argv) > 3 else "Bot"


def run(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)


def main():
    if len(sys.argv) < 4:
        print("Usage: publish_legal.py <tos_file> <privacy_file> <bot_name>")
        sys.exit(2)

    tos, priv = sys.argv[1], sys.argv[2]

    # 1) Verify gh is authenticated with gist scope
    st = run("gh auth status")
    if st.returncode != 0:
        print("ERROR: gh not authenticated. Run `gh auth login` (browser flow) first.")
        print(st.stderr.strip())
        sys.exit(1)
    if "gist" not in st.stdout + st.stderr:
        print("ERROR: gh token lacks the `gist` scope. Regenerate a classic PAT with `gist` checked,")
        print("       or run `gh auth login` via the web browser flow, then retry.")
        sys.exit(1)
    print("[ok] gh authenticated with gist scope")

    # 2) Publish both as public gists
    for path, label in ((tos, "Terms of Service"), (priv, "Privacy Policy")):
        r = run(f'gh gist create --public "{path}" -d "{BOT} Discord Bot - {label}"')
        if r.returncode == 0:
            # gh prints the gist URL on its own line
            for line in r.stdout.splitlines():
                if "gist.github.com" in line:
                    print(f"{label}: {line.strip()}")
        else:
            print(f"FAILED {label}:")
            print(r.stderr.strip())
            sys.exit(1)


if __name__ == "__main__":
    main()
