#!/usr/bin/env python3
"""Audition TTS voices through a live room bot, then set the chosen default.

Copy next to the bot repo (or point BOT_REPO at it) and run with the brain venv, because it imports
the bot's own ``synth`` so every engine resolves exactly as the persona will use it.

    BOT_REPO=~/src/jitsi-hermes-bot BOT_WORKDIR=/tmp/jitsi_bot_work \\
        brain/venv/bin/python voice-picker.py --list
    ... --play [--only 1,3,5]
    ... --set am_onyx

Playback rides the bot's own mouth: each sample is written into the workdir as
``seg_9NNN.reply.wav``, which is the exact path the SIP bot speaks from. One at a time — the mouth
only plays the newest pending reply — and the queue is cleaned on SIGTERM/SIGINT so a killed picker
cannot keep the room talking.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time

REPO = pathlib.Path(os.environ.get("BOT_REPO") or pathlib.Path(__file__).resolve().parent.parent).expanduser()
WORKDIR = pathlib.Path(os.environ.get("BOT_WORKDIR") or "/tmp/jitsi_bot_work")
PERSONA = os.environ.get("BOT_PERSONA") or "avert"
PB_ROOT = pathlib.Path(os.environ.get("PB_ROOT") or pathlib.Path.home() / "personality-builder")
RESTART_HINT = os.environ.get("BOT_RESTART_HINT") or "restart the bot to load the new voice"

sys.path.insert(0, str(REPO / "brain"))
import brain  # noqa: E402

SAMPLE = os.environ.get("VOICE_SAMPLE") or (
    "pretty sure the fog was thick that night, you could barely see the beam from the cove")

# Enumerate rather than guess: piper files, kokoro prefixes, xtts profiles. Edit to taste.
VOICES = [
    ("am_michael", "Kokoro", "american male, neutral"),
    ("am_adam", "Kokoro", "american male, fuller"),
    ("am_onyx", "Kokoro", "american male, low and gravelly"),
    ("am_puck", "Kokoro", "american male, brighter"),
    ("bm_george", "Kokoro", "british male, dry"),
    ("bm_lewis", "Kokoro", "british male, heavier"),
    ("en_US-ryan-high", "Piper", "local neural, plain"),
    ("en_US-lessac-high", "Piper", "local neural, light"),
]


def wav_seconds(path: pathlib.Path) -> float:
    import wave
    with wave.open(str(path)) as w:
        return w.getnframes() / float(w.getframerate())


def _cleanup_slots() -> None:
    for f in WORKDIR.glob("seg_9*.reply.wav"):
        try:
            f.unlink()
        except OSError:
            pass


def banner() -> None:
    print(f"{'#':>2}  {'voice':26s} {'engine':7s} note")
    for i, (v, eng, note) in enumerate(VOICES, 1):
        print(f"{i:2d}  {v:26s} {eng:7s} {note}")


def play(indices: list[int]) -> None:
    WORKDIR.mkdir(parents=True, exist_ok=True)
    tmp = pathlib.Path("/tmp/voicepick")
    tmp.mkdir(exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *a: (_cleanup_slots(), sys.exit(0)))
    signal.signal(signal.SIGINT, lambda *a: (_cleanup_slots(), sys.exit(0)))
    for idx in indices:
        voice, _eng, note = VOICES[idx - 1]
        spoken_label = voice.replace("xtts:", "").replace("_", " ").replace("-", " ")
        out = tmp / f"{idx:02d}-{voice.replace(':', '_')}.wav"
        try:
            brain.synth(f"{spoken_label}. {SAMPLE}", str(out), voice=voice, speaker=None)
        except Exception as e:
            print(f"[{idx}] {voice}: synth failed: {str(e)[:100]}")
            continue
        dur = wav_seconds(out)
        slot = WORKDIR / f"seg_9{idx:03d}.reply.wav"
        shutil.copyfile(out, slot)
        print(f"[{idx}] {voice:26s} queued {dur:.1f}s — {note}")
        try:
            time.sleep(dur + 1.6)
        finally:
            try:
                slot.unlink()
            except OSError:
                pass
    print("\npick with --set <voice>")


def set_default(voice: str) -> None:
    os.environ.setdefault("PB_ROOT", str(PB_ROOT))
    import personality_tree as pt

    p = pt.find(PERSONA)
    if not p:
        sys.exit(f"no '{PERSONA}' personality in {PB_ROOT}")
    pj = p / "persona.json"
    d = json.loads(pj.read_text())
    d["voice"] = voice                      # 1. the source of truth
    pj.write_text(json.dumps(d, indent=2) + "\n")
    info = pt.publish(p, REPO / "personas" / p.name, WORKDIR,   # 2. the published bundle
                      test_seconds=86400, swap=False)
    subprocess.run(["hermes", "config", "set", f"jitsi.bots.{p.name}.voice", voice, "--force"],
                   capture_output=True)                          # 3. runtime config
    print(f"default voice for {p.name} = {voice} (published, {info['sections']} sections)")
    print(RESTART_HINT)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--play", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--set", default="")
    a = ap.parse_args()
    if a.list or not (a.play or a.set):
        banner()
    if a.play:
        idxs = [int(x) for x in a.only.split(",") if x.strip()] or list(range(1, len(VOICES) + 1))
        play(idxs)
    if a.set:
        set_default(a.set)
