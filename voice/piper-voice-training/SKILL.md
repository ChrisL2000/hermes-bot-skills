---
name: piper-voice-training
description: "Fine-tune a custom piper/VITS TTS voice from user audio."
version: 1.0.0
author: chrismok, Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [piper, tts, vits, fine-tune, voice, onnx]
---

# Train a custom Piper/VITS TTS voice

## When to use

Use when the user wants their OWN voice (or any custom speaker) as a local TTS
model, trained from audio files they already have — NOT a zero-shot clone from a
few seconds of reference (that is XTTS, the separate `voice-cloning` skill).

VITS fine-tune trains a real `.onnx` model on 30-60min of clean single-speaker
audio, which then drops into any piper runtime (this repo's bot `brain/voices/`,
Home Assistant, etc.) and works with `synth()` unchanged. It is a different
technique and result than a clone: train = reusable model from many minutes;
clone = instant speaker embedding from ~6s. Confirm which the user means before
starting — the two words are not interchangeable.

## Stack choice — the fork that actually runs

The upstream `rhasspy/piper` training path is DEAD on modern Python: its
`src/python/requirements.txt` pins `torch>=1.11,<2` and
`pytorch-lightning~=1.7`, and torch<2 ships no wheels for Python 3.13+. The
maintained fork is `piper1-gpl` (OHF-Voice/piper1-gpl): its `setup.py` `[train]`
extra pins `torch>=2,<3` + `lightning>=2,<3`, which builds on 3.13. It emits the
SAME `.onnx` + `.onnx.json` format and fine-tunes from the SAME
`rhasspy/piper-checkpoints` base voices, so the result is drop-in compatible.

Origin: `git clone https://github.com/OHF-Voice/piper1-gpl.git`. The wrapping
repo `LewisSmallwood/piper-tts-training` documents the gotchas, but its
`setup.sh` is CUDA-only and carries a `--no-deps` bug (below) — adapt, do not
run it blind on a CPU host.

## Host reality (zeppo)

No NVIDIA GPU; Intel Arc holds the vLLM brain (~28GB of ~31GB VRAM) so it is not
a practical training accelerator. Train on CPU: 12 cores, 62GB RAM, 1.3TB free
is workable for a small single-speaker fine-tune, just slow (hours, not
minutes). Fine-tune from a base checkpoint — training VITS from scratch is not
tractable on CPU.

## Build order (CPU)

Prereqs (apt): `libespeak-ng-dev` is the non-obvious one. The espeakbridge C
extension needs the DEV HEADERS (`/usr/include/espeak-ng/speak_lib.h`); the
`espeak-ng` runtime package alone does not provide them. Also need `cmake`,
`build-essential`, `espeak-ng`, `ffmpeg`, `python3-venv`, `python3-dev`.

In a fresh venv, in order:

    pip install 'torch==2.5.1' --index-url https://download.pytorch.org/whl/cpu
    # in piper1-gpl/: build a WHEEL once so espeakbridge.so compiles
    pip install '.[train]' --no-deps --force-reinstall
    SO=$(find "$venv" -name 'espeakbridge*.so' | head -1); cp "$SO" /tmp/espeakbridge.so
    # editable install WITH deps (see trap below), then restore the compiled .so
    pip install -e '.[train]'
    cp /tmp/espeakbridge.so src/piper/espeakbridge.so
    # monotonic_align needs cython explicitly
    pip install 'cython>=3,<4' ninja
    bash build_monotonic_align.sh
    pip install 'datasets<4.0' librosa soundfile tqdm

Verify before touching data:

    python -c "import torch; from piper import espeakbridge; \
      import piper.train.vits.lightning; \
      from piper.train.vits import monotonic_align; \
      print(torch.__version__, torch.cuda.is_available())"

Build traps (each cost real time):
- torch pin 2.5.1, NOT 2.6+: `torch.load` changes `weights_only` default to
  True at 2.6, which breaks resuming Lightning checkpoints. 2.5.1 also has a
  cp313 CPU wheel.
- DO NOT pin `torchaudio`. The `[train]` extra does NOT depend on it, and there
  is no torchaudio 2.5.1 CPU wheel for cp313 (only 2.6.0+). Installing it
  alongside torch 2.5.1 fails resolution for no reason.
- The non-editable wheel install MUST use `--no-deps` (it is only there to
  compile espeakbridge.so — a fast compile pass). But the editable install MUST
  run WITH deps (`pip install -e '.[train]'`, no `--no-deps`, no
  `--force-reinstall`): the upstream recipe leaves `--no-deps` on BOTH, which
  silently skips onnxruntime/lightning/jsonargparse/onnx and every import dies
  later with `ModuleNotFoundError`. The wheel-then-edit dance exists because the
  editable install alone does not compile espeakbridge.so, so stash and re-copy
  the compiled binary into `src/piper/`.
- `build_monotonic_align.sh` invokes `cythonize`, which the `--no-deps` pass
  skipped — install `cython` + `ninja` explicitly before running it.

## Dataset

VITS trains on PAIRED audio+text — the user's raw audio alone is not enough.
piper1-gpl's trainer takes a pipe-delimited CSV (NO header) where the first
column is the audio filename and the second is the text:

    metadata.csv:   utt1.wav|Text for utterance one.

Audio files live in the dir passed as `--data.audio_dir` (any format librosa
reads). Single speaker = 2 columns; multi-speaker prepends a speaker-name column.

### Collecting the corpus from a live Jitsi meeting

When the user has no recordings but does have the Hermes SIP bot on a Jitsi
server, record the corpus IN THE ROOM instead of hunting for files:

    ~/src/jitsi-hermes-bot/bot/venv/bin/python bot/sip_bot.py corpus <room> [count]

It speaks a prompt sentence, waits, records the human repeating it for 5.5 s,
trims silence, downsamples to 22.05 kHz mono, and writes:

The corpus lives in ONE flat, resumable dataset (no per-date dirs):

    ~/jitsi-corpus/wavs/corpus_NNNN.wav
    ~/jitsi-corpus/metadata.csv          # corpus_0001.wav|<prompt text>
    ~/jitsi-corpus/sessions.jsonl        # one start/end line per sitting

Take numbering is monotonic (max existing + 1), so a resumed run never overwrites
audio recorded earlier. `bot/sip_bot.py corpus-status` reports takes, minutes,
prompts done and the next missing lines; `corpus-export <dest>` copies wavs +
metadata + README into a training-ready directory.

That is exactly the pipe-delimited `filename|text` shape the trainer wants (point
`--data.audio_dir` at `wavs/`); no transcription step is needed, because the
prompt IS the transcript.

Rules:
- Resume is by transcript: a re-run skips prompts already in metadata.csv, so the
  user can record 15 minutes at a time. Do not delete metadata.csv between
  sessions.
- Takes below 0.4 s or RMS 0.008 are rejected at capture time — check the count
  afterwards, because a session where the user stopped speaking looks like a
  successful run with only a few wavs.
- The audio is the conference MIX through opus at ~30 kbps, not a clean mic.
  Usable for a fine-tune, not for a reference sample; state that before promising
  fidelity, and prefer a direct microphone path if quality matters.
- The bot venv needs `numpy` for the trim/resample helper
  (`bot/venv/bin/pip install numpy`).

Sizing: 60 prompts x ~11 s each is only ~12 minutes of raw speech, and VITS wants
30-45 minutes — plan three passes over the prompt list (each pass yields new takes
for the same sentences) or a longer `bot/corpus_prompts.txt`, and keep the best
take per sentence rather than every take. With the 745-sentence Harvard list one
full pass is ~2 h of sitting for ~30-40 min of audio, which is the efficient shape:
record long, train once.

PRE-FLIGHT QA before spending hours of CPU: count metadata rows against wav files
(rows > files = the loop appended takes twice; the same file under two DIFFERENT
transcripts is untrainable), confirm every take shares one (sample rate, channels,
sample width), and drop takes that clip or that are mostly silence. The
`hermes-integration-sip-jitsi` skill ships `scripts/tools/corpus_qa.py --dedupe`
(its `references/corpus-qa.md` explains each check) and does all of it in one run.

THE REAL WORK for a continuous single-speaker recording (a rant, a voice memo,
a podcast segment) is SEGMENTATION + TRANSCRIPTION, since VAD alone yields
segments too long to train on. The proven path is FIXED-LENGTH CHUNKS
transcribed one at a time — see `scripts/prep_dataset.py`, which does: split the
recording into ~8 s chunks -> write each as mono 22.05 kHz 16-bit WAV ->
transcribe each chunk with local faster-whisper -> emit `wav/utt_NNNN.wav` +
`metadata.csv` + a `prep_stats.json` summary. Run it under the BOT brain venv
(`src/jitsi-hermes-bot/brain/venv/bin/python`), NOT the piper training venv —
faster-whisper lives in the brain venv.

faster-whisper transcription gotchas (each cost a wasted run):
- faster-whisper ASSUMES 16 kHz and only 16 kHz. If you resample the source to
  22.05 kHz (piper's sample rate) and pass that array to `transcribe()`, the
  timestamps come out skewed by 22050/16000 and segment durations lie. Keep TWO
  arrays — a 22.05 kHz one for writing piper's WAVs and a 16 kHz one (librosa
  `resample`) for STT — and slice both by wall-clock time so text aligns.
- The `WhisperModel.transcribe()` `sampling_rate=` kwarg was REMOVED in
  faster-whisper 1.2.x (TypeError). It was never needed: pass a 16 kHz float32
  numpy array directly, or pass a path and let it decode.
- The PyAV `av.open(..., metadata_errors=)` signature mismatch (basswood v19 fork)
  crashes transcribe() on a file path. Decode the WAV yourself with stdlib
  `wave` into `np.float32`/32768 and pass the array — no `av` in the STT path.

If the user has no transcripts, auto-transcribe (above) and accept slightly
degraded quality; hand-checked text trains a cleaner voice. Audio must be a
single clean speaker, no background music (music poisons the fine-tune —
check for it before committing). Under ~30 min gives a weak voice; 5-10 min is
below the reference point and produces a rough, unstable voice at best.

## Fine-tune + export

piper1-gpl trains with the PyTorch-Lightning CLI `python3 -m piper.train fit`
(NOT the dead upstream `python3 -m piper_train` — that module is from the
rhasspy fork and is not installed here):

    python3 -m piper.train fit \
      --data.voice_name en_US-chris-medium \
      --data.csv_path /path/to/metadata.csv \
      --data.audio_dir /path/to/wav_dir \
      --model.sample_rate 22050 \
      --data.espeak_voice en-us \
      --data.cache_dir /path/to/cache_dir \
      --data.config_path /path/to/voice.onnx.json \
      --data.batch_size 32 \
      --ckpt_path /path/to/lessac-medium-base.ckpt

Two ways to start from a base checkpoint, they are NOT interchangeable:
- `--ckpt_path <base.ckpt>` RESUMES it — keeps its epoch counter, optimizer
  state and model hyperparameters (and its lr_decay), so `--model.*` flags are
  ignored and `--trainer.max_epochs` must exceed the base's epoch (Lessac
  medium is already epoch 2164).
- `--model.warmstart_ckpt <base.ckpt>` copies only the WEIGHTS and starts a fresh
  optimizer + schedule at epoch 0 — usually what you want for a voice fine-tune,
  because your small corpus can then anneal learning rate over a short run.

Size the run before you start: pass `--trainer.max_epochs` explicitly (the LR
anneal is derived from it; an open-ended default decays ~1%/100 epochs and never
settles). Small fine-tunes train 2,000 epochs from 0.9-4 h of audio; a 9-min
source is far below that, so use a short run (a few hundred to ~800 epochs) —
the model overfits a handful of clips past that. Export when done:

    python3 -m piper.train.export_onnx \
      --checkpoint /path/to/last.ckpt \
      --output-file /path/to/en_US-chris-medium.onnx

Training-run pitfalls (each cost a run here):
- `_default_callbacks()` in piper1-gpl adds `ModelCheckpoint(monitor="val_mos")`, and
  its own comment claims a missing metric warns and skips. On Lightning 2.x it RAISES
  `MisconfigurationException` at the end of epoch 1 and aborts the whole run whenever
  the UTMOS predictor returns no scores — which it does on a tiny corpus. Delete that
  callback from `src/piper/train/__main__.py`; the `val_mel` and `last.ckpt` callbacks
  keep working untouched.
- Count epochs from CHECKPOINT FILENAMES, never from tqdm output. Each epoch rewrites
  the progress bar dozens of times, so a grep count of `14/14` inflates without bound
  (it produced "epoch 52/45" and several wrong ETAs mid-run). Use
  `ls checkpoints | grep -oE 'epoch=[0-9]+' | sort -n | tail -1`, and derive per-epoch
  time from checkpoint mtimes: `ls -l --time-style=+%H:%M`.
- Kill the PYTHON process, not the shell wrapper. Stopping `$!` or the wrapper leaves
  orphaned `piper.train fit` children running; three concurrent trainers took load to 18
  on 12 threads, stretched an epoch from 2 min to 6, and made val_mel look plateaued
  when it was only starved. Before diagnosing a plateau:
  `ps -eo pcpu,args --sort=-pcpu | grep '[p]iper.train fit'`.
- Export BOTH the best-val_mel checkpoint and `last.ckpt` (most annealed) and listen to
  both before choosing. They differ audibly, and val_mel is a weak selector late in a
  short run — the best-mel checkpoint often sounds thinner than the final one.
- REPORT PROGRESS ON A FIXED CADENCE during long runs: one line every ~5 minutes in
  the shape `ETA 17:35  epoch 36/45  best_val_mel=0.4762  finish ~17:53`, computed
  from checkpoint mtimes. When the estimate drifts, say so and revise it in the same
  line rather than quietly changing the number — the user plans around that answer.

Rename the `.onnx` as `<lang>-<name>-medium.onnx` and the training-written
`config_path` JSON as the same stem + `.onnx.json`. Drop both into the piper
`voices/` dir (the bot's is `src/jitsi-hermes-bot/brain/voices/`) and select
with its `set-voice` command.

## Status note

The FULL loop is validated end-to-end on this host: `piper.train fit` (45 epochs,
132 takes / 5.9 min of audio, `--model.warmstart_ckpt` from lessac-medium) ->
best val_mel 0.4699 -> `export_onnx` -> 61 MB `.onnx` -> `piper` synthesis at
22050 Hz. Environment: `/home/chrismok/piper-tts-training/` (venv, piper1-gpl
editable install, torch 2.5.1+cpu, cuda False); base checkpoint
`/home/chrismok/src/piper/checkpoints/lessac-medium-base.ckpt`.

Measured throughput (i7-8700K, CPU only, ONE trainer on an idle box): 66 takes =
6 batches = 36 s/epoch; 132 takes = 14 batches = 115 s/epoch. Plan runs from
those numbers, not from a guess.

Quality reality: ~6 minutes of audio saturates val_mel near 0.47 and the export
sounds phasey/metallic at any epoch count; more speech is the lever, not more
epochs. Expect a listenable-but-clearly-synthetic voice until 25-30 min of audio
is in the corpus.