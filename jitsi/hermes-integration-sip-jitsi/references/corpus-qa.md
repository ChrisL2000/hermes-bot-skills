# Corpus QA before a VITS fine-tune

A voice corpus fails quietly. The takes exist, the loop reports success, and the
training run still produces a model that sounds like someone else. Run
`scripts/tools/corpus_qa.py` (add `--dedupe` when the row count exceeds the wav
count) and read the four numbers it prints before starting a trainer.

## What each check catches

| check | failing value | what it means |
|---|---|---|
| metadata rows vs wav files | rows > files | a corpus loop ran twice and re-appended takes; same file, same text, harmless to dedupe |
| conflicting transcripts | > 0 | a file is labelled two different ways — NEVER train on this, the acoustic model learns both |
| formats (sr, ch, sampwidth) | more than one entry | a take was written by a different path (resampled player, stereo bridge); the trainer window lengths assume one rate |
| duration range | any take under 0.8 s or over 8 s | under = trim ate the speech; over = a pause or a second speaker leaked into the window |
| rms spread | p5/p95 more than ~4x apart | inconsistent distance/mic gain; tolerable, but prefer re-recording quiet takes over normalising |
| clipping | any take at 1.0 | plosive/sibilant overload, re-record that line |
| speech-frame fraction | < 35% | mostly silence around a short line; trains duration priors wrong |

Healthy values measured on a live room-corpus session: 22050 Hz mono 16-bit on
every take, mean 2.5-2.7 s, rms mean 0.057 with p5 0.039 / p95 0.078, ~66% of
frames above the energy gate, DC offset under 0.003.

## Audio-source limits to state up front

The recording is the conference MIX at opus ~30 kbps, not a clean mic. That is
fine for a fine-tune and NOT fine as a reference sample — say which one the user
is getting before promising fidelity.

## How much speech

- < 10 min: the model learns "a voice", not yours; sounds phasey or metallic no
  matter the epoch count. More epochs do not fix this.
- 20-30 min: the timbre starts holding and prosody stops drifting.
- A take is ~2.6 s, so 25 min is roughly 575 takes / 745-prompt list.

Cheap corrections before a re-record pass: drop takes whose speech-frame fraction
is under 35%, re-record the clipped ones, and dedupe `metadata.csv` so the row
count equals the file count. Do not "clean" by normalising every take — the piper
dataset prep already handles level, and per-take normalisation flattens the pause
structure the model is learning.
