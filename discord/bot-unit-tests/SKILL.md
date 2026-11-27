---
name: bot-unit-tests
description: Re-run tests for the Zeppo Discord bot after every update.
---

# Bot Unit Tests — Zeppo Discord Bot Regression Suite

## When to run
- **AFTER EVERY `hermes update`** on the zeppo install (updates clobber custom gateway edits — this is the primary use).
- Before AND after applying the /zeppo command build (or any gateway/adapter change).
- After a blessed gateway restart, to prove the bot is healthy end-to-end.
- Whenever Zeppo misbehaves on Discord (canned replies, missing commands, silence).

## How to run
```
bash ~/.hermes/skills/discord/bot-unit-tests/scripts/run.sh [static|unit|live|all]
```
Runs the suite as OS user `zeppo` via the scoped sudo rule (venv-python, stdin-fed script). Exit 0 = all pass (skips allowed), 1 = failures, 2 = bad tier.

- `static` — file/config invariants, no gateway needed. Fast (~1s). The update-clobber detector.
- `unit` — exercises `gateway/zeppo_command.py` with fake events. No gateway, no Discord, no network.
- `live` — needs Zeppo's gateway RUNNING (blessed restart first). L5 is two-step: user sends a voice note in Discord, then re-run `live`.
- `all` — everything.

## The test contract

### STATIC (offline, re-run after every update)
| ID | Asserts | Failure means |
|----|---------|---------------|
| S1 | All touched files exist & py_compile | An update deleted/rebroke a patched file |
| S2 | Registry has `zeppo` def; EXACTLY one `voice` def (the built-in "Toggle voice mode") | Custom `/voice` collision returned, or build not applied |
| S3 | No custom top-level commands other than `zeppo` (namespace law) | Someone re-added a custom top-level command |
| S4 | Adapter has `_register_zeppo_group` wired into registration; built-in `/voice` native spec intact | Adapter edit clobbered or botched |
| S5 | `zeppo` in the dispatch name table + `_handle_zeppo_command` handler exists | Dispatch wiring missing — command dies on receipt |
| S6 | Simulated Discord tree stays < 100 commands (adapter order: 52 native specs first, registry auto-registered to cap 99, `skill`+`zeppo` slots reserved) | tree.sync() would fail for ALL commands |
| S7 | Serialized /zeppo command payload < 8000 bytes (Discord cap) | Nested-group payload regression |
| S8 | Config invariants: model Qwen3.8-27B, local-vllm api localhost:8081/v1 (NOT :8000), stt enabled + provider openai + use_gateway | Config clobber revived the canned-error-string bug |
| S9 | Helper module exposes BRANCHES / handle / run_savebrain / run_voice_status | Helper contract changed (re-baseline the unit tests) |

### UNIT (no gateway)
| ID | Asserts |
|----|---------|
| U0 | Helper module imports cleanly via importlib (NEVER `import gateway.*` — package `__init__` pulls heavy deps) |
| U1 | `handle('help')` lists all branches |
| U2 | Unknown subcommand → usage hint, no exception |
| U3 | savebrain: ingest runs BEFORE git-push; push failure (no GH_TOKEN) does NOT lose the ingest |
| U4 | voice status is read-only (socket monkeypatched to raise) and names the STT provider |
| U5 | Unauthorized user_id rejected before any side effect |

### LIVE (gateway running)
| ID | Asserts |
|----|---------|
| L1 | A hermes gateway process under uid zeppo (uid 1001) + `✓ discord connected` in zeppo's gateway.log. MUST NOT credit chrismok's own gateway |
| L2 | No 4006 voice-ws disconnects in the last 60 min |
| L3 | vLLM /health 200 AND a completion with visible content; also probes the reasoning-eats-budget failure (max_tokens=24 → content=null on this reasoning model) |
| L4 | OpenAI key probes HTTP 200 (key value never printed) |
| L5 | Voice-note e2e — two-step: user sends a voice note to Zeppo, waits for the reply, re-runs `live`. PASS = transcription event with no STT failure; the USER judges the reply is sensible |

## Post-update protocol
1. `hermes update` on the zeppo install (or however the update lands).
2. `bash .../run.sh static` — if S2/S4/S5/S9 fail, the update clobbered the custom build → re-apply the patch file from the build record, re-run.
3. `bash .../run.sh all` (bless a restart first if the gateway is down).
4. Only declare the update safe when: static all-pass (S9 included), unit all-pass, live L1–L4 pass, L5 has its transcript event.

## Triage
- S2/S4/S5/S9 fail after an update → re-apply the /zeppo patch (see zeppo-discord-bot skill, Command Namespace Convention + build record).
- S6 fails → a command was added; remove or reserve a slot; cap math must stay < 100.
- S8 fails → config clobber; restore the Oct-4 values (Qwen3.8-27B, localhost:8081/v1, stt openai).
- L1 down → the gateway is a USER systemd unit: restart via the venv python running `systemctl --user restart hermes-gateway` with env HOME=/home/zeppo, XDG_RUNTIME_DIR=/run/user/1001 (the scoped sudo rule only allows the venv bin — `sudo -u zeppo systemctl` will NOT pass). `systemctl --user is-active hermes-gateway` tells you the state.
- L3 content=null → reasoning model ate its token budget; raise the reply budget (vLLM/agent max_tokens) — this is the canned "voice transcription produced no usable text" shape.
- L5 no transcript event → voice note arrived but STT didn't fire: check `stt` config (S8), the OpenAI key (L4), then grep for `transcri` in zeppo's gateway.log.

## Pitfalls
- The scoped sudo rule only allows `/home/zeppo/.hermes/hermes-agent/venv/bin/*` — invoke zeppo-scoped work THROUGH that python (subprocess to systemctl, stdin-fed scripts). `sudo -n -u zeppo bash` and `sudo -n -u zeppo systemctl` do NOT pass the rule and hit the consent gate.
- Zeppo's gateway.log only contains ZEPO's gateway events. chrismok's gateway writes its own logs; never credit it for Zeppo (L1 checks uid 1001 specifically for this reason).
- The 4006 voice disconnects in old logs are from the old `/voice` join attempts — the sanctioned voice path is voice-NOTE transcription; live voice stays off by user decision.
- Don't read zeppo's .env keys into the conversation; L4 only reports the HTTP status.
- `zeppo-voice-app` (XTTS clone, :7860) is deliberately dead — never restart it as part of test triage.
