# Running several bots on one host, and making one remember

Learned while building a second, scoped bot user (`chipoo`) alongside the owner's bots.

## One bot per user home, not per machine

These paths were hardcoded and made a second bot impossible — a second instance died on a lock, then
on permissions, then on a port:

| thing | before | after |
|---|---|---|
| process lock | `/tmp/jitsi_sip_bot.lock` | `BOT_LOCK_FILE` or `~/.jitsi_sip_bot.lock` |
| audio scratch | `/tmp/jitsi_bot_work` | `BOT_WORKDIR` or `~/.jitsi_bot_work` |
| brain log | `/tmp/jitsi_brain_listener.log` | `BOT_BRAIN_LOG` or `~/.jitsi_brain_listener.log` |
| HTTP turn port | 8099 hardcoded | `BRAIN_HTTP_PORT` |

Symptom order when they collide: `another bot is already running` → `FileNotFoundError`/`PermissionError`
on workdir cleanup → `Address already in use` on the brain port. All three look unrelated; they are one
mistake repeated.

## A resident bot must not be pruned by the supervisor

`sip-supervisor.sh` stops when the room looks empty. A bot that should already be sitting in the room
when the first human arrives needs `BOT_STAY=1`, otherwise it dials in, sees nobody, leaves, and the
room is silent exactly when someone talks to it. Diagnosis: jigasi logs `member left: <room>@muc`
within ~80 s of each dial-in, and every captured segment is tone/noise (high ZCR, low dominant
frequency) rather than speech.

## Memory that survives a persona swap

A bot with no durable memory repeats the same question forever. Three separate pieces:

1. `transcript.jsonl` per persona state dir — short-term history. Verify the writer is actually called
   (`_transcript_append` existed but had no call site once).
2. `memory.md` — durable facts, appended on "remember …" or "my name is …". **Store it in the bot
   workdir, not the per-persona state dir**: republishing or re-pointing a persona otherwise erases
   everything it learned.
3. `recent_replies.json` — the repeat guard has to survive restarts, or a recycled brain comes back
   with an empty list and says the same thing again.

Guards that fixed the "interview" feel: drop a trailing question when the previous two replies also
ended in one, and persist the last eight replies to compare against.

## Feasibility verdicts worth keeping

- A 32k-context model cannot run the Hermes agent at all (hard 64k floor), but is fine for the voice
  bot, which has no such gate.
- A Q4 7B roleplay-tuned model will ignore facts that are sitting in the prompt. Test the actual
  question, not a greeting: measured wrong on UHF CB channels twice with the answer in context.
- Native tool calling needs a server-side parser. vLLM without `--enable-auto-tool-choice
  --tool-call-parser` returns empty content when handed a `tools` array, silently. Mitigate with a
  deterministic intent dispatch (disk/uptime/containers → fixed script) rather than trusting the model.
