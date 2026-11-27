# Giving the voice bot real tools

## Why the old tool layer never fired

`room_tools` had rag/search/wiki/weather/news/read_url/read_file/list_dir from the start, but tools
were invoked only if the model replied with the literal line `TOOL: name(arg)`. Over a full day of
conversation the log contained **zero** such calls: the small/free models never emit that format, and
the tool branch is skipped anyway whenever `knowledge_block()` injected facts. So "the bot can't look
things up" was really "the tool layer is decorative".

## What replaced it

Native OpenAI-style function calling. `brain.llm_with_tools()` sends `tools=room_tools.SCHEMAS`, reads
`message.tool_calls`, executes each through `room_tools.run(name, arg)`, appends `role:"tool"`
results and loops (3 rounds), falling back to the old text protocol if the endpoint rejects `tools`.
The portal models support this; test with a two-tool body before wiring anything.

Prompt rules that matter, learned the hard way:

- Say plainly that it **can** call tools and must never tell the user to run a command themselves —
  without this the model answers "run `df -h` in your terminal".
- Say it must never **announce** a call ("let me check that for you", "calling the weather tool");
  spoken narration of a tool call is worse than no tool.
- Keep the directive at the end of the single system message. A second system message breaks the
  Qwen template on vLLM (HTTP 400).

## Allowlisted script runner, not a shell

`room_tools.run_script(name)` runs ONE of a fixed dict (disk, uptime, whoami, bot_status, docker_ps,
top_cpu) with `subprocess.run(list, shell=False)`, no arguments from the room, 20 s timeout. This is
the safe shape for "let the bot run local scripts": the capability is a closed set, and the room can
only pick from it.

**Pitfall:** `TOOLS` is a dict literal that references functions, and it is defined *above* `run_script`.
Adding `"run_script": run_script` to that literal raises `NameError` at import. brain imports
room_tools inside a try/except, so the failure is silent — `room_tools` becomes `None`, `USE_TOOLS`
becomes False, and the bot simply refuses to use any tool while looking perfectly healthy. Register
after definition (`TOOLS["run_script"] = run_script` at file end) and always check
`brain.room_tools is not None` after touching that module.

## File access is a root allowlist

`FILE_ROOTS` (default ~/personality-builder, /home/bots/personalities, ~/specs, ~/notes, ~/src,
~/logs) plus `FILE_SUFFIXES` and `FILE_DENY` (.ssh, .gnupg, .env, gh/aws/docker credentials).
`read_url` separately refuses private/loopback/link-local hosts so the bot cannot probe the LAN.
There is no remote filesystem access — only what is mounted locally.

## Weather: never trust a name-based lookup

wttr.in silently falls back to the *caller's* IP when it cannot resolve a place, so `weather("Fort
Bragg")` returned Casablanca — and later, after a switch to Open-Meteo geocoding, Fort Bragg, North
Carolina. Fix: geocode explicitly (`geocoding-api.open-meteo.com`), request `count=5`, prefer an exact
name match in the character's home state, and return "unknown: no place called X" rather than a
confident answer about the wrong city.

## Persona editor mode has its own reply path

`_builder_reply()` returns a canned acknowledgement for trait statements and never called a model, so
the builder persona in the bot-testing room could not use tools at all. It now routes to
`llm_with_tools` when the utterance is tool-ish (`run|check|disk|uptime|status|docker|logs|read|...`)
**and** not character talk (`say|voice|tone|character|personality|...`). Keep those two regexes in
sync when adding capabilities.
