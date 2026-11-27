#!/usr/bin/env python3
"""Prep a long single-speaker audio file into Piper training data.

Splits a continuous recording into fixed short chunks, transcribes each with
faster-whisper (local), and emits Piper's expected dataset layout:
    dataset/wav/<id>.wav      (mono 22050 Hz)
    dataset/metadata.csv      (id|text, pipe-delimited)
"""
import os
import wave
import sys
import json

import numpy as np
from faster_whisper import WhisperModel

SR = 22050
CHUNK_SEC = 8.0
MIN_SEC = 0.6          # drop chunks shorter than this
MIN_CHARS = 2          # drop transcriptions shorter than this

def main(src_wav, out_dir):
    os.makedirs(os.path.join(out_dir, "wav"), exist_ok=True)

    w = wave.open(src_wav, "rb")
    pcm = w.readframes(w.getnframes())
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    sr = w.getframerate()
    w.close()
    if sr != SR:
        raise SystemExit(f"expected {SR} Hz, got {sr}")

    model = WhisperModel("small", device="cpu", compute_type="int8")

    # faster-whisper needs 16 kHz; piper wants 22.05 kHz chunks. Keep both,
    # sliced by wall-clock time so transcriptions line up with the written wav.
    import librosa
    audio16 = librosa.resample(audio, orig_sr=SR, target_sr=16000)
    SR16 = 16000

    chunk_n = int(CHUNK_SEC * SR)        # 22.05k samples per chunk
    chunk16 = int(CHUNK_SEC * SR16)      # 16k samples per chunk
    n_chunks = int(np.ceil(len(audio) / chunk_n))

    rows = []          # (id, text)
    stats = []
    for i in range(n_chunks):
        t0 = i * CHUNK_SEC
        a = audio[i * chunk_n:(i + 1) * chunk_n]
        a16 = audio16[i * chunk16:(i + 1) * chunk16]
        dur = len(a) / SR
        if dur < MIN_SEC:
            continue
        # write the chunk (22.05 kHz mono 16-bit)
        wid = f"utt_{i:04d}"
        wp = os.path.join(out_dir, "wav", wid + ".wav")
        with wave.open(wp, "wb") as ow:
            ow.setnchannels(1)
            ow.setsampwidth(2)
            ow.setframerate(SR)
            ow.writeframes((a * 32768).astype(np.int16).tobytes())
        # transcribe the 16 kHz view
        segs, _ = model.transcribe(a16, language="en")
        text = " ".join(s.text.strip() for s in segs).strip()
        if len(text) >= MIN_CHARS:
            rows.append((wid, text))
            stats.append({"id": wid, "dur": round(dur, 2), "text": text})
        else:
            os.remove(wp)  # no usable transcript -> drop

    # write metadata
    with open(os.path.join(out_dir, "metadata.csv"), "w") as f:
        for wid, text in rows:
            f.write(f"{wid}|{text}\n")

    with open(os.path.join(out_dir, "prep_stats.json"), "w") as f:
        json.dump(stats, f, indent=2)

    total = sum(s["dur"] for s in stats)
    print(f"chunks: {n_chunks} | kept: {len(rows)} | total speech: {round(total,1)}s ({round(total/60,1)} min)")
    print(f"wrote {out_dir}/metadata.csv ({len(rows)} rows)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
