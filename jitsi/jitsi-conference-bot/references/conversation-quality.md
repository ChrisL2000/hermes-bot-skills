# Conversation quality: repeats, fixation, and the guards that stop them

A voice bot fails in four specific ways long before it fails at knowledge. Each has a signature in
the brain log and a guard that costs nothing.

## 1. Verbatim repetition

Symptom:

    seg_0133: 'can you tell me a story of your exploits?'
    reply: 'well i once tried to catch a halibut in tomales bay on a minus tide...'
    seg_0134: 'yes, can you tell me a story of your exploits?'
    reply: 'well i once tried to catch a halibut in tomales bay on a minus tide...'

Cause: a repeat guard existed but fell back to the original line when regeneration produced
something similar. A guard that degrades to the offending text is not a guard.

Fix, in order: compare against the recent-reply list with a similarity ratio (0.72 catches
paraphrase); regenerate with the offending lines named in the prompt; if it still repeats, **remove the
duplicate assistant turn from HISTORY** (that is what kept pulling it back) and regenerate with
`history=None`; if it still repeats, refuse in different words rather than echoing. Record
text-path replies in the same recent-reply list, or chat and voice keep separate repeat histories and
neither guard sees the other.

Two failure modes inside the guard itself:

* **Substring containment needs a size ratio.** The obvious check — `if short in long: repeat` — makes
  `"yeah, here"` identical to `"yeah, i'm here, the fog is just clearing in over the bay"`, so every
  short acknowledgement is blocked and the bot refuses normal turns. Require the shorter string to be
  at least ~60% of the longer one before containment counts; a genuine repeat still matches on ratio.
* **The refusal line is itself a line that can repeat.** Falling back to one fixed string twice in a
  row reproduces exactly the bug it was added to prevent. Keep two or three phrasings and pick the
  first not already in the recent list.

## 1b. When to speak at all: hotword, or a warm conversation

"Answer everything" and "answer only when named" are both wrong for a room with people in it. The
policy that reads as a participant:

* speak when the name appears in the first few words;
* speak when the bot itself spoke within the last ~45 s and the turn is a substantive utterance —
  that is what "still talking to it" looks like, and demanding the name every turn is not a
  conversation;
* stay silent otherwise, with the random-interjection probability at 0 unless asked for.

Pitfall that makes this inert: **`wake_mode: always` makes every turn count as addressed**, so the
conversation window and the cooldown never get consulted. The mode must be `loose`/`any` for
name-gating to exist at all, and it has to be `loose` in *both* places that can set it — the persona
bundle and `jitsi.bots.<key>.wake_mode`, which `sip_bot` exports into the brain's environment.
Confirm from the running process (`tr '\0' '\n' < /proc/<brain-pid>/environ | grep BRAIN_WAKE_MODE`),
not from the file you just edited.

Mid-conversation the unprompted cooldown (~12 s) kills the exchange — the log shows
`would speak (continuing conversation (16s)) but within cooldown`. Give continuation turns a ~3 s
floor, enough to stop the same sentence being answered twice.

If the user wants a dial rather than a policy, `interject_prob` (chance of speaking up on turns it
would otherwise ignore) is the knob, applied to the same three "would ignore" exits, measured by
rolling it 2,000 times rather than trusting the intent.

**Decide which event opens the window, and take the request literally.** "Only when addressed, and
for 90 seconds after it speaks" and "a name-call opens three minutes" are different machines: the
first opens the window on the bot's own turn, the second on the name hit. Opening it on the name hit
when the owner asked for the first leaves it answering unprompted turns for minutes in a room where
nobody addressed it, which reads exactly like the bug they were trying to fix. Set one
`ACTIVE_UNTIL` timestamp, refresh it in the reply path, and say in the log line which rule opened it
(`conversation window: 90s after its own turn`).

Verify participation without talking into the room: import the brain and call the decision function
with the timestamp forced both ways. Four assertions cover the whole policy:

    brain.EXCLUSIVE_ROOM=False; brain.WAKE_MODE='loose'; brain.INTERJECT_PROB=0
    brain.CONVERSATION_WINDOW=90; brain.ACTIVE_UNTIL=0
    _should_participate('so anyway the traffic was bad', 'Chip')  -> (False, 'not addressed')
    _should_participate('hey chip whats up', 'Chip')             -> (True,  'addressed by name')
    brain.ACTIVE_UNTIL=time.time()+90
    _should_participate('the 880 was a mess', 'Chip')            -> (True,  'continuing conversation (89s left)')
    brain.ACTIVE_UNTIL=time.time()-1
    _should_participate('the 880 was a mess', 'Chip')            -> (False, 'not addressed')

## 1c. Memory that survives a restart, and the guards that must too

"It has no memory turn to turn, it asks the same things, it never learns" is three separate stores,
and a bot can have one of them and still feel amnesiac.

| store | lives in | what it buys |
|---|---|---|
| turn history | `state_dir/transcript.jsonl`, loaded at start, appended per answered turn | short-term continuity, pronoun and subject carry-over |
| durable facts | `state_dir/memory.md`, appended when the room states something | "learning": a name, a preference, a decision, kept across restarts |
| repeat guard | `state_dir/recent_replies.json` | the anti-repeat check still knows the last lines after a supervisor restart |

Rules that make them real:

- **An unwritten transcript is invisible until you delete it.** `_transcript_load` happily returns
  `[]` for a missing file, so "it resumed N prior turns" in the startup log is the only proof the
  writer is wired. Check that line, and that the file's mtime moves, before blaming the model.
- **Persist the recent-reply list, not just history.** The supervisor recycles the brain; an
  in-memory `RECENT_REPLIES` starts empty on every restart, which reproduces the same opening line
  and the same question each session while the guard looks implemented. Dump it to the state dir on
  every append and load it before the first turn.
- **Durable facts need an explicit trigger and an always-on injection.** Write on
  `remember / save that / note that / keep in mind / don't forget / my name is / call me / I live in`,
  append one dated line (dedupe case-insensitively), and prepend the last ~15 lines to the retrieved
  knowledge as *fact, not something to announce*. Dropping them into RAG alone is not enough: the
  phrasing that recalls a remembered name often fails the relevance gate.
- **Verify by restarting, then asking.** "remember my name is X" → restart the service → "what name
did I tell you" must answer X. Anything less is a hope, because the in-process path works even when
  nothing is on disk.
- **Question fatigue: a bot that ends every turn with a question interviews the room.** A local model
  will ask the same one indefinitely and it reads as not listening. When any of the last three replies
  ended in `?`, strip the trailing interrogative sentence from this one; if nothing survives,
  regenerate with an explicit "do not ask a question this time", and only then fall back to replacing
  the mark. Cheap, deterministic, and it runs before the theme guard so the two cannot fight.

Insert helper functions ABOVE `def listen(`, never at the end of the file — a module-level helper
appended after `if __name__ == "__main__"` is not defined yet when `listen()` runs, and the turn API
returns `{"error": "name '_question_fatigue' is not defined"}` while the process looks healthy.
Helpers that need per-call state (`RECENT_REPLIES`) take it as an argument; module scope cannot see
the loop's locals.

## 2. Topic fixation

A persona with coastal geography in its corpus returns to fog, bridges, lighthouses and one fishing
story, and invents a *new* version of the same story rather than repeating a line. Banning used words
only stops the verbatim case.

* **Corpus weight.** A persona given 6,000 chars about one coast will talk about that coast. Add a
  shelf of other interests (screens, music, food, work, books, radio gear, family, cars, tech) so
  there is somewhere else to go.
* **Theme bans, not word bans.** Maintain a keyword map from theme -> words (`coast`, `transit`,
  `radio`, `music`, `food`, `work`, `internet`, `collecting`, ...). Once a reply hits a theme, that
  theme is spent and every word in its list is banned in the prompt. Expand the lists with brands,
  model numbers and synonyms, or the model routes around them (a Cobra 148 GTL is still a radio
  story).
* **Check after generation, not only in the prompt.** The prompt ban is advisory. Classify the reply,
  and if it lands on a spent theme, regenerate with an unused theme named; retry once more with
  `history=None`; then **concede** and speak the best available line rather than a refusal.
* **Persist the spent set to disk** with an expiry window (hours, not minutes). Every code change
  re-dials the bot, and an in-memory ban list means the first line after each restart is the
  fixation again.
* **Never let the fallback become the fixation.** A guard that answers "i have told you all the good
  ones" on every ask has replaced one loop with another; a story from a spent theme is better than a
  refusal.

## 3. Starvation by timing

Hold-off and cooldown exist so the bot does not answer its own echo, but the hold-off clock is an
*estimate* of speech length and runs long (observed -8.5 s: the clock was still 8.5 s in the future).
Result: "can you hear me?" asked twice into silence.

Rules that survived testing: cap the estimate (`min(duration, 6 s)`); suppress a turn only if it
echoes our own last line or arrives while audio is really playing (<1 s); let a direct question
(hear me / you there / hello / addressed by name) bypass both. In architect mode the character's own
name counts as addressing the bot.

## 4. Deafness that looks like silence

The media path can die while SIP stays `state=5 (CONFIRMED)` and the conference still lists one
leg: every recorded segment is digital zero and the bot simply never answers. A quiet room and a
dead inbound path are indistinguishable from the log alone.

Watchdog that works without false positives: measure the segment's peak, count consecutive segments
below 0.002 (real rooms always carry a noise floor), log a warning around 20, and act at about 40
(~2 minutes at 3.5 s segments). Reset the counter on any transcribed text.

Escalation matters more than the threshold: the brain is **not** the supervisor's child, `sip_bot`
is. Exiting from the brain alone leaves a mute participant holding a CONFIRMED call and nothing
re-dials it — that happened live. The watchdog must `os.kill(os.getppid(), SIGTERM)` first, then
exit, so the supervisor sees the call end and dials a fresh leg.

## 5. Toggle commands (the profanity-switch pattern)

A persona-level switch ("blue light on/off") works only if it is intercepted **before** the model:
matched in both voice and chat, state written to `~/logs/bot/.swear_<persona>.json` so it survives
restarts, confirmation spoken from code, and the constraint appended to the prompt on every
generation. Off is enforced on output too — regenerate once, then censor — because a clean mouth is
a promise, not a request.

Pitfall: never quote the confirmation line in the persona corpus. The model parrots the quoted
string back as an answer to unrelated questions; describe the behaviour, not the wording.

## 6. Half-written segments, and why they look like empty turns

The recorder publishes its `.done` marker before the wav header is flushed, so the brain opens a file
mid-write and `transcribe` raises `not a WAVE file`. Treating that as an empty turn is wrong twice
over: the segment is re-read on the next pass anyway, and the empty path hands the same broken file
to the audio tagger, which logs a failure that has nothing to do with audio content.

Rule: on `not a WAVE`/`EOF`, remove the file from the processed set, sleep briefly, retry — and cap
it at three attempts per segment name before dropping it with a log line, or a genuinely corrupt file
spins forever. Suppress the same condition in any secondary classifier so one bad file produces one
message, not two.

## 7. Persona-frame hygiene

The design-mode name capture ("call him X") is a loaded gun once a bot spends hours in a room.
Two ways it misfires, both seen live:

* **It captures discourse markers as names.** "so, ..." became character `So`, and the frame line
  then told the bot it was mid-design on a character called So, with a bogus library entry to match.
  Require a candidate of at least three characters, reject a stoplist of markers (so, ok, well, yeah,
  right, anyway, dude, ...), and never accept the persona's own name — "hey chip, ..." is someone
  addressing the bot, not naming a new character.
* **A history reset is cosmetic unless the rebuild respects it.** Clearing `transcript.jsonl` looks
  like a clean slate, but the brain rebuilds history from the event log on restart and re-imports the
  very turns that were being purged. Write a per-persona boundary (`~/.logs/bot/.history_since_<name>.json`
  with an epoch) and have the rebuild take `max(frame.started_at, boundary)`.

Related ordering bug worth knowing: appending the frame line to `system_prompt` before the persona
block rebuilds it silently discards the line. Append after every assignment, and confirm with a
`/turn` health field that reports whether the frame is present in the live prompt rather than trusting
the edit.

## 8. Babbling: incoherent replies are almost always an INPUT fault

"The bot is babbling and not making any sense" looks like a model or prompt problem and is usually
two input faults. Both are visible in the log before you touch the persona.

**Invented transcripts.** At short segment lengths the recogniser hallucinates fluent stock phrases
and the bot answers them in character:

    seg_0022: 'Okay, seconds. Very good.'      -> reply: "yeah, gadget. that's you."
    seg_0025: 'In all the day it cares up to a percentage of the message.'  -> "yeah, pretty sure it's like half or so."

Fix at three levels, cheapest first: segments back to ~3.5 s (shorter chunks cut sentences in half and
the model fills the gap); drop segments on the model's own confidence (`no_speech_prob > 0.6`,
`avg_logprob < -1.0`); then reject exact stock phrases and transcripts of ≤2 filler words
(yeah/yep/ok/oh/um/right/sure). Keep the filter narrow — a length or phrase rule that also eats real
short turns makes the bot deaf in a different way.

**Injected junk counted as fact.** A casual "what are you up to tonight" matched a question-word
regex, ran a web search, and pasted the result into the prompt verbatim:

    FACTS FROM THE WEB: YouTube: Enjoy the videos and music you love... You.com | Search and
    inference for AI: The reliability and latency improvements when using You.com were decisive...

The bot then talked about that. Gate the RETURNED text, not just the decision to search: after
cleaning, require the same content-term overlap used for local notes, and require two real content
words before searching. A query-word match alone is not an information request.

Diagnostic that separates all of this from a bad persona: call the knowledge builder directly
(`brain.knowledge_block('<the actual utterance>')`) and the decision function with forced state. If
casual turns inject 0 chars and a factual turn injects the right note, the prompt is fine and the
fault is upstream in STT or the segmenter.

## Verification

Three identical asks must produce three different lines. Then six, and the six should land on six
different shelves — repetition is the visible failure, thematic sameness is the one that reads as a
bot with nothing to say. The log shows `repeat detected` / `spent theme reused` when a guard fires;
silence from those lines plus varied output is the good case.
