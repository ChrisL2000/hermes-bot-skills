---
name: voice-cloning
description: "Build a local, open-source voice-cloning web app (Coqui XTTS v2 + Gradio) that runs inside the Hermes/Zeppo Docker container on a GPU, accepts speech samples + text (or RAG-retrieved text), and outputs the cloned voice as audio. Covers extending the zeppo-hermes image with TTS/Gradio, publishing the app to the Docker host browser via port mapping, and the GPU/persistence requirements. Trigger classes: 'voice clone from samples', 'make a web app that speaks in my voice', 'XTTS in Docker', 'text-to-speech with cloned voice', 'Hermes voice app', 'local TTS web UI'."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [voice-cloning, xtts, tts, gradio, docker, gpu, web-app, zeppo, audio]
    related_skills: [embedding-pipeline, zeppo-discord-bot]
---

# Local Voice-Cloning Web App (XTTS v2 + Gradio)

## Overview
Lets a user upload a short speech sample, clone the voice with **Coqui XTTS v2** (open-source,
multilingual, ~6s reference audio), and have the cloned voice read arbitrary text — either typed
freely or pulled from the local RAG knowledge base (reusing `pipeline.py`/Chroma). The whole thing
runs in the `zeppo-hermes` Docker image on the host GPU and is published to the Docker host
browser via a port mapping.

Why XTTS v2: best open-source cloning that fits "samples -> cloned voice reading text", runs on
CUDA (RTX 4070 Ti here), mature `TTS` pip package. Note: Coqui the company shut down, but the
`TTS` library and the `xtts_v2` checkpoint remain downloadable and work.

## When to Use
- "Build me a web app that clones my voice and reads text aloud."
- "Add voice output to the RAG bot."
- "Run XTTS in the Hermes Docker container."
Do NOT use for: precise singing/identity replication at studio quality (that's RVC, a different,
heavier class); or cloud TTS (ElevenLabs etc.) — those are config-only, not this local stack.

## Architecture
```
speech sample (upload) ──► XTTS speaker embedding (GPU)
                                      │
text (typed OR RAG answer) ──────────┤──► XTTS.tts_to_file() ──► audio.wav
                                      │
              (optional) RAG: pipeline.py query ──► context text
```
- Web UI: Gradio `Blocks`, served on `0.0.0.0:7860`.
- TTS: `TTS("tts_models/multilingual/multi-dataset/xtts_v2").to("cuda"/"cpu")`.
- Host access: `docker run -p 7860:7860 ...` → browse `http://localhost:7860` on the Docker host.
- RAG text source reuses the existing `/opt/rag/pipeline.py` + `/rag_data` Chroma store.

## Setup (extend the zeppo-hermes image)
Add to the Dockerfile (on top of the RAG stack from `embedding-pipeline`):
```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends libsndfile1 ffmpeg \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir TTS "transformers==4.41.1" gradio soundfile librosa
COPY rag/voice_app.py /opt/rag/voice_app.py
COPY rag/cache_xtts.py /opt/rag/cache_xtts.py
ENV COQUI_TOS_ACCEPTED=1
RUN echo y | python3 /opt/rag/cache_xtts.py && echo "xtts_v2 cached"
```
NOTE: do NOT inline the pre-cache `python3 -c "..."` in the Dockerfile (parse error), and do
NOT rely on `add_safe_globals` alone — the `cache_xtts.py` script must monkeypatch `torch.load`
to `weights_only=False` (torch >=2.6 default). See `embedding-pipeline/references/xtts-docker-build.md`.
Build:
```bash
cd <hermes>/docker
cp ../rag/voice_app.py rag/voice_app.py
docker build --no-cache -f Dockerfile.zeppo -t zeppo-hermes:with-voice .
```
Build is SLOW (XTTS ~1.8GB + CUDA torch). Run in background with notify. The XTTS-specific
build pitfalls (Coqui ToS interactive prompt, `BeamSearchScorer` ImportError from too-new
`transformers`, torch 2.6 `weights_only` safe-load error) and their verified fixes are in
`embedding-pipeline/references/xtts-docker-build.md`. The cross-cutting Docker pitfalls
(MSYS path conversion, `--extra-index-url`, stale Dockerfile path, secret corruption) are in
`embedding-pipeline/references/docker-build-pitfalls.md`.

## Required Hermes/Docker config for the running app
```
terminal.docker_extra_args: ["--gpus","all"]   # GPU passthrough
terminal.docker_volumes:
  - <hermes>/rag:/opt/rag          # voice_app.py + pipeline.py (editable without rebuild)
  - <hermes>/rag_data:/rag_data     # persistent Chroma store (RAG text source)
```
Launch a PERSISTENT container (not Hermes's ephemeral per-command ones):
```bash
docker run -d --name hermes-voice --gpus all \
  -p 7860:7860 \
  -v "$HOME/.hermes/rag:/opt/rag" \
  -v "$HOME/.hermes/rag_data:/rag_data" \
  zeppo-hermes:with-voice python3 /opt/rag/voice_app.py --host 0.0.0.0 --port 7860
```
Then open `http://localhost:7860` on the Docker host (Docker Desktop forwards container ports to
host `localhost`). Verify: `curl -sI http://localhost:7860 | head -1` → `HTTP/1.1 200`.

## voice_app.py pattern (key parts)
```python
from TTS.api import TTS
tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to("cuda")
tts.tts_to_file(text=text, speaker_wav=sample_path, language="en", file_path=out.wav)
```
- `gr.Audio(type="filepath", sources=["upload"])` gives a real file path for `speaker_wav`.
- RAG text: `subprocess.run([sys.executable, "/opt/rag/pipeline.py", "query", q, "--coll", c])`.
- `ui.launch(server_name="0.0.0.0", server_port=7860)` — MUST be 0.0.0.0, not 127.0.0.1.

## Verification Checklist
- [ ] Image builds; `python3 -c "from TTS.api import TTS; TTS('...xtts_v2')"` works in-container
- [ ] `nvidia-smi` in container shows the GPU (--gpus all passed)
- [ ] `curl -sI http://localhost:7860` returns 200 from the HOST
- [ ] Upload a >=3s clean sample → type text → "Speak" → audio plays in cloned voice
- [ ] (RAG path) a question returns an answer spoken in the cloned voice

## Common Pitfalls
1. **Gradio bound to 127.0.0.1** — port mapping won't reach it. Always `server_name="0.0.0.0"`.
2. **MSYS rewrites `-v /opt/rag`** to a Windows path on git-bash hosts. Prefix with
   `MSYS_NO_PATHCONV=1` and use `-v "C:/Users/.../rag:/opt/rag"`. (details in
   embedding-pipeline/references/docker-build-pitfalls.md)
3. **Reference audio too short / noisy / multi-speaker** — XTTS needs ~3-6s clean single-speaker
   audio; bad samples → poor or unstable clones.
4. **`language` mismatch** — set `language="en"` (or correct code); wrong language → garbled output.
5. **Image too big / build slow** — XTTS pulls ~1.8GB; build in background, don't block.
6. **RAG text path needs ANTHROPIC_API_KEY** (for the answer), but pure free-text TTS does not —
   the app degrades gracefully (returns raw context) if the key is missing.
7. **Stale Dockerfile** — build context is `docker/`; editing only the Desktop copy won't rebuild.
8. **XTTS build blockers** — Coqui ToS interactive prompt (`echo y |`/env), `BeamSearchScorer`
   ImportError (pin `transformers==4.41.1`, leave `TTS` UNPINNED), Dockerfile parse error from
   inline multi-line Python (use a separate `cache_xtts.py`), and torch 2.6 `weights_only`
   safe-load failure (`monkeypatch torch.load` to `weights_only=False`). The `TTS==0.22.4` pin is
   WRONG (version does not exist). Full verified sequence in
   `embedding-pipeline/references/xtts-docker-build.md`.

## One-Shot Recipe
```bash
# 1) extend image
cd <hermes>/docker && cp ../rag/voice_app.py rag/voice_app.py
docker build --no-cache -f Dockerfile.zeppo -t zeppo-hermes:with-voice .
# 2) run persistent, GPU, port-exposed
docker run -d --name hermes-voice --gpus all -p 7860:7860 \
  -v "$HOME/.hermes/rag:/opt/rag" -v "$HOME/.hermes/rag_data:/rag_data" \
  zeppo-hermes:with-voice python3 /opt/rag/voice_app.py --host 0.0.0.0 --port 7860
# 3) open http://localhost:7860
```
