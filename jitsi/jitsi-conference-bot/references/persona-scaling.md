# Scaling persona fidelity across models and windows

A persona is not one prompt. It is layered, compiled per target, scored, and only then published.
Full tooling lives in `~/src/jitsi-hermes-bot/scripts/`:
`persona-compile.py`, `persona-fidelity.py`, `persona-score.py`, `publish-gated.py`.

## Layers and budget

| layer | contents | dropped last? |
|---|---|---|
| spine | identity, wake rules, hard limits | never |
| voice | lexicon, register, examples | after index |
| index | what it knows + when to retrieve | before voice |
| corpus | the facts | first to go (retrieval covers them) |

Budget = ctx − (tools + history + max_tokens + safety). Compile per target:

    persona-compile.py --persona <dir> --out ~/persona-builds
    #   tiny 2k / small 6k / large 12k token budgets, emits persona.json + corpus + PROMPT.txt
    #   --corpus-dir <derived image> to build from a reduced corpus

## Fidelity ladder

`persona-fidelity.py` derives smaller images from the single full corpus, each stamped with the source
hash (`SOURCE.json`) so staleness is detectable:

    full 1.00 · condensed ~0.63 · digest ~0.17 · essence ~0.14
    default structural (drop detail, keep shape); --llm <url> for abstractive summary
    --propagate on   rebuild derived images when the full corpus changes
    --propagate off  freeze them; generate only from the full corpus
    --rebuild        ignore cache

## Scorecard gate

`persona-score.py` runs a per-persona probe set (`probes.json`: facts, voice, limits, no-meta,
repetition) against a real endpoint and exits non-zero below the floor. `publish-gated.py` chains
compile → score → publish, writes `SCORECARD.json` into the bundle, and refuses to publish on FAIL.

## Measured results (Turkey, 10 probes, floor 0.6)

| model | build | prompt | score |
|---|---|---|---|
| dolphin-ashhlimarp:q4-32k | full, tiny pack (4 sections) | 1.7k | **0.8** |
| dolphin-ashhlimarp:q4-32k | full, all 14 sections | 7.6k | 0.5 |
| dolphin-ashhlimarp:q4-32k | condensed, all sections | 4.9k | 0.5 |
| dolphin-ashhlimarp:q4-32k | digest, all sections | 1.6k | 0.6 |
| Qwen3.8-27B | full, all 14 sections | 7.6k | **0.8** |

Lessons that generalise:

- A 7B does better with **few sections at full detail** than all sections flattened. Coverage costs it
  recall; dropping sections costs less.
- A 27B carries the full corpus and still scores highest — spend the window, not the compression.
- Score variance on a 7B at temperature 0.7 is real (0.5 and 0.2 on the same build minutes apart).
  Either score at low temperature or run N repetitions before gating.
- Model self-reference in the corpus leaks into speech ("I run on an uncensored model"). Keep behaviour
  rules in the prompt and model facts in config.
