---
name: hermes-network-discord
description: "Use when configuring Discord bot access control and voice."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [discord, bot, access-control, voice, configuration, multi-user, gateway]
    related_skills: [zeppo-discord-bot, hermes-agent, hermes-messaging-setup]
---

# Hermes Discord Bot Control & Cloning

## Overview

This skill covers configuring **who can talk to a Hermes Discord bot** (access control patterns), **voice capabilities** (transcription + TTS in channels and messages), and **cloning/migrating bot configurations** across instances. It consolidates patterns discovered during setup of Zeppo and applies to any Hermes Discord bot.

## Access Control Patterns

Hermes (0.18+) fails closed by default — without an explicit access policy, the bot denies all users. This is a security measure because authorized users have full tool access, memory, and system capabilities.

### Required: Pick One Access Pattern

You MUST configure at least one:

#### Pattern 1: Allow Everyone (Open Bot)

```bash
# ~/.hermes/.env
DISCORD_ALLOW_ALL_USERS=true
```

**Use when:** bot is in private/trusted servers only.
**Risk:** anyone in the server has full agent access.
**Restart:** `hermes gateway restart`

#### Pattern 2: Allowlist by User ID (Explicit Users)

```bash
# ~/.hermes/.env
DISCORD_ALLOWED_USERS=413483668657405962
DISCORD_ALLOWED_USERS=413483668657405962,284102345871466496,198765432109876543  # comma-separated
```

**Use when:** access is stable (same people every time).
**Pro:** fine-grained control, no role churn.
**Con:** must edit `.env` to add/remove users.
**Finding user IDs:**
- Enable Developer Mode: **Discord Settings → Advanced → Developer Mode ON**
- Right-click a user → **Copy User ID**

#### Pattern 3: Allowlist by Role (Recommended for Teams)

```bash
# ~/.hermes/.env
DISCORD_ALLOWED_ROLES=987654321098765432
DISCORD_ALLOWED_ROLES=987654321098765432,876543210987654321  # multiple roles (OR semantics)
```

**Use when:** access follows team structure (mods, admins, support, etc.).
**Pro:** new members get access automatically on role grant, no config push needed.
**Con:** requires Server Members Intent (auto-enabled when `DISCORD_ALLOWED_ROLES` is set).
**Finding role IDs:**
- Enable Developer Mode (see above)
- Right-click a role in server settings → **Copy Role ID**

#### Pattern 4: Channel-Scoped Access

```bash
# ~/.hermes/.env
DISCORD_ALLOWED_CHANNELS=1234567890,9876543210
```

**Use when:** bot should only operate in specific channels (e.g., #bot, #support).
**Semantics:** bot responds ONLY in these channels, regardless of user.
**Finding channel IDs:**
- Enable Developer Mode
- Right-click a channel → **Copy Channel ID**

### Combining Access Patterns

- **Users OR Roles:** a user is authorized if in `DISCORD_ALLOWED_USERS` **or** has a role in `DISCORD_ALLOWED_ROLES`
- **Channels AND users:** if `DISCORD_ALLOWED_CHANNELS` is set, bot only responds in those channels (further restricts user-level access)
- **Channel + user + role:** most restrictive — bot responds only to allowed users/roles in allowed channels

### Per-Message Mention Rules

Separate from user authorization. Controls whether the bot responds to messages that mention OTHER users:

```bash
# ~/.hermes/.env — default: true (prevents bot from jumping into conversations directed at others)
DISCORD_IGNORE_NO_MENTION=true   # bot stays silent if message @mentions someone other than the bot
DISCORD_IGNORE_NO_MENTION=false  # bot responds to all authorized-user messages regardless of mentions
```

## Voice Support in Discord

Hermes supports voice messages and voice channel participation, but NOT continuous voice calls.

### Incoming Voice Messages (STT — Speech to Text)

Users can send voice messages in DMs or channels. Hermes auto-transcribes them:

```bash
# ~/.hermes/.env or config.yaml
# Provider priority (auto-detected):
# 1. Local faster-whisper (free, no key)
# 2. Groq Whisper (free tier: GROQ_API_KEY)
# 3. OpenAI Whisper (paid: VOICE_TOOLS_OPENAI_KEY)
# 4. Mistral Voxtral (paid: MISTRAL_API_KEY)
```

Enable STT:

```bash
hermes config set stt.enabled true
hermes config set stt.provider local  # or groq, openai, mistral
```

For Groq (free tier):

```bash
# ~/.hermes/.env
GROQ_API_KEY=gsk_...
```

### Outgoing Text-to-Speech (TTS — Text to Audio)

Bot sends spoken audio responses alongside text:

```bash
hermes config set tts.provider elevenlabs  # or openai, edge, minimax, mistral, etc.
```

Users enable voice mode per-session with:

```
/voice tts        # this session gets audio responses
/voice on         # bidirectional voice (in voice channels)
/voice off        # text-only
```

Available TTS providers:

| Provider | Env Var | Free? | Notes |
|----------|---------|-------|-------|
| Edge TTS | None | Yes | Default, no setup needed |
| ElevenLabs | `ELEVENLABS_API_KEY` | Free tier | Quality voices |
| OpenAI | `VOICE_TOOLS_OPENAI_KEY` | Paid | High quality |
| MiniMax | `MINIMAX_API_KEY` | Paid | Multilingual |
| Mistral Voxtral | `MISTRAL_API_KEY` | Paid | Fast |
| NeuTTS | None (local) | Free | Requires `espeak-ng` + `pip install neutts[all]` |

### Voice Channels (Bot Joins & Speaks)

Hermes can join Discord voice channels, listen to speech, and respond:

```yaml
# config.yaml
discord:
  voice_channel_inactivity_timeout_seconds: 300  # auto-leave after 5m silence (0 = stay until /voice leave)
  voice_playback_timeout_seconds: 120            # min playback time (longer clips get duration+30s)
```

Users invoke with:

```
/voice join      # bot joins your voice channel
/voice leave     # bot leaves
```

### Voice Channel Audio Effects (Optional)

Add conversational feel to voice channels (requires Hermes 0.19+):

```yaml
# config.yaml
discord:
  voice_fx:
    enabled: true                              # master switch
    ambient_enabled: true                      # idle "thinking" bed while tools run
    ambient_path: ""                          # custom loop file or "" for built-in pad
    ambient_gain: 0.18                         # idle bed loudness (0.0–1.0)
    duck_gain: 0.06                           # ambient loudness while bot speaks
    speech_gain: 1.0                          # TTS / ack loudness
    ack_enabled: true                         # speak phrase before first tool call
    ack_phrases:
      - "Let me look into that."
      - "One moment."
      - "Checking on that now."
```

**How it works:**
- Acknowledges before processing tools ("Let me look into that")
- Plays subtle ambient pad underneath while tools run
- Speech ducks the ambient down while bot speaks, swells back after
- Similar feel to Grok voice mode

## Multi-User Configuration

### Scenario: Public Server with Multiple Users

**Goal:** allow anyone in a specific role or channel to use the bot.

**Solution:**

```bash
# ~/.hermes/.env
# Allow all members of "Bot Users" role
DISCORD_ALLOWED_ROLES=1234567890  # role ID of "Bot Users"

# OR: restrict to one channel
DISCORD_ALLOWED_CHANNELS=9876543210  # only #bot channel

# AND: prevent bot from joining other people's conversations
DISCORD_IGNORE_NO_MENTION=true     # (default)
```

Then restart:

```bash
hermes gateway restart
```

### Scenario: Open Development Server

**Goal:** anyone can use the bot (trusted environment only).

```bash
# ~/.hermes/.env
DISCORD_ALLOW_ALL_USERS=true
```

### Scenario: Private Support Bot

**Goal:** only support staff (specific role) can use it, and only in #support channel.

```bash
# ~/.hermes/.env
DISCORD_ALLOWED_ROLES=1234567890        # "Support Staff" role
DISCORD_ALLOWED_CHANNELS=9876543210     # #support channel
```

## Cloning / Migrating Bot Configurations

### What to Copy

When migrating a bot (e.g., Zeppo) to a new machine or Docker daemon:

1. **`.env` secrets** (API keys, bot token, allowed users/roles):
   ```bash
   cp ~/.hermes/.env /new/location/.env
   ```
   ⚠️ Write-protected on Windows — use terminal script, not write_file/patch.

2. **`config.yaml`** (model, terminal backend, Discord config, TTS/STT settings):
   ```bash
   cp ~/.hermes/config.yaml /new/location/config.yaml
   ```

3. **Custom Docker image** (if using `zeppo-hermes:with-gh` or similar):
   ```bash
   # Option A: push to registry
   docker tag zeppo-hermes:with-gh <registry>/zeppo-hermes:with-gh
   docker push <registry>/zeppo-hermes:with-gh
   # On new machine:
   docker pull <registry>/zeppo-hermes:with-gh
   
   # Option B: rebuild from Dockerfile (kept in repo or backup)
   docker build -f Dockerfile.zeppo -t zeppo-hermes:with-gh .
   ```

4. **Slash commands** (custom gateway modifications):
   - Re-apply core edits to `gateway/run.py`, `gateway/slash_commands.py`, `hermes_cli/commands.py`
   - Keep standalone helpers (`gateway/zeppo_voice_command.py`, etc.) in version control
   - See zeppo-discord-bot skill Phase 11 for the pattern

### Minimal Cloning Checklist

```bash
# 1. Install Hermes + Docker on new machine
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
docker --version  # verify daemon is available

# 2. Copy secrets and config
cp ~/.hermes/.env /new/home/.hermes/.env
cp ~/.hermes/config.yaml /new/home/.hermes/config.yaml

# 3. Verify keys are correct length (secrets don't truncate)
cat ~/.hermes/.env | grep ANTHROPIC_API_KEY | wc -c  # should be ~115 chars

# 4. If using custom image: push/pull or rebuild
docker tag zeppo-hermes:with-gh myregistry/zeppo-hermes:with-gh && docker push ...
# OR
docker build -f Dockerfile.zeppo -t zeppo-hermes:with-gh .

# 5. Start gateway and verify
hermes gateway restart
sleep 5
grep -i "discord connected" ~/.hermes/logs/gateway.log | tail -1
# Expected: "✓ discord connected" or "Connected as Zeppo#8073"

# 6. Verify Docker backend (if in use)
hermes chat -q "cat /etc/os-release | head -1; hostname"
# Expected: Debian 13 + container hostname
```

### Host-Specific Re-Configuration

When cloning across hosts, re-check these:

- **Docker volumes** (mounts for `.ssh`, RAG data, etc.) — paths may differ
- **API keys/tokens** — re-issue for hygiene (old keys can be revoked)
- **Custom Dockerfile paths** — update if backed up elsewhere
- **Terminal backend** — `terminal.backend: docker` assumes Docker is reachable; verify with `docker info`

## Common Pitfalls

1. **Bot online but silent** → Message Content Intent not enabled in Developer Portal. Fix: Portal → Bot → Privileged Gateway Intents → Message Content Intent ON → Save.

2. **"User not allowed" error** → User ID not in `DISCORD_ALLOWED_USERS` or `DISCORD_ALLOWED_ROLES`. Add the ID to `.env` and `hermes gateway restart`.

3. **Truncated secrets in `.env`** → Writing via shell/heredoc loses trailing chars. Use argv Python script, verify written length.

4. **Voice not working** → Check `stt.enabled: true` and `tts.provider` set in config. STT provider (Groq, OpenAI) needs API key in `.env`. Restart: `hermes gateway restart`.

5. **Bot joins voice channel but doesn't play audio** → TTS provider not configured or key invalid. Verify: `hermes chat -q "hello" --provider <your_tts_provider>` returns audio.

6. **Role-based access not working** → Server Members Intent must be enabled in Developer Portal (auto-enabled by Hermes when `DISCORD_ALLOWED_ROLES` is set, but Portal may still require manual toggle). Verify: Portal → Bot → Privileged Gateway Intents → Server Members Intent ON.

## Quick Reference

| Use Case | Config |
|----------|--------|
| Everyone in server (trusted only) | `DISCORD_ALLOW_ALL_USERS=true` |
| Specific users | `DISCORD_ALLOWED_USERS=id1,id2,id3` |
| By team role | `DISCORD_ALLOWED_ROLES=role_id` |
| Only in #bot channel | `DISCORD_ALLOWED_CHANNELS=channel_id` |
| With voice transcription | `stt.enabled: true` + `GROQ_API_KEY` |
| With voice responses | `tts.provider: elevenlabs` + key |
| With voice channel effects | `discord.voice_fx.enabled: true` (config.yaml) |

## References

- Hermes Discord setup: https://hermes-agent.nousresearch.com/docs/user-guide/messaging/discord
- Voice mode: https://hermes-agent.nousresearch.com/docs/user-guide/features/voice-mode
- Zeppo bot skill: see zeppo-discord-bot
- Role-based access control: https://hermes-agent.nousresearch.com/docs/user-guide/messaging/discord#role-based-access-control
