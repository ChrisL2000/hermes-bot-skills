# Giving a voice bot tools: web access, local scripts and knowledge retrieval

A spoken bot whose only knowledge is its model weights will answer "I can't search the internet" —
correctly, because a tool capability that is not switched on, or never actually invoked, does not
exist. This is the wiring and the failure modes.

## 1. Tools are ON unless the persona opts out

`brain.py` gates them on a persona field:

```python
USE_TOOLS = room_tools is not None and persona.get("tools", True) is not False
```

Default-on, opt-out. The earlier `bool(persona.get("tools"))` form meant a bundle that simply lacked
the key silently disabled search for that character — and the publisher must `setdefault("tools", True)`
so the key is always written. Verify from the generated `persona.json` in the workdir, not the bundle,
because the bundle is copied in and merged with bot config.

## 2. Native function calling, not a text protocol

The first implementation asked the model to answer with exactly one line, `TOOL: name(arg)`. Checking
the whole listener log found **zero** invocations — small/fast models do not reliably emit a
home-grown protocol, so the tool layer was decorative while looking wired. Send real tool schemas and
execute what the model actually calls:

```python
body = {"model": ..., "messages": msgs, "max_tokens": ..., "tools": room_tools.SCHEMAS}
# loop: msg = choices[0].message
#   if msg["tool_calls"]: append assistant msg, run each call, append {"role":"tool",
#       "tool_call_id": id, "name": name, "content": result[:2000]}, repeat
#   else: return msg["content"]
```

Rules that made it work:

- **One schema list shared with the dispatcher.** `SCHEMAS` (function specs) and `TOOLS` (name →
  callable) must be generated from the same source of truth, or the model calls a name the dispatcher
  has never heard of and the answer becomes "that tool isn't available in this session".
- **Tell it it has tools, and that it must not narrate.** With only schemas supplied, the model
  replied "let me check that for you… calling the weather tool" instead of calling it. The directive
  must be explicit: call the tool, never tell the user to run a command themselves, never claim you
  cannot access the machine, do not announce the call, answer afterwards in one or two spoken
  sentences.
- **Fall back rather than fail.** If the endpoint rejects `tools` (or the request errors), fall back
  to the previous text-protocol path so an unsupported backend degrades instead of going silent.
- **Prove it with a real invocation** — ask for something unanswerable from weights or only knowable
  from the machine, and read `[brain.live] tool call: run_script('disk')` plus the result. Then ask a
  plain question and confirm it answers *without* a tool.

## 3. The failure that looks like "the bot has no tools"

A dict built at module import that references a function defined further down raises `NameError` at
import time. When the caller wraps the import in `try/except` ("tools are optional"), the whole module
becomes `None`, `USE_TOOLS` goes false, and every turn falls back to the plain reply path — with no
error in any log and a model that truthfully says it cannot read files. Symptom set: replies refuse
tools, `grep -c "tool call:"` over the listener log is 0, and no exception appears anywhere.

- Register late-defined callables after their definition (`TOOLS["run_script"] = run_script` at the
  bottom of the module), never inside the literal `TOOLS = {...}` above them.
- Assert the capability at startup and in tests: `brain.room_tools is not None` and
  `len(room_tools.SCHEMAS) == len(room_tools.TOOLS)`.
- A silent `except ImportError: room_tools = None` is a capability switch disguised as safety — at
  minimum print one line when it fires.

## 4. Local scripts: an allowlist, never a shell

"Let the bot run local scripts" does not mean `subprocess(shell=True)`. Give it a fixed manifest and
nothing else:

```python
SCRIPTS = {"disk": {"cmd": ["df", "-h"]}, "uptime": {"cmd": ["uptime"]}, ...}

def run_script(name, arg=""):
    if name not in SCRIPTS: return "no such script; allowed: " + ", ".join(sorted(SCRIPTS))
    if arg.strip(): return f"{name} takes no arguments"
    r = subprocess.run(SCRIPTS[name]["cmd"], capture_output=True, text=True,
                       timeout=20, shell=False)
    return (r.stdout or r.stderr).strip()[:2000]
```

No shell, no room-supplied arguments, no path from the transcript, exit code ignored in favour of
combined output, hard timeout. Useful set for a LAN operator bot: `disk`, `uptime`, `whoami`,
`bot_status` (pgrep the listener), `docker_ps`, `top_cpu`. File reads stay behind the root allowlist
(`FILE_ROOTS`, absolute path required, suffix allowlist, `.env`/`.ssh`/`.gnupg` denied) — widen roots
deliberately (add the bot repo and `~/logs`) rather than accepting `/home/*`.

## 5. The tool surface (keyless, urllib only)

| tool | purpose | note |
|---|---|---|
| `search(query)` | web search | include the result URL so the model can follow up |
| `read_url(url)` | fetch one page, strip markup, ~1500 chars | needs the SSRF guard below |
| `rag(query)` | search this host's own notes/specs | local FTS5, see §7 |
| `rag_reindex()` | rebuild the local index | cheap enough for the bot to call itself |
| `wiki(topic)` | one-paragraph summary | Wikipedia REST summary + opensearch fallback |
| `news(topic)` | recent headlines | — |
| `weather(place)` | current conditions | geocode explicitly, see §6 |
| `read_file(path)` / `list_dir(path)` | local files inside the roots | — |
| `run_script(name)` | fixed local scripts | §4 |
| `time()` | local date/time | — |

## 6. Weather answers for the wrong city unless you geocode

`wttr.in/<place>?format=j1` resolves a name server-side and, when it cannot, quietly answers for the
**caller's IP location** — a bot asked about Fort Bragg, California reported moderate rain in
Casablanca, in a confident sentence. Resolve explicitly instead:

1. `https://geocoding-api.open-meteo.com/v1/search?name=<place>&count=5` → lat/lon + admin1/country;
2. `https://api.open-meteo.com/v1/forecast?latitude=..&longitude=..&current=temperature_2m,`
   `relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m&temperature_unit=fahrenheit`;
3. return the resolved label in the answer and `unknown: no place called X` when geocoding is empty —
   never a silently different city.

Ambiguous names need a bias: `count=5`, keep exact name matches, and prefer the character's own state
before falling back to the first hit (otherwise "Fort Bragg" resolves to the army base in North
Carolina, population notwithstanding). Verify with one known-local name and one nonsense name.

## 7. Local RAG over the operator's own knowledge

SQLite FTS5 (BM25) first, no embedding model: it hits exact identifiers (`jigasi`, `step-ca`, room
names) better than a small embedding model, needs no download, and rebuilds in seconds.

- DB `~/.local/share/jitsi-rag/index.db`, `docs(path, mtime, size)` + `chunks` as
  `fts5(path UNINDEXED, body, tokenize='porter unicode61')`;
- chunk ~1200 chars with ~200 overlap; **put the decisive facts in the first paragraph of any note**
  — a table that sits mid-file never lands in a snippet for the query that needs it;
- incremental on `(mtime, size)`, delete rows for vanished files;
- `snippet(chunks, 1, '', '', ' … ', N)`: N=18 yields fragments, 40 still misses tables, **120 is the
  working window**;
- sanitise the query before `MATCH` (split, quote each term, OR-join, cap) — raw sentences raise
  `OperationalError`.

Scales worth quoting: ~1000 files / ~5800 chunks / ~10 MB, ~2 s full rebuild, ~0 s when unchanged.

## 8. Facts that must never be wrong go in the prompt too

Retrieval is a second chance, not the only one. Keep the always-on corpus small (~19k chars instead of
54k) by moving deep notes to `personas/_knowledge/<persona>/*.md` (indexed by RAG, not concatenated
into the prompt), but duplicate the handful of decisive facts — channel numbers, legal power limits,
signatures — into an index section. Split such notes per jurisdiction: one file contrasting two
countries chunks so the second country's table never ranks.

## 9. Every reply path needs the tools wired

A persona editor / builder mode has its own branch that answers instructions with a canned
acknowledgement ("written down") and never touches the LLM. In that room the bot will deny being able
to read files or run scripts no matter how well the tool layer works, because a different code path is
answering. When adding a capability, grep for *every* place a reply is generated (`llm_reply`,
`llm_reply_tools`, `_builder_reply`, HTTP `/turn`, chat bridge) and route the capability through a
shared helper rather than the one path you happened to be testing.

## 10. Known limits to state up front

- BM25 is exact-term strong and semantically weak: "how do I dial SIP" finds jigasi, "how do I make a
  phone call work" may not. Embeddings are the phase-2 upgrade behind the same `rag()` tool.
- Search result quality is the provider's, not yours; check one real query before promising research.
- An index is a snapshot: anything written after the last reindex is invisible until `rag_reindex()`.
- `read_url` still cannot see the operator's own services — that refusal is the security property, not
  a bug to work around.
