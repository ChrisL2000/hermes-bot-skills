# Capturing bot audio for review and fine-tuning

Goal: keep a corpus of what the bot heard and said, aligned to its own turns, without touching the
live bot. The right source is the bot's own artifacts, not a second participant: a second jigasi leg
adds a mixer, a clock and a failure mode, and still has to be aligned afterwards.

## What the bot already writes

    <workdir>/seg_NNNN.wav            what the room said, ~2.5–3.5 s tiles
    <workdir>/seg_NNNN.wav.done       completion marker (a tile without it is still being written)
    <workdir>/seg_NNNN.reply.wav      the bot's own TTS output for that turn
    <brain log>                       "seg_NNNN.wav: 'text' (stt=Nms)", "reply: 'text' (llm=Nms)",
                                      "[timing] seg=… wall=HH:MM:SS stt/llm/tts/total"

Copying those out gives synchronization for free: segment id, wall clock and transcript all come
from the same process that produced the audio, so there is no second clock to drift against.

## Connector shape

One small script, `--workdir`, `--log`, `--out`, `--label`, `--follow`, `--backfill`. Per artifact it
writes an `index.jsonl` row (`t` from the tile mtime, `seq`, `kind`, `file`, `duration_s`, `sha256`,
`bytes`, `transcript`, `stt_ms`, `timings`) and a `turns.jsonl` (user text + audio + timings) that is
the fine-tuning view. Manifest carries connector version, label and counters.

Working implementation, tests and a systemd template: `ChrisL2000/hermes-jitsi-ops-audio`
(`connector/hermes_audio_connector.py`, branch `feat/readonly-audio-connector`).

## Rules that make it safe

- **Read-only means it cannot perturb the stream.** Use `shutil.copyfile` (opens for read), never
  move/rename/truncate, and refuse an `--out` that is inside the bot workdir — otherwise the tile
  watcher picks the copies up as fresh audio and the bot transcribes itself.
- **Copy a tile only when `<tile>.done` exists.** Earlier copies are truncated WAVs and Whisper turns
  them into hallucinated sentences. Count them in `skipped`, do not error.
- **One workdir per bot.** Two bots sharing `~/.jitsi_bot_work` cannot be separated after the fact;
  set `BOT_WORKDIR` per bot in its launcher (`~/.jitsi_work_<bot>`) before recording anything.
- **Reply audio is TTS, not human speech.** Fine for voice-cloning and "what did it actually say"
  review; never mix it into an ASR dataset unlabelled.
- **Transcripts come from the log, so pin the format.** A log-format change silently empties every
  `transcript` field. Two regexes are enough, but watch the backreference: `seg_(\d+)\.wav: (['"])
text\1` matches group 1 (the digits), not the quote — use `(?P=q)` on a named quote group, or every
transcript comes out empty while everything else looks right.

## Verification

    jq -s 'length' <out>/index.jsonl                    # artifacts captured
    jq -r '.user' <out>/turns.jsonl | head              # transcripts landed
    sha256sum <out>/audio/seg_0001.wav                  # equals the index sha256

Unit-test the two invariants that matter: source mtimes and hashes are byte-identical after a run,
and a second poll never re-copies. Both fail loudly if the "read-only" promise regresses.

## Fine-tuning handoff

Filter `turns.jsonl` on non-empty `user` and on the audio existing — silence tiles then fall out
naturally. Keep the bot's `stt/llm/tts/total` numbers beside each row: they identify turns recorded
while the machine was overloaded, which is exactly the audio you do not want in a training set.
