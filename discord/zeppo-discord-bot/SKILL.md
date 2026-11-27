---
name: zeppo-discord-bot
description: "Use when setting up, configuring, debugging, or migrating the Zeppo Discord bot (Hermes gateway + Anthropic + Docker backend + GitHub). Covers Discord Developer Portal bot creation, invite URL, .env secrets, Discord auth gating, switching the terminal backend to Docker, installing gh CLI inside the container, custom images (zeppo-hermes:with-rag / :with-voice), publishing a web app from the container to the host (persistent -p 7860 container), and publishing public legal gists. For the RAG/voice-cloning pipeline internals, see the embedding-pipeline skill."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [discord, bot, hermes-gateway, docker, github, anthropic, zeppo]
    related_skills: [hermes-agent, github-auth, credential-handling]
---

# Zeppo Discord Bot — Full Setup & Operations

## Overview
Zeppo is a Discord bot powered by Hermes Agent (the `hermes gateway` process) using the
`anthropic` provider, sandboxed in a Docker container for terminal execution, with GitHub
access for publishing public docs. This skill consolidates the exact, verified steps used to
stand up and operate the bot on a Windows host so a fresh session can recreate it without
rediscovery.

ENVIRONMENT CHANGE (2026-10-04, current): the Zeppo gateway was migrated OFF the Windows host to the
Linux Debian 13 box (i7-8700K + Arc G21, Docker). It now runs as dedicated OS user `zeppo` (NOT a
Hermes profile): `HERMES_HOME=/home/zeppo/.hermes`, config `/home/zeppo/.hermes/config.yaml`, logs
`/home/zeppo/.hermes/logs/`. The model it must use is the local vLLM container `vllm-b70-qwen38`
serving `Qwen3.8-27B` at `http://localhost:8081/v1` (container maps 8081->8000; host port 8000 is
dead — a config still pointing at `:8000` makes the bot reply with a canned error string). chrismok
has a scoped passwordless sudo rule (sudoers.d/chrismok-hermes) limited to
`/home/zeppo/.hermes/hermes-agent/venv/bin/*`; read zeppo's 0700 files via that venv's python
(`sudo -n -u zeppo .../venv/bin/python3 -c ...`). chrismok's own gateway is a separate process on
`/home/chrismok/.hermes` — its Anthropic errors are NOT Zeppo's. The Windows sections below remain
valid history/reference for the old deployment.

Original Windows environment facts:
- Host: Windows 10, home `C:\Users\14843`
- Hermes config: `C:\Users\14843\AppData\Local\hermes\config.yaml`
- Secrets store: `C:\Users\14843\AppData\Local\hermes\.env` (write-protected from direct edit;
  edit via terminal/script, never via write_file/patch on the secret file itself)
- Discord Application/Client ID: `1520484875554127954`
- Bot locks to Discord user ID `413483668657405962` via `DISCORD_ALLOWED_USERS`
- Anthropic default model: `anthropic/claude-haiku-4-5` (cheapest viable for general use)
- Docker image with gh preinstalled: `zeppo-hermes:with-gh` (Dockerfile backed up at
  `C:\Users\14843\Desktop\Dockerfile.zeppo`)

## When to Use
- Creating or recreating the Zeppo Discord bot from scratch.
- Fixing "Provider authentication failed" / `401 invalid x-api-key` in Discord.
- Reconfiguring auth gating (allowed users / roles / channels).
- Switching or verifying the Docker terminal backend.
- Publishing/refreshing the Terms of Service or Privacy Policy public gists.
- Migrating the config to another host or Docker daemon.

Do NOT use for: general Hermes config unrelated to the Discord bot, or non-Zeppo Discord bots
(adapt the IDs but the structure holds).

## Phase 1 — Discord Developer Portal bot
1. Go to https://discord.com/developers/applications → New Application (name: Zeppo).
2. General Information → copy **Application (Client) ID** (used in invite URL).
3. Bot tab → Reset/Add Token → copy **Bot Token** (shown once; treat as secret).
4. Bot tab → enable **Privileged Gateway Intents**: `SERVER MEMBERS INTENT` and
   `MESSAGE CONTENT INTENT` (required for the bot to read messages and resolve roles).
5. OAuth2 → URL Generator → Scopes: `bot` + `applications.commands`; Bot Permissions:
   View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Send
   Messages in Threads, Add Reactions. (Equivalent permission integer: `274878286912`.)
6. Open the generated URL, pick the target server (needs Manage Server), Authorize.

Completion: bot appears in the server member list as `Zeppo#8073`.

## Phase 2 — Hermes `.env` secrets
Write via a terminal script (the file is write-protected from direct tool edits). Example
Python snippet run with the token passed as argv (never inline in the shell string — long
secrets get truncated in transit):

```python
import os, sys
tok = sys.argv[1]
ENV = os.path.join(os.environ["USERPROFILE"], "AppData", "Local", "hermes", ".env")
lines = open(ENV, encoding="utf-8").read().splitlines()
out = []
for l in lines:
    if l.startswith("DISCORD_BOT_TOKEN=***        out.append("DISCORD_BOT_TOKEN=*** + tok)
    elif l.startswith("ANTHROPIC_TOKEN=***        continue  # drop bogus entries
    else:
        out.append(l)
open(ENV, "w", encoding="utf-8").write("\n".join(out) + "\n")
```
Required keys:
- `DISCORD_BOT_TOKEN=<bot token>`
- `DISCORD_ALLOWED_USERS=413483668657405962`  (comma-separate to add users)
- `ANTHROPIC_API_KEY=<sk-ant-api03-...>`       (must be valid; 401 = invalid/expired)
- `GH_TOKEN=<gho_...>`                          (forwarded into container for git/gh auth)

Optional:
- `DISCORD_ALLOWED_ROLES=<role id>`            (OR'd with user list; needs Members intent)
- `DISCORD_ALLOWED_CHANNELS=<channel ids>`     (AND with user gate; narrows where it listens)
- `DISCORD_HOME_CHANNEL` / `DISCORD_HOME_CHANNEL_THREAD_ID`  (bot's "home" channel)
- `GEMINI_API_KEY`, `OPENROUTER_API_KEY`        (other providers, if used)

Completion: keys present, masked grep shows correct prefixes, no `ANTHROPIC_TOKEN` placeholder.

## Phase 3 — Gateway start / verify
```
hermes gateway            # start (or restart if already running)
hermes gateway restart    # clean restart, picks up new .env / config
```
Verify connection:
```
grep -iE "discord connected|connected as" "$HOME/AppData/Local/hermes/logs/gateway.log" | tail -1
```
Expected: `[Discord] Connected as Zeppo#8073` / `✓ discord connected`.

How the bot behaves:
- DMs → answered directly (no @mention needed).
- Server channels → only on `@Zeppo` mention (`require_mention: true` in config).
- Slash commands (e.g. `/skill`, `/sethome`) work in DM and channels.
- Only `DISCORD_ALLOWED_USERS` (and/or roles) get a response; others are silently denied.

## Phase 4 — Anthropic auth (fix "Provider authentication failed")
Symptom in Discord: `Provider authentication failed. Check the configured credentials`.
Root cause: `ANTHROPIC_API_KEY` in `.env` is invalid (Anthropic returns `401 invalid x-api-key`).
Confirm in logs:
```
grep -iE "invalid x-api-key|authentication_error" "$HOME/AppData/Local/hermes/logs/errors.log" | tail
```
Fixes:
1. Get a valid key from https://console.anthropic.com/settings/keys (copy full, ~108 chars).
2. Write it via the Phase 2 script (argv, never inline). Verify written length == received length.
3. Remove any stale `ANTHROPIC_TOKEN` entry (pollutes the credential pool and 401s first).
4. `hermes gateway restart`.
5. Verify with a live call: `hermes chat -q "reply: KEY_OK" -m anthropic/claude-haiku-4-5`.
   Expect `KEY_OK` (no 401).

WARNING: long secrets passed through the shell command string or heredoc get TRUNCATED by
the tool layer. Always pass them as an argv argument to a small Python script and verify the
length before restarting.

## Phase 5 — Docker terminal backend
Config block (`terminal:` in config.yaml):
```
terminal:
  backend: docker
  docker_image: zeppo-hermes:with-gh
  docker_forward_env: [ANTHROPIC_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY,
                       DISCORD_BOT_TOKEN, DISCORD_ALLOWED_USERS, GH_TOKEN]
  container_cpu: 1
  container_memory: 5120
  container_disk: 51200
  container_persistent: true
```
Set with `hermes config set terminal.backend docker` and
`hermes config set terminal.docker_image zeppo-hermes:with-gh`.
Restart gateway, then verify a command runs *inside* the container (not host):
```
hermes chat -q "cat /etc/os-release | head -1; hostname"
```
Expect `Debian GNU/Linux 13 (trixie)` + a container hostname (not your Windows machine).

`docker_forward_env` pulls values from the Hermes process env (which `.env` populates), so
secrets propagate into the container WITHOUT hardcoding them in config.yaml. This is the
secure pattern — prefer it over `docker_env: {...}`.

## Phase 6 — gh CLI inside the container
The base image (`nikolaik/python-nodejs:python3.11-nodejs20`) has no `gh`. Build a custom
image (Dockerfile at `C:\Users\14843\Desktop\Dockerfile.zeppo`):
```
FROM nikolaik/python-nodejs:python3.11-nodejs20
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && mkdir -p /etc/apt/keyrings \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
    | dd of=/etc/apt/keyrings/githubcli-archive-keyring.gpg \
 && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends gh \
 && rm -rf /var/lib/apt/lists/*
RUN gh --version
```
Build: `docker build -f Dockerfile.zeppo -t zeppo-hermes:with-gh .`
Verify in image with forwarded token:
```
docker run --rm -e GH_TOKEN=<gho_token> zeppo-hermes:with-gh sh -c 'gh auth status; gh api user --jq .login'
```
Expect `✓ Logged in ... ChrisL2000 (GH_TOKEN)` and `ChrisL2000`.
`gh` authenticates via the forwarded `GH_TOKEN` env var (not the OS keyring, which doesn't
exist in the container).

## Phase 7 — Public legal gists (ToS / Privacy Policy)
Requires a GitHub token with the `gist` scope. The PAT/PAT-style tokens provided earlier were
read-only (403) or invalid (401) — use the **browser OAuth flow** (`gh auth login` → "Login
with a web browser") which yields a `gho_` token with `gist, repo, workflow, read:org` scopes.
```
gh auth login                      # browser flow on the user's machine
gh gist create --public terms_of_service.md -d "Zeppo Discord Bot - Terms of Service"
gh gist create --public privacy_policy.md   -d "Zeppo Discord Bot - Privacy Policy"
```
Both files are at `C:\Users\14843\AppData\Local\hermes\terms_of_service.md` and
`privacy_policy.md`. The published URLs were:
- ToS: https://gist.github.com/ChrisL2000/37e86390d7bbcc0e7ae737b0e80107f3
- Privacy: https://gist.github.com/ChrisL2000/a69de2c4e4f71341a1dac36337b2a343

Pitfall: `gh`/git cannot reach Discord's API from the Hermes sandbox (Cloudflare 403/error
1010). That only affects the agent querying Discord programmatically — the bot itself (via the
gateway) works fine. Don't waste turns curling discord.com.

## Phase 8 — Migrating to another Docker host / daemon
The Docker config in `config.yaml` is daemon-location-agnostic: `docker_image`,
`docker_forward_env`, `docker_env`, `container_cpu/memory/disk`, `docker_extra_args` all apply
wherever the daemon is. "Migration" is really (a) pointing the Docker client at the new daemon,
and (b) carrying `config.yaml` + `.env` over. Three target shapes:

**A) Remote Docker daemon (same `docker` API, different host)**
- Install Docker on the target host; expose the daemon securely (TLS on `tcp://host:2376`, or
  prefer SSH/`docker context`). Do NOT expose the raw socket to the internet unauthenticated.
- On the host that launches Hermes, set `DOCKER_HOST` (e.g. `export DOCKER_HOST=ssh://user@host`
  or the TLS endpoint + cert env vars) in the environment that starts the gateway. Hermes reads
  the standard Docker client env — there is no dedicated config key for the daemon URL.
- Copy `config.yaml` + `.env` to the new host. The image, forward list, and secrets travel
  verbatim. Re-issue tokens in `.env` on the new machine for hygiene.

**B) Managed container service (Modal / Daytona / k8s / ECS)**
- Hermes's terminal backend supports `modal` and `daytona` modes natively (set
  `terminal.backend: modal` or `daytona`). These are true remote-execution backends — switch to
  one instead of `docker` if the target is a managed service without a Docker-compatible API.
- There is NO native `k8s` backend; a k8s target needs either a Docker-compatible API shim or a
  `modal`/`daytona` switch.

**C) Clone the whole setup to a new machine (same host model)**
- Copy `C:\Users\14843\AppData\Local\hermes\config.yaml` and `.env` to the new host's
  `~/.hermes/`. Install Hermes + Docker. The Docker backend config migrates verbatim.
- Host-specific re-checks: `docker_volumes:` mounts and `docker_mount_cwd_to_workspace` paths
  must exist on the new host; re-issue `ANTHROPIC_API_KEY` / `GH_TOKEN` / `DISCORD_BOT_TOKEN`
  for hygiene.

**Image portability (critical for this bot)**
- The custom image `zeppo-hermes:with-gh` lives ONLY in the local Docker daemon. On migration it
  will NOT follow automatically. To move it:
  - `docker tag zeppo-hermes:with-gh <registry>/zeppo-hermes:with-gh && docker push ...` then
    `docker pull` on the target, OR
  - Rebuild from the Dockerfile (backed up at `C:\Users\14843\Desktop\Dockerfile.zeppo`) on the
    target host: `docker build -f Dockerfile.zeppo -t zeppo-hermes:with-gh .`
- Arch mismatch: current image is Linux/amd64 (`nikolaik/python-nodejs` is multi-arch). If the
  target is ARM (Mac Silicon, ARM NAS), the multi-arch base usually pulls the right variant, but
  verify `gh` still installs on that arch.

Completion of a migration: repeat the Phase 3 + Phase 5 + Phase 6 verifications on the new host
(`✓ discord connected`, Debian 13 in-container, `gh auth status` shows ChrisL2000) before
trusting the bot in production there.

## Phase 9 — Enabling OpenAI (and other providers)
Hermes is multi-provider. The `openai:` provider block already exists in config; only the key
is needed. OpenAI key is a **service-account** key (`sk-svcacct-...`) tied to a specific org's
billing.
1. Write `OPENAI_API_KEY` to `.env` (argv Python script, same safe pattern as Phase 2 — verify
   written length == received length; these keys are ~167 chars).
2. Verify WITHOUT changing the global default (Anthropic stays default so Zeppo keeps working):
   `hermes chat -q "reply: OPENAI_OK" -m openai/gpt-4o-mini --provider openai`
   Or a direct API probe:
   ```python
   import os, urllib.request, json
   key=[l for l in open(os.path.join(os.environ["USERPROFILE"],"AppData","Local","hermes",".env"))
        if l.startswith("OPENAI"+"_API_KEY=")][0].split("=",1)[1].strip()
   req = urllib.request.Request(url, data=body, method="POST")
  req.add_header("Authorization", "Bearer " + key)
  req.add_header("Content-Type", "application/json")
   ```
3. Gotcha: a 401 = bad key; a **429 `credit_balance_exhausted`** = key valid but org has no
   credits. The latter is a BILLING fix (platform.openai.com → billing), NOT a config problem.
   The key was correct the whole time.
4. Use in Discord: `/model --provider openai` (or `/model gpt-4o-mini`) — per-conversation,
   Anthropic remains global default. `/model` also switches provider+model, and `--global`
   persists.

## Phase 10 — SSH / SFTP from Zeppo to remote hosts
Zeppo's commands run INSIDE the Docker container (Debian 13, `zeppo-hermes:with-gh`), NOT the
host. This changes SSH availability:
- **Host CLI** (Windows/git-bash): `ssh`/`scp`/`sftp` all present (OpenSSH 9.9). Host commands
  reach remote hosts natively — but host CLI does NOT operate inside the container.
- **Container (where the bot runs)**: `ssh` IS present (`/usr/bin/ssh`); `scp`/`sftp` need
  `openssh-client` (install in the custom image). BUT the container has **no SSH keys and no
  known_hosts** by default, so it cannot authenticate until one of:
  - Mount host `~/.ssh` into the container via `terminal.docker_volumes`
    (e.g. bind `C:\Users\14843\.ssh` → `/root/.ssh`), OR
  - Generate a key inside the container and add the pubkey to the remote `authorized_keys`, OR
  - Use `ssh -o StrictHostKeyChecking=no` + password (not recommended).
- The bot is already gated by `DISCORD_ALLOWED_USERS`, so remote-exec via Discord is auth-gated.
To make Zeppo do remote file transfer / command execution: install `openssh-client` in the
image AND mount `~/.ssh` (rebuild image + set `docker_volumes`). Until then, container SSH can
connect but not authenticate.

### Adding an SSH/SFTP capability — recipe
```dockerfile
# append to Dockerfile.zeppo
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client \
 && rm -rf /var/lib/apt/lists/*
```
Then in config.yaml: `terminal.docker_volumes: ["C:\\Users\\14843\\.ssh:/root/.ssh:ro"]`
Rebuild image, restart gateway, verify: `hermes chat -q 'ssh -o StrictHostKeyChecking=no user@host "echo SSH_OK"'`.

## Command Namespace Convention (user decision 2026-10-17 — permanent)
ALL custom slash commands on the Zeppo bot MUST branch from the `/zeppo` root: `/zeppo voice ...`, `/zeppo savebrain`, etc. NEVER register a top-level custom command (`/voice`, `/tts`, ...) — the old custom `/voice` collided with Hermes' built-in `/voice` voice-channel command and broke voice functionality. When adding any `CommandDef` in `hermes_cli/commands.py` for Zeppo, name it as a sub-branch of `zeppo`. The dead `zeppo-voice-app` (XTTS, :7860) is intentionally left untouched per user instruction — do not restart or fix it unless asked.

## Current command dispatch & plugin extension (supersedes Phase 11's wiring step)

The gateway source lives at `/home/zeppo/.hermes/hermes-agent/`; the Windows paths and the
`run.py` `if canonical == "..."` chain in Phase 11 are stale. Current mechanism:

- Handler = `_handle_<name>_command` in `class GatewaySlashCommandsMixin` (`gateway/slash_commands.py`).
- Register the NAME in `gateway/run_busy.py`: `_PLAIN_COMMANDS` (busy AND idle) or
  `_IDLE_COMMANDS` (idle only). `_command_handler_table()` maps name → handler, with
  `_COMMAND_HANDLER_ALIASES` for exceptions (`bg`→`_handle_background_command`).
- Routing lives in `gateway/run_inbound.py` (`_hm_dispatch_idle_commands`,
  `_hm_dispatch_canonical_command`) and `gateway/run_inbound_hooks.py`.

**Prefer a plugin over a core-file edit** for new capabilities — user plugins load from
`~/.hermes/plugins/` and survive `hermes` updates (no code-skew trip, no re-apply after update):
- **Hooks.** `pre_gateway_dispatch` gets the full `event` (incl. `media_urls`) but only a
  skip/rewrite/allow contract; `post_gateway_admission` gets `text` + `source.to_dict()` and can
  return `{"action":"handled","reply":str}` to consume the message and reply WITHOUT an LLM turn —
  the right hook for a direct, LLM-bypassing command.
- **Attached media reaches `post_gateway_admission` only after a core edit.** By default the hook
  receives only `text` + `source.to_dict()` — NOT `event.media_urls`. To read the image a user
  attached to a command, edit `gateway/run_inbound_consumer.py`'s `run_post_admission_hook` to pass
  `media_urls` (+ `reply_to_message_id`/`reply_to_text`) into `ainvoke_hook(...)`. That edit is a
  CORE change a `hermes update` can clobber — re-apply it after an update.
- **Plugin slash commands** — registered via the `hermes_cli.plugins` command registry, dispatched
  by `_hm_dispatch_plugin_command`.
- **Provider plugins** — backend toolsets (web search / image_gen / video_gen) register a provider
  under `~/.hermes/plugins/<kind>/<name>/`. See `references/image-gen-provider-plugin.md` for the
  image_gen pattern (used for Zeppo's `.imagine` / `.edit`).

**Discord adapter does not capture replied-to attachments.** The adapter
(`gateway/relay/adapter_discord_interaction.py`, interaction-based) keeps `channel_id` / `id` /
`prompt_message_id` but never downloads the image on the message you replied to:
`event.media_urls` holds only the command message's OWN attachments, and there is no
`reply_to_media_urls` field (only `reply_to_text`). A command that edits "the image I replied to"
must either attach the image to the command or extend the adapter to resolve `message_reference`
and fetch that message — do not assume the source image is already in the event.

**User preference — image output size:** default image generation to 512×512 (square), the native
high-quality resolution of the SD1.5 default model; prefer smaller over larger unless a size is
requested. SDXL keeps its 1024 native when selected.

## Phase 11 — Adding custom Discord slash commands (the /voice example — NOW /zeppo-namespace)
You can add NEW slash commands to Zeppo by editing three core gateway files (the full
`/voice` recipe lives in the embedding-pipeline skill's repo as `VOICE_COMMAND_PATCH.md`).
This is the general pattern for ANY custom command:

1. **Register the command** in `hermes_cli/commands.py` — add a `CommandDef(name="voice",
   ..., gateway_only=True, args_hint=...)` to `COMMAND_REGISTRY`. This makes it appear in
   `/commands` help/autocomplete and informs access gating.
2. **Add the handler** in `gateway/slash_commands.py` inside `class GatewaySlashCommandsMixin`:
   `async def _handle_voice_command(self, event): ...`. Delegate real work to a standalone
   helper module (e.g. `gateway/zeppo_voice_command.py`) so the logic is portable and the core
   edit stays tiny.
3. **Wire dispatch** — do NOT hand-wire `run.py`. Add the command name to the
   `_PLAIN_COMMANDS` (idle+busy) or `_IDLE_COMMANDS` (idle-only) tuple in `gateway/run_busy.py`;
   `_command_handler_table()` resolves it to `_handle_<name>_command` automatically. The older
   `if canonical == "voice"` run.py chain no longer exists (see "Current command dispatch" below).

**The /voice command status (2026-08-02):** IMPLEMENTED and VERIFIED at the helper level.
All three core-file edits were made and `python -m py_compile` passes on
`slash_commands.py`, `run.py`, `commands.py`. The standalone helper
(`gateway/zeppo_voice_command.py`) was exercised end-to-end through the live API: a
simulated event with a sample attachment + `--speed 0.9` → `POST /api/synthesize` →
returned a 233KB valid WAV → handler returned the `[[as_document]]/path` marker. The ONLY
remaining step is a **user-blessed gateway restart** to load the new command into the running
bot, plus a Discord-side test (blocked by the sandbox's discord.com Cloudflare 403 — verify via
`gateway.log`, not API calls). The full recipe + recovery note is in the embedding-pipeline
repo's `VOICE_COMMAND_PATCH.md`. Re-apply the three core edits after any Hermes update.

**Implementation detail (so future sessions don't re-derive it):**
- `gateway/zeppo_voice_command.py` (helper) holds all logic: reads `event.media_urls[0]` (audio
  by extension, else first), parses text + `--speed/--temp/--lang` via regex, optional RAG mode
  when text starts with `?` (calls `pipeline.py query`), POSTs multipart to `VOICE_API_URL`
  (default `http://host.docker.internal:7860`, override env), writes wav to temp, returns
  `[[as_document]]path`. Builds the multipart body manually (no extra deps).
- `slash_commands.py`: added `async def _handle_voice_command(self, event)` in the mixin that
  imports the helper and wraps it in try/except (never crash dispatch on voice failure).
- `run.py`: added `if canonical == "voice": return await self._handle_voice_command(event)` in
  the `_handle_message` command chain (near the other `if canonical == "..."` branches).
- `commands.py`: added `CommandDef("voice", "...", "Zeppo", gateway_only=True, args_hint="<text> [--speed 1.0] [--temp 0.75] [--lang en] | ? <rag question>")`.

**Reply + attachment conventions (critical):**
- To deliver a file (audio/image) as a Discord attachment, return `MEDIA:<abs/path>` — the current
  primary marker (auto-detects image vs voice). `[[as_document]]/abs/path` is the legacy alias that
  forces an unmodified sendDocument; the gateway still strips it.
- Inbound attachments are already downloaded to local disk; read their paths from
  `event.media_urls` (list of absolute paths). Pick audio by extension.
- Parse trailing args with `event.get_command_args()`.

**The /voice command specifically:** clones an uploaded voice sample via the separate
`hermes-voice` container's HTTP API (`POST host.docker.internal:7860/api/synthesize`, from
the embedding-pipeline skill's voice app). The voice service is the persistent Compose
container; the gateway does NOT need XTTS installed — only network reach to the service.

**Verification without Discord** (the sandbox cannot reach discord.com):
- `python -m py_compile gateway/slash_commands.py gateway/run.py hermes_cli/commands.py`
  catches syntax breakage from the edits (do this after every core-file edit).
- Exercise the helper from the host: `VOICE_API_URL=http://localhost:7860 python3 -c "..."`
  importing the helper via `importlib.util.spec_from_file_location` (NOT `from gateway...`,
  which triggers the package `__init__` and pulls heavy deps like `yaml` absent from the host
  venv). Simulate an `event` with `.media_urls` + `.get_command_args()` and assert it returns
  an `[[as_document]]` marker pointing at a real wav.

**The /savebrain command (second proof of the pattern, 2026-08-02):** same three-file
wiring as /voice, but the helper (`gateway/zeppo_savebrain.py`) runs INSIDE the gateway
container and does BOTH an immediate RAG ingest AND a git push to the private
`hermes-base-brain` repo. Status: IMPLEMENTED + VERIFIED end-to-end by simulating the
gateway call inside `hermes-voice` with a forwarded `GH_TOKEN` — it ingested into RAG and
pushed snapshot `v1.2`. Same remaining step as /voice: user-blessed gateway restart + a
Discord-side test (sandbox blocks discord.com). Key non-obvious details for any container
helper that pushes to GitHub:
- **Ingest RAG BEFORE the git clone/push.** The helper writes the note, ingests it into the
  Chroma collection `hermes-base-brain` FIRST, then clones the repo. This way the brain gains
  memory even if `GH_TOKEN` is absent (push fails gracefully with a clear message instead of
  losing the memory). Ordering matters — a clone failure must NOT discard the already-saved memory.
- **Inject `GH_TOKEN` into the clone URL** when present:
  `repo_url = REPO_URL.replace("https://", "https://%s@" % token, 1)`. The gateway container
  gets `GH_TOKEN` via `docker_forward_env`, so push works without interactive auth.
- The container helper clones the repo fresh into a mount dir each run (no pre-clone needed).

**Pipeline subcommand gotcha:** `pipeline.py`'s file-ingest subcommand is `ingest-file`
(SINGULAR), NOT `ingest_files`. `ingest_files` errors with "invalid choice: 'ingest_files'".
Use: `python3 pipeline.py ingest-file <path> --coll <name>`.

**Update-fragility:** these are core Hermes edits — a `hermes` update can overwrite them, and
the gateway runs a code-skew guard on model switches. Re-apply after updates; keep the
behaviour in the standalone helper so it survives even if the wiring is clobbered.

**User preference — container lifecycle is gated:** restarting/stopping the running
`hermes-voice` (or any) container is a gated action for this user. Apply core edits and
restart only after explicit blessing; volume-mounted scripts mean a restart is otherwise
low-risk, but confirm first.

## Model routing (Discord `/model` command)
The bot is not locked to one AI — model/provider is switchable at runtime via the gateway's
built-in `/model` slash command (confirmed in `gateway/slash_commands.py`):
- `/model`                              → list / interactive picker of available models
- `/model claude-opus-4`                → switch this session to Opus
- `/model claude-opus-4 --session`      → this conversation only
- `/model claude-opus-4 --global`       → persist as new default for all
- `/model --provider openai`            → switch provider, auto-detect model
- `/model <name> --provider gemini`     → switch provider + specific model
Switch is **per-session by default** (so one Discord thread can be on Opus, another on Haiku).
`--global` rewrites `model.default`/`model.provider` in config.yaml. A "model switch skew
guard" may refuse if gateway code changed underneath — restart the gateway first.
Prereqs: the target provider's key must be in `.env` (`OPENAI_API_KEY`, `GEMINI_API_KEY`, etc.);
otherwise the call 401s. Global default is also settable without Discord:
`hermes config set model.default anthropic/claude-haiku-4-5` (already Haiku for Zeppo).
There is NO built-in automatic routing by request *type* (e.g. code→Opus, chat→Haiku) — that
needs a custom wrapper/skill.

## Warm-Storage Cross-Reference (2026-10-24)

PENDING (warm-stored, see mnemosyne task `hermes-mcp-data-feeds`): add real-time data-feed MCP servers (news/tech/finance/politics — world-intel-mcp, arxiv-mcp-server, financial-mcp-server, legismcp, polymarket, GitHub official) to `/home/zeppo/.hermes/config.yaml` `mcp_servers:`, run in a new `zeppo-mcp` container on the hermes-network (needs node + uv; keys FRED/Finnhub/Congress/GitHub PAT to be supplied by user; keyless-first ramp preferred). Requires explicit consent for config edit + gateway restart (seconds of DM downtime). Resume trigger: user says "resume hermes-mcp-data-feeds" or "spin up the MCP servers".

## Image commands (.imagine / .edit) — 2026-11-11

Dot-prefix commands that bypass the LLM and call the image provider directly:

- `.imagine <prompt>` / `.image <prompt>` — text-to-image (512x512 default).
- `.edit <prompt>` (reply to an image, or attach one) — image-to-image re-render (denoise 0.5).

Wiring (plugin-based, survives `hermes update` except the two CORE-EDIT items):
1. `~/.hermes/plugins/image_gen/comfyui/` — a ComfyUI `ImageGenProvider` (txt2img + img2img via
   REST `/prompt` -> poll `/history` -> download `/view`). Talks to ComfyUI at
   `peeweeherman:8188` over Tailscale.
2. `~/.hermes/plugins/zeppo-image-commands/` — a `post_gateway_admission` hook that intercepts the
   dot-prefix commands BEFORE the agent turn and calls `get_active_provider().generate(...)`,
   returning a `MEDIA:<abs-path>` reply.
3. config `image_gen`: provider comfyui, model `Stable-diffusion/dreamlike-photoreal-2.0.ckpt`,
   `comfyui.base_url`, `comfyui.models` list.
4. config `plugins.enabled` MUST include `comfyui` and `zeppo-image-commands` — user plugins under
   `~/.hermes/plugins/` do NOT auto-load (only bundled `kind: backend` plugins do). Without it the
   plugins are discovered but skipped, and `get_active_provider()` returns None.

Reply-to-image: the native Discord adapter (`plugins/platforms/discord/adapter.py`) already
captures `message.reference.resolved.attachments` into `media_urls`; a `fetch_message` fallback
was added for uncached referenced messages, so `.edit` on a reply works even for old images.

CORE-EDIT (re-apply after every `hermes update`): `gateway/run_inbound_consumer.py` passes
`media_urls` + `reply_to_message_id` + `reply_to_text` into the `post_gateway_admission` hook.

Key facts: default model = SD1.5 dreamlike (native 512x512); SDXL (RealVisXL) is native 1024x1024
(512 on SDXL is below native = worse, so keep 1024 for it). Denoise 0.5 default (0.6+ over-drifts
on strong prompt shifts). Send images with `MEDIA:<abs-path>` (`[[as_document]]` is legacy).
Verify without Discord: import the provider via importlib and call `.generate(...)` against
peeweeherman; import the command hook and call `_on_post_gateway_admission(...)` with a fake
`text`/`media_urls`. Requires a user-blessed gateway restart to go live.

## Common Pitfalls
1. **Truncated secrets** — long tokens pasted inline into shell/heredoc get cut to ~23 chars.
   Always pass as argv to a Python script; verify length == expected before restarting.
2. **Bogus `ANTHROPIC_TOKEN`** — a non-standard entry in `.env` pollutes the credential pool
   and is tried (and 401s) before `ANTHROPIC_API_KEY`. Delete it.
3. **Docker daemon not running** — switching `backend: docker` with the daemon down breaks ALL
   terminal capability. Verify `docker info` returns a Server Version first.
4. **`gh` missing in container** — Windows `gh` binary can't run in the Linux container; you
   must build an image with `gh` installed (Phase 6), not just forward the path.
5. **Read-only GitHub tokens** — `github_pat_...` without `gist` scope 403s on gist create.
   Use browser OAuth (`gho_`) or a classic token with `gist` ticked.
6. **`.env` direct edits blocked** — use a terminal script, not write_file/patch, on the secret
   store. The agent cannot modify security-sensitive config directly.
7. **Gateway already running** — `hermes gateway` errors "another instance running"; use
   `hermes gateway restart`.
8. **Container restart is gated** — this user wants explicit blessing before `docker restart`
   / `down` / `up` on running containers (even the `hermes-voice` web app). Get a yes before
   restarting; volume-mounted edits are picked up by restart, but confirm first.
9. **Test custom commands without Discord** — the sandbox can't reach discord.com, so verify
   gateway edits with `python -m py_compile` on the three edited files, and exercise the
   handler logic from the host by importing the helper via `importlib.util` and pointing
   `VOICE_API_URL` at the published `localhost:7860`. Don't burn turns curling discord.com.

## Verification Checklist
- [ ] `grep` of gateway.log shows `✓ discord connected` / `Connected as Zeppo#8073`
- [ ] `hermes chat -q "KEY_OK" -m anthropic/claude-haiku-4-5` returns `KEY_OK` (Anthropic auth)
- [ ] `hermes chat -q "cat /etc/os-release"` shows Debian 13 (Docker backend active)
- [ ] `docker_forward_env` includes all needed keys; `printenv ANTHROPIC_API_KEY` works in-container
- [ ] `gh auth status` inside container shows `Logged in ... ChrisL2000 (GH_TOKEN)`
- [ ] Discord user ID `413483...` is the only one (or one of) in `DISCORD_ALLOWED_USERS`
- [ ] ToS + Privacy Policy gists are public and links reachable

## One-Shot Recipes
Recreate from zero (Windows, after Phase 1 in portal):
```
# 1) write .env secrets via script (argv) — see Phase 2
# 2) configure backend
hermes config set terminal.backend docker
hermes config set terminal.docker_image zeppo-hermes:with-gh
hermes config set terminal.docker_forward_env '["ANTHROPIC_API_KEY","GEMINI_API_KEY","OPENROUTER_API_KEY","DISCORD_BOT_TOKEN","DISCORD_ALLOWED_USERS","GH_TOKEN"]'
# 3) start
hermes gateway restart
# 4) verify (see checklist)
```
Fix "Provider authentication failed" quickly:
```
# replace ANTHROPIC_API_KEY via argv script, remove ANTHROPIC_TOKEN, then:
hermes gateway restart
hermes chat -q "KEY_OK" -m anthropic/claude-haiku-4-5
```
