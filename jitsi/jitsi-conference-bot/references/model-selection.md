# Choosing the model behind a conversational bot

A voice bot's model is felt as latency and personality, not as benchmark scores. Pick it by measuring
the real prompt, and check for the reasoning-token trap before blaming the model.

## The trap: thinking models return an empty line

A reasoning model that spends its token budget thinking returns `message.content = None` with
`finish_reason = "length"`. On a voice loop that arrives as silence, not as an error, so the bot looks
broken while the endpoint is healthy.

Always inspect `finish_reason` and `content` together when testing a model, and disable thinking
explicitly where the API supports it:

    body["chat_template_kwargs"] = {"enable_thinking": False}

Same prompt, three free models: one answered in 26 tokens, one returned `content: null` because its
reasoning ate the 60-token cap, one hit `finish_reason: length` with only reasoning text. Only the
first was usable.

## Benchmark with the real prompt

A persona prompt is large — 50k chars of corpus and voice rules is normal. Testing with a two-line
system prompt measures the wrong thing: latency is dominated by prompt processing, and prompt
caching behaves differently at size.

    sysmsg = persona["system_prompt"] + "\n\n" + corpus      # the bundle's real text
    # same body the brain sends; run twice, the second call shows the cached cost

Numbers from a 54k-char persona on a free portal model: 2.6-3.2 s for a 20-30 token reply. A local
27B on the same box measured ~2-3.5 s — close enough that the switch is not a latency win by itself,
so decide on answer style and GPU contention, not on speed alone.

## Finding free models on a portal

List the catalogue and filter on zero pricing rather than guessing from names:

    /v1/models -> [{id, context_length, pricing:{prompt, completion, ...}}]
    free = prompt == "0" and completion == "0"

Treat `:free` suffixes as a hint, not the rule; check the pricing block. Also skip `:batch` variants,
embedding models, and anything whose id starts with `~` (alias/experimental).

## Wiring a model into a persona

Add to the persona JSON and republish; the brain reads these per bundle:

    "model":            "<provider/model>"
    "llm_url":          "<openai-compatible endpoint>"
    "llm_key_file":     "~/.hermes/auth.json"
    "llm_key_provider": "nous"

The key file only works if the brain reads it from the persona — an env-only `LLM_KEY_FILE` path means
the bundle silently keeps using the old endpoint. Verify with the startup line and a `/turn` call, and
inspect the *running process's* environment, not the file you just edited.

## Pointing a bot at Ollama on another host

Ollama serves both its native API (`/api/chat`, `/api/tags`) and an OpenAI-compatible one
(`/v1/chat/completions`, `/v1/models`). The brain speaks OpenAI, so configure the `/v1` path — the
native endpoint takes the same JSON going in and answers a different shape (`{"message":{"content"}}`)
coming out, so pointing a bot at `/api/chat` yields empty replies with a 200 status.

- **The model id is the Ollama tag** (`mistral-7b-instruct:q8`), not a provider/model pair. Read it
  from `/v1/models` rather than guessing.
- **Prove it with the brain's own call**, not curl and not `--version`:
  `PYTHONPATH=brain python -c "brain.LLM_URL='http://host:11434/v1/chat/completions'; …; print(brain.llm_reply('say hi in three words', max_tokens=40))"`.
  That exercises the auth headers, the body shape and the persona prompt in one call.
- **First request after idle is slow** (a 7B q8 model takes seconds to load) and the connection may
  even be refused once. Retry twice with a long timeout before declaring the endpoint down; a
  single failed curl is not evidence.
- **Reachability is the usual culprit, not the config.** Ollama in WSL2 or Docker listens inside
  its VM/container; a Windows or host-side port proxy must forward to that VM address. A proxy
  pointing at `127.0.0.1` connects and then resets (`Connection reset by peer`), which looks like
  Ollama crashing. Check with a raw TCP probe plus one successful `/v1/models`, and remember the VM
  address changes when the VM restarts.
- **A model that needs its own host must stay up.** An attached start (`docker start -a`) ties the
  container's life to the terminal and the VM's idle shutdown takes it down again; start detached and
  hold the VM with a long-running process.

## What to keep on the local model

Keep the local server as the fallback for the voice loop: portal calls add network variance the
hold-off and cooldown are not tuned for, and a busy GPU is preferable to a dead bot when the network
blips. Set the free portal model per persona, leave the room default local.
