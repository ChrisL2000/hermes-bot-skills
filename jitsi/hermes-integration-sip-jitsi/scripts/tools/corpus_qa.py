#!/usr/bin/env python3
"""Audit a Jitsi voice corpus before spending hours of CPU on a VITS fine-tune.

    corpus_qa.py [--root ~/jitsi-corpus] [--dedupe]

Reports the things that quietly ruin a training set: metadata rows that point at
the same file, format drift between takes, silent or empty takes, clipping, and
how much usable speech actually exists versus how much the trainer needs.

--dedupe rewrites metadata.csv to one row per file (backup written first); use it
when the row count exceeds the wav count, which happens when a corpus loop ran
twice and appended the same take again.

Runs with any python3 that has numpy (the bot venv already does).
"""
import argparse
import collections
import pathlib
import shutil
import statistics
import time
import wave

import numpy as np


def load_audio(path):
    with wave.open(str(path)) as f:
        sr, ch, sw, n = f.getframerate(), f.getnchannels(), f.getsampwidth(), f.getnframes()
        raw = f.readframes(n)
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr, ch, sw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(pathlib.Path.home() / "jitsi-corpus"))
    ap.add_argument("--dedupe", action="store_true")
    args = ap.parse_args()

    root = pathlib.Path(args.root)
    wavs, meta = root / "wavs", root / "metadata.csv"
    rows = [l.split("|", 1) for l in meta.read_text().splitlines() if "|" in l]
    have = {p.name for p in wavs.glob("*.wav")}

    print(f"root            {root}")
    print(f"metadata rows   {len(rows)}")
    print(f"wav files       {len(have)}")

    by_file = collections.defaultdict(list)
    for name, text in rows:
        by_file[name].append(text.strip())
    dup = {k: v for k, v in by_file.items() if len(v) > 1}
    conflict = {k: v for k, v in dup.items() if len(set(v)) > 1}
    if dup:
        print(f"duplicate rows  {len(dup)} files listed more than once")
        print(f"conflicting     {len(conflict)} files carry different transcripts")
    if args.dedupe and dup:
        bak = root / f"metadata.csv.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(meta, bak)
        with open(meta, "w") as fh:
            for name, text in sorted((k, v[0]) for k, v in by_file.items()):
                fh.write(f"{name}|{text}\n")
        print(f"deduped         -> {len(by_file)} rows (backup {bak.name})")

    missing = [n for n in by_file if n not in have]
    if missing:
        print(f"MISSING WAVS    {len(missing)} metadata rows have no file")

    durs, rmss, clips, low_speech = [], [], [], []
    formats = collections.Counter()
    for name, texts in sorted(by_file.items()):
        p = wavs / name
        if not p.exists():
            continue
        a, sr, ch, sw = load_audio(p)
        formats[(sr, ch, sw)] += 1
        d = len(a) / sr
        rms = float(np.sqrt((a ** 2).mean()))
        durs.append(d)
        rmss.append(rms)
        if float(np.abs(a).max()) >= 0.999:
            clips.append(name)
        fl = max(1, int(0.02 * sr))
        frames = a[: len(a) // fl * fl].reshape(-1, fl)
        speech = float((np.sqrt((frames ** 2).mean(axis=1)) > 0.01).mean())
        if speech < 0.35:
            low_speech.append((name, round(speech, 2)))

    total = sum(durs) / 60 if durs else 0.0
    print(f"formats         {dict(formats)}")
    if durs:
        print(f"duration        mean {statistics.mean(durs):.2f}s  median {statistics.median(durs):.2f}s"
              f"  range {min(durs):.2f}-{max(durs):.2f}s  total {total:.2f} min")
        print(f"level           rms mean {statistics.mean(rmss):.4f}"
              f"  p5 {np.percentile(rmss, 5):.4f}  p95 {np.percentile(rmss, 95):.4f}")
        print(f"clipping        {len(clips)} takes at full scale {clips[:5]}")
        print(f"low speech      {len(low_speech)} takes under 35% speech frames {low_speech[:5]}")
        need = max(0.0, 25 - total)
        print(f"to 25 min       {need:.1f} min more (~{int(need * 60 / max(statistics.mean(durs), 0.1))} takes)")

    print("verdict         " + ("usable" if total >= 20 and not conflict else
                               "usable but thin — keep recording" if not conflict else
                               "FIX TRANSCRIPT CONFLICTS before training"))


if __name__ == "__main__":
    main()
