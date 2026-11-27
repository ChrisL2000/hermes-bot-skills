---
name: discord-bot-legal
description: "Create and publish public Terms of Service and Privacy Policy documents for a Discord bot, hosted as public GitHub gists for clean shareable links."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
---

# Discord Bot Legal Docs (ToS & Privacy Policy)

When you stand up a Discord bot (e.g. via Hermes `hermes gateway`), you typically need a
publicly reachable Terms of Service and Privacy Policy — Discord's bot verification and good
practice both expect them. This skill produces both documents and publishes them as **public
GitHub gists** so you get clean, shareable URLs.

## When to use
- User asks for a ToS / Privacy Policy for their Discord bot.
- User needs public, linkable legal docs for a Discord bot invite page or `/info` command.

## Steps
1. Copy the two templates from `templates/` (adjust bot name, dates, contact method).
2. Save them locally (e.g. `terms_of_service.md`, `privacy_policy.md`).
3. Publish as public gists. Requires a `gh` token with the `gist` scope — see the `github-auth`
   skill and **verify scopes first** (`gh auth status` must show `gist`). The bundled
   `scripts/publish_legal.py` does the scope check + both creates for you:
   ```bash
   python3 scripts/publish_legal.py terms_of_service.md privacy_policy.md "Zeppo"
   ```
   Or manually:
   ```bash
   gh gist create --public terms_of_service.md -d "Zeppo - Terms of Service"
   gh gist create --public privacy_policy.md   -d "Zeppo - Privacy Policy"
   ```
4. Output both gist URLs to the user.
5. (Optional) Point the bot's `/info` command or invite description at the two links.

## Pitfalls
- **Verify the gh token scopes BEFORE publishing** (`gh auth status` → must show `gist`). A
  scope-less or invalid token 401s/403s — see `github-auth` for the full error-semantics table.
- Gists are public. Don't put secrets in them.
- These templates are starting points, not legal advice. For GDPR/CCPA compliance, have a
  qualified attorney review.
- Discord bot connection itself is verified via `hermes` gateway logs (`grep discord ~/.hermes/logs/gateway.log`),
  not by querying discord.com's API (sandbox IPs are often Cloudflare-blocked → 403).

## References
- `templates/terms_of_service.md` — starter ToS for a Discord/AI bot.
- `templates/privacy_policy.md` — starter Privacy Policy (message content, Discord IDs, AI provider sharing).
- `scripts/publish_legal.py` — scope-checked gist publisher (run `python3 scripts/publish_legal.py terms_of_service.md privacy_policy.md "Zeppo"`).

## GitHub auth note (critical)
Before publishing, `gh` must be authenticated with the `gist` scope. To avoid the silent-failure
loop seen in practice (401/403 on gist create), verify first:
```bash
gh auth status    # must list 'gist' under "Token scopes"
```
If it shows "none" or lacks `gist`, run `gh auth login` (web browser flow) — the most reliable
path — or regenerate a classic PAT with `gist` checked. Do NOT hand-edit or paste truncated
tokens; GitHub returns 401 "Bad credentials" and the publish silently fails. See the `github-auth`
skill for the full error-semantics table (401=invalid, 403=missing scope, 404 on POST /gists often
masks an unauthorized token).
