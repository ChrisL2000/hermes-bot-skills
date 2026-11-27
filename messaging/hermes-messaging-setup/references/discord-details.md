# Discord Setup — Reference Detail

## Environment variables (~/.hermes/.env)
| Variable | Default | Description |
|----------|---------|-------------|
| `DISCORD_BOT_TOKEN` | — | **Required.** Bot token from Bot page → Reset Token. |
| `DISCORD_ALLOWED_USERS` | — | Comma-separated user IDs. Without this/roles/channels/allow-all, all denied. |
| `DISCORD_ALLOWED_ROLES` | — | Comma-separated role IDs (OR with users). Auto-enables Server Members Intent. |
| `DISCORD_FREE_RESPONSE_CHANNELS` | — | Comma-separated channel IDs that need no @mention. |
| `DISCORD_REQUIRE_MENTION` | `true` | Set `false` for mention-free everywhere. |
| `DISCORD_IGNORE_NO_MENTION` | `true` | Stay silent in server channels when others are @mentioned but not the bot. |

Env vars take precedence over `config.yaml` keys.

## Manual invite URL
Replace `YOUR_APP_ID` with the Application ID:
```
https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot+applications.commands&permissions=274878286912
```
Required perms: View Channels, Send Messages, Embed Links, Attach Files, Read Message History.
Recommended: Send Messages in Threads, Add Reactions.
Permission integers: Minimal `117760` | Recommended `274878286912`.

## Behavior / session matrix
| Context | Behavior |
|---------|----------|
| DMs | Responds to every message, no @mention. Own session per DM. |
| Server channels | Only when @mentioned by default. |
| Free-response channels | Mention-free via `DISCORD_FREE_RESPONSE_CHANNELS` / `DISCORD_REQUIRE_MENTION=false`. |
| Threads | Replies in same thread; mention rules apply unless free-response. Isolated history. |
| Shared channels | Isolates session per user by default. |

`group_sessions_per_user: true` (default) → Alice & Bob in `#research` get separate sessions.
`group_sessions_per_user: false` → one shared room conversation (shared context growth/cost; interrupts affect all).

## WebSocket health config (config.yaml)
```yaml
discord:
  websocket_liveness_interval_seconds: 15
  websocket_liveness_failure_threshold: 2
  websocket_heartbeat_ack_max_age_seconds: 60
  websocket_max_latency_seconds: 30
```
Old `liveness_interval_seconds` / `liveness_failure_threshold` are compat aliases (no REST probing). After threshold of unhealthy samples the adapter emits one retryable fatal event; the reconnect watcher creates a fresh adapter.

## < 100 vs 100+ servers
Intents can be toggled freely under 100 servers. At 100+ servers, bot verification is required before privileged intents take effect.
