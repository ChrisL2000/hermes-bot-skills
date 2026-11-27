# Model-specific tuning knobs

Every knob below was measured on this hardware. Change one at a time and re-run the scorecard —
the 7B is noisy enough that a single bad sample looks like a regression.

## dolphin-ashhlimarp:q4-32k (Ollama, aireenpc)

Set via Modelfile `PARAMETER` or per-request `"options": {…}` on `/api/chat`. The OpenAI-compatible
`/v1/chat/completions` endpoint ignores `options` — use the native endpoint when tuning.

| knob | tested value | effect |
|---|---|---|
| `num_ctx` | 32768 (max) vs 8192 | 8192 forces a full 13 GB reload (~7 s); steady state is ~54 tok/s either way. Keep 32768. |
| `temperature` | 0.7 | >0.8 the persona starts inventing facts; <0.5 it repeats stock lines |
| `repeat_penalty` | 1.05 | higher makes it terse to the point of fragments |
| `top_k` / `top_p` | 40 / 0.9 | model default; leave alone |
| `num_predict` | reply budget | cap at ~110 for voice turns, 140 max |
| `keep_alive` | -1 (container env `OLLAMA_KEEP_ALIVE=-1`) | prevents idle unload; does **not** stop a client asking for another model — that needs the allowlist proxy |
| `OLLAMA_MAX_LOADED_MODELS` | 1 | one model in VRAM; a different model request evicts dolphin in ~12 s |
| `OLLAMA_NUM_PARALLEL` | 2 | two concurrent turns; above that VRAM contention |

Context ceiling: the model is trained to 32768 — a Modelfile asking for 65536 loads as 32768. 64k would
need ~20 GB of KV cache on a 16 GB card.

## Qwen3.8-27B (vLLM, zeppo:8081)

OpenAI-compatible body; extras go in `chat_template_kwargs`.

| knob | tested value | effect |
|---|---|---|
| `chat_template_kwargs.enable_thinking` | **false** | hybrid reasoning otherwise returns empty content and looks like a dead endpoint. Retry once with it off if `content` is empty. |
| `chat_template_kwargs.reasoning_effort` | low / medium / xhigh | only meaningful with thinking on; voice turns want it off entirely |
| `temperature` | 0.6–0.8 | 0.6 for factual turns, 0.8 for voice |
| `frequency_penalty` / `presence_penalty` | 0.4 / 0.3 | breaks stock openers across greetings |
| `max_tokens` | 110–140 | longer replies get cut mid-sentence by TTS |
| `tools` | not supported by this build | accepts the array, returns empty; use deterministic dispatch |

## Behaviour knobs that live in the persona (not the model)

| key | where | notes |
|---|---|---|
| `no_repeat_ngram` | config | hard floor against loops |
| `frequency_penalty` | the request body | 0.4 sweet spot measured |
| `max_tokens` | persona | voice 110, text 140 |
| `uncensored` + `voice_freedom` | persona.json | behaviour rules only — never mention the model in the prompt, it gets parroted |
| `knowledge_url` / `knowledge_model` | persona.json | route factual turns to the 27B; unset to use one model for everything |

## What to measure after any change

    python3 scripts/persona-score.py --build ~/persona-builds/<p>/<target> \
        --probes ~/personality-builder/<p>/probes.json \
        --url <endpoint> --model <model>

Watch score, p50 latency and the repetition flag. A change that raises the score but doubles latency
is a bad trade for a live voice bot.
