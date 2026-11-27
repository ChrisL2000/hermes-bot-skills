#!/usr/bin/env python3
"""Brain orchestrator: audio in -> transcript -> (name gate) -> LLM reply -> speech out.

STT (faster-whisper, local CPU) -> LLM (Qwen3.8-27B via vLLM :8081) ->
TTS (piper, local CPU).

Modes:
    python3 brain.py transcribe in.wav            # print transcript
    python3 brain.py reply out.wav "text"          # synth text -> wav
    python3 brain.py think in.wav out.wav          # one-shot STT->LLM->TTS
    python3 brain.py gated in.wav out.wav name     # one-shot, only if name spoken
    python3 brain.py listen name workdir           # PERSISTENT: watch workdir for
                                                    # seg_*.wav, transcribe, and
                                                    # write seg_*.txt + (if name)
                                                    # seg_*.reply.wav
"""
import os
import random
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# LLM endpoint is overridable so the brain can point at the local vLLM box OR a
# hosted OpenAI-compatible provider (Nous Portal and friends) without code edits:
#   BRAIN_LLM_URL   full chat/completions URL
#   BRAIN_LLM_MODEL model id
#   BRAIN_LLM_KEY   bearer token (omit for the keyless local vLLM)
LLM_URL = os.environ.get("BRAIN_LLM_URL", "http://localhost:8081/v1/chat/completions")
LLM_MODEL = os.environ.get("BRAIN_LLM_MODEL", "Qwen3.8-27B")
LLM_API_KEY = os.environ.get("BRAIN_LLM_KEY") or None
# OAuth-backed providers (Nous Portal) hand out ~1h access tokens. Point
# BRAIN_LLM_KEY_FILE at a JSON file written by `hermes` (auth.json) and the
# brain will re-read it and refresh through the CLI when the token is stale.
LLM_KEY_FILE = os.environ.get("BRAIN_LLM_KEY_FILE") or None
LLM_KEY_PROVIDER = os.environ.get("BRAIN_LLM_KEY_PROVIDER", "nous")


def _token_from_file(path, provider, min_ttl=300):
    """Return a valid bearer token, refreshing via `hermes auth refresh` if stale."""
    import datetime as _dt
    import json as _json
    import subprocess as _sp
    try:
        with open(path) as fh:
            blob = _json.load(fh)
        ent = (blob.get("providers") or {}).get(provider) or {}
        tok = ent.get("agent_key") or ent.get("access_token")
        exp = ent.get("expires_at")
        stale = False
        if exp:
            try:
                when = _dt.datetime.fromisoformat(exp.replace("Z", "+00:00"))
                stale = (when - _dt.datetime.now(_dt.timezone.utc)).total_seconds() < min_ttl
            except Exception:
                stale = False
        if tok and not stale:
            return tok
        _sp.run(["hermes", "auth", "refresh", provider], capture_output=True, timeout=60)
        with open(path) as fh:
            blob = _json.load(fh)
        ent = (blob.get("providers") or {}).get(provider) or {}
        return ent.get("agent_key") or ent.get("access_token")
    except Exception as e:
        print(f"[brain.llm] token file error: {e}", file=sys.stderr)
        return None


def _auth_headers():
    if LLM_KEY_FILE:
        tok = _token_from_file(LLM_KEY_FILE, LLM_KEY_PROVIDER)
        return {"Authorization": f"Bearer {tok}"} if tok else None
    if LLM_API_KEY:
        return {"Authorization": f"Bearer {LLM_API_KEY}"}
    return None
REASONING_EFFORT = os.environ.get("BRAIN_REASONING_EFFORT") or "low"
REPLY_PROB = float(os.environ.get("BRAIN_REPLY_PROB") or 0.55)
WHISPER_MODEL = os.environ.get("BRAIN_WHISPER_MODEL") or "small"  # cached: base + small
# Hyperthread oversubscription costs real CPU on CT2 models. Physical cores win:
# measured on this box (3.3 s clip) small/4t = 1.67 s, small/6t = 0.95 s,
# base/4t = 0.40 s, base/6t = 0.37 s.
WHISPER_THREADS = int(os.environ.get("BRAIN_WHISPER_THREADS") or 6)
# "loose" = name anywhere in the first three words; "strict" = utterance must
# open with the name (optionally after a greeting). Set per bot via
# jitsi.bots.<key>.wake_mode, or BRAIN_WAKE_MODE for one-off runs.
WAKE_MODE = (os.environ.get("BRAIN_WAKE_MODE") or "loose").lower()
# Default TTS voice/speaker for one-shot synthesis (announcements, cue lines).
TTS_VOICE = os.environ.get("BRAIN_VOICE") or None
TTS_SPEAKER = os.environ.get("BRAIN_SPEAKER")
TTS_SPEAKER = int(TTS_SPEAKER) if TTS_SPEAKER not in (None, "") else None
SYSTEM_PROMPT = (
    "You are BobDobbs, a meeting participant who was called into this "
    "conversation by name. Answer as a calm, concise human would in a voice "
    "meeting: one or two short sentences, plain language, no markdown, no emoji, "
    "no lists. Never mention that you are an AI unless asked directly."
)


def _load_model():
    from faster_whisper import WhisperModel
    return WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8",
                        cpu_threads=WHISPER_THREADS)


def _decode_wav(path, target_sr=16000):
    """Decode a WAV to float32 mono at `target_sr` (whisper expects 16 kHz).

    The bot's media clock is 48 kHz for wideband audio, so chunks arrive at
    48 kHz; feeding that straight to whisper makes speech ~3x too fast.
    Pure numpy on purpose: the bot runs inside a container whose loader cannot
    see the host's libblas, so ffmpeg is not reliably runnable there.
    """
    import numpy as np
    import wave

    with wave.open(path, "rb") as w:
        rate = w.getframerate()
        pcm = w.readframes(w.getnframes())
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0

    if rate != target_sr:
        if rate % target_sr == 0:                      # 48k -> 16k: box average
            step = rate // target_sr
            audio = audio[: len(audio) // step * step].reshape(-1, step).mean(axis=1)
        else:                                          # arbitrary: linear resample
            n = int(len(audio) * target_sr / rate)
            audio = np.interp(
                np.linspace(0, len(audio), n, endpoint=False),
                np.arange(len(audio)), audio,
            ).astype(np.float32)
    return audio


def transcribe(path, model=None):
    own = model is None
    if own:
        model = _load_model()
    audio = _decode_wav(path)
    segments, info = model.transcribe(audio, language="en", vad_filter=True)
    text = "".join(s.text for s in segments).strip()
    return text


def _norm(s):
    # lowercase, drop everything non-alphanumeric — so "BobDobbs", "Bob Dobbs",
    # "bobdobbs", "Bob-Dobbs" all compare equal.
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _is_silent(path, rms_floor=0.010):
    """True when a chunk is effectively silence.

    Whisper hallucinates whole sentences ("Bob's your uncle…") on near-silent
    audio, and a hallucinated line containing the wake name makes the bot answer
    a room that was not talking to it. Gate on RMS before transcribing.
    """
    try:
        import numpy as np
        audio = _decode_wav(path, target_sr=16000)
        if audio is None or len(audio) == 0:
            return True
        rms = float(np.sqrt(np.mean(np.square(audio))))
        return rms < rms_floor
    except Exception:
        return False


def addressed(transcript, name):
    """True only when the wake name is in the first few words.

    A plain substring test fires on any mention anywhere in a long chunk (and on
    words like "bobcat"), which makes the bot answer conversations that were not
    meant for it.

    Two modes (set via persona/config `wake_mode`):
      loose  (default) - name anywhere in the first three words
      strict           - the utterance must OPEN with the name, optionally after a
                         greeting ("hey bob", "hi bob", "ok bob"), which is what
                         "only answer when spoken to" means in practice.
    """
    if not name:
        return False
    words = re.findall(r"[a-z0-9]+", (transcript or "").lower())
    if not words:
        return False
    # wake_mode "always": answer anything that isn't silence. Distinct from
    # "any", which only relaxes WHERE the name may appear; here no name is needed.
    if WAKE_MODE in ("always", "all", "every"):
        return True
    target = _norm(name)
    GREETINGS = {"hey", "hi", "hello", "yo", "ok", "okay", "so", "uh", "um", "good", "morning", "afternoon", "evening"}
    # wake_mode "any": the name may sit anywhere in the chunk. 3 s chunks are
    # short, and people say "so the idea here is, Bob, ..." — strict-only gating
    # silently ignored that in the room.
    limit = len(words) if WAKE_MODE == "any" else min(3, len(words))
    n = len(target)
    for start in range(0, limit):
        acc = ""
        for w in words[start:start + 4]:
            acc += w
            if acc == target:
                if WAKE_MODE != "strict":
                    return True
                if start == 0 or all(x in GREETINGS for x in words[:start]):
                    return True
                break
            if not target.startswith(acc):
                break
    return False


FILLERS = {"yeah","yea","yep","ok","okay","right","sure","mm","mmm","hmm","uh","um",
           "thanks","thank","you","cool","nice","yup","nope","huh","what","hello","hi"}


def _should_participate(tx, name):
    """Decide whether to speak in "participate" mode: join most substantive turns,
    stay out of filler, always answer when called by name.

    Returns (speak, reason).
    """
    words = re.findall(r"[a-z0-9']+", (tx or "").lower())
    if len(words) < 3:
        return False, "too short"
    if all(w in FILLERS for w in words):
        return False, "filler only"
    if addressed(tx, name):
        return True, "addressed by name"
    if WAKE_MODE == "participate":
        p = REPLY_PROB
        if random.random() < p:
            return True, f"unprompted (p={p:.2f})"
        return False, "unprompted, rolled out"
    return False, "not addressed"



def llm_reply_tools(text, system_prompt=None, model=None, max_tokens=160, history=None,
                    rounds=2):
    """Same as llm_reply, but lets the model call room_tools (search/wiki/weather/news/
    time) and then answer. The prompt carries room_tools.DESCRIPTIONS."""
    sys_p = (system_prompt or SYSTEM_PROMPT) + "\n\n" + room_tools.DESCRIPTIONS
    convo = list(history or [])
    out = llm_reply(text, system_prompt=sys_p, model=model, max_tokens=max_tokens,
                    history=convo)
    for _ in range(rounds):
        call = room_tools.parse_tool_call(out)
        if not call:
            break
        name, arg = call
        print(f"[brain.live] tool call: {name}({arg!r})")
        result = room_tools.run(name, arg)
        print(f"[brain.live] tool result: {result[:180]!r}")
        convo = convo + [("user", text), ("assistant", out)]
        out = llm_reply(f"TOOL RESULT from {name}:\n{result}\n\nNow answer out loud, "
                        f"one or two spoken sentences.",
                        system_prompt=sys_p, model=model, max_tokens=max_tokens,
                        history=convo)
    return room_tools.TOOL_CALL.sub("", out).strip()


def _speakable(text, max_sentences=2, max_chars=260):
    """Thinking modes spend tokens on reasoning, so the returned text can be long or
    contain a restatement of the prompt. Keep the first sentences that look like
    speech, not analysis."""
    t = " ".join((text or "").split())
    if not t:
        return ""
    # drop leading "The user wants me to..." style analysis if the model leaked it
    if t.lower().startswith(("the user wants", "the user is asking", "we need to", "i need to")):
        parts = re.split(r"(?<=[.!?])\s+", t)
        keep = [p for p in parts if not p.lower().startswith(("the user wants", "the user is asking", "we need to", "i need to"))]
        t = " ".join(keep) if keep else t
    parts = re.split(r"(?<=[.!?])\s+", t)
    out = " ".join(parts[:max_sentences]).strip()
    if len(out) > max_chars:
        out = out[:max_chars].rsplit(" ", 1)[0] + "."
    return out


def llm_reply(text, system_prompt=None, model=None, max_tokens=160, history=None):
    import requests
    msgs = [{"role": "system", "content": system_prompt or SYSTEM_PROMPT}]
    for role, content in (history or [])[-16:]:
        if content:
            msgs.append({"role": role, "content": content})
    msgs.append({"role": "user", "content": text})
    body = {
        "model": model or LLM_MODEL,
        "messages": msgs,
        "max_tokens": max_tokens,
        "temperature": 0.8,
        # stock openers ("what's on the agenda?") repeated across greetings is the
        # single most "canned" tell in a meeting bot; penalties + prompt rules
        # break the loop without hurting coherence.
        "frequency_penalty": 0.4,
        "presence_penalty": 0.3,
    }
    # Local vLLM serves Qwen3.8 as a hybrid reasoning model whose chat template
    # accepts reasoning_effort in {xhigh, medium, low}. "off" disables thinking
    # entirely; the audio bot wants "low" (brief thinking, then the spoken line).
    if "localhost" in (LLM_URL or "") or "127.0.0.1" in (LLM_URL or ""):
        effort = str(REASONING_EFFORT if REASONING_EFFORT is not None else "low").lower()
        if effort in ("off", "none", "disabled", "false", "0", ""):
            body["chat_template_kwargs"] = {"enable_thinking": False}
        else:
            body["chat_template_kwargs"] = {"enable_thinking": True,
                                            "reasoning_effort": effort}
    r = requests.post(LLM_URL, json=body, timeout=120, headers=_auth_headers())
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    out = (msg.get("content") or "").strip()
    if not out:                       # reasoning model that ignored the flag
        out = (msg.get("reasoning") or "").strip()
    return out


try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import room_tools
except Exception as _e:                     # tools are optional
    room_tools = None
    print(f"[brain] room_tools unavailable: {_e}", file=sys.stderr)

KOKORO_URL = "http://127.0.0.1:7863/synth"
VOICE_STUDIO_URL = "http://127.0.0.1:7862/api/synthesize"


def _resample_wav(path, rate=48000):
    """Force a mono 16-bit WAV to `rate`.

    The conference clock is 48 kHz; feeding it a 24 kHz Kokoro file makes pjmedia
    resample on the fly inside the bridge, which is audible as thin/muffled
    speech. Rendering at the clock rate removes that step.
    """
    import wave
    import numpy as np
    try:
        with wave.open(path, "rb") as w:
            ch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            pcm = w.readframes(n)
        if sr == rate and ch == 1 and sw == 2:
            return path
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if ch > 1:
            audio = audio.reshape(-1, ch).mean(axis=1)
        if sr != rate:
            if sr % rate == 0:                        # downsample with box filter
                step = sr // rate
                audio = audio[: len(audio) // step * step].reshape(-1, step).mean(axis=1)
            else:                                     # linear resample (upsample)
                dur = len(audio) / sr
                x_old = np.linspace(0, dur, num=len(audio), endpoint=False)
                x_new = np.linspace(0, dur, num=int(dur * rate), endpoint=False)
                audio = np.interp(x_new, x_old, audio)
        out = np.clip(audio, -32768, 32767).astype(np.int16)
        with wave.open(path, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes(out.tobytes())
        return path
    except Exception as e:
        print(f"[brain.tts] resample failed: {e}", file=sys.stderr)
        return path


def synth(text, out_wav, voice=None, speaker=None):
    """TTS: xtts:<profile> -> Voice Studio clone; am_*/af_*/bm_*/bf_ -> Kokoro; else piper."""
    import pathlib
    v = voice or TTS_VOICE or "en_US-lessac-high"
    if speaker is None:
        speaker = TTS_SPEAKER
    if v.startswith("xtts:"):
        import requests
        profile = v.split(":", 1)[1]
        r = requests.post(VOICE_STUDIO_URL, data={"profile": profile, "text": text}, timeout=300)
        r.raise_for_status()
        with open(out_wav, "wb") as f:
            f.write(r.content)
        return _resample_wav(out_wav)
    if v[:3] in ("am_", "af_", "bm_", "bf_"):
        import requests
        r = requests.post(KOKORO_URL, json={"text": text, "voice": v}, timeout=180)
        r.raise_for_status()
        with open(out_wav, "wb") as f:
            f.write(r.content)
        return _resample_wav(out_wav)
    here = pathlib.Path(__file__).resolve().parent
    voices = here / "voices"
    model = str(voices / f"{v}.onnx")
    cfg = str(voices / f"{v}.onnx.json")
    piper_bin = str(here / "venv" / "bin" / "piper")
    cmd = [piper_bin, "-m", model, "-c", cfg]
    if speaker is not None:
        cmd += ["-s", str(speaker)]
    cmd += ["-f", out_wav]
    r = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"piper failed: {r.stderr}")
    return _resample_wav(out_wav)


def think(in_wav, out_wav, name=None):
    tx = transcribe(in_wav)
    print(f"[brain] transcript: {tx!r}")
    if not tx:
        print("[brain] no speech detected, no reply")
        return None
    if name is not None and not addressed(tx, name):
        print(f"[brain] not addressed to {name!r}, staying silent")
        return None
    reply = llm_reply(tx)
    print(f"[brain] reply: {reply!r}")
    synth(reply, out_wav)
    print(f"[brain] wrote {out_wav}")
    return reply


def listen(name, workdir):
    import json as _json
    import pathlib
    global WAKE_MODE
    wd = pathlib.Path(workdir)
    wd.mkdir(parents=True, exist_ok=True)

    # persona: bot config writes optional persona.json ({system_prompt, voice,
    # model}) into the workdir; fall back to module defaults when absent.
    persona = {}
    pj = wd / "persona.json"
    if pj.exists():
        try:
            persona = _json.loads(pj.read_text())
        except Exception as e:
            print(f"[brain.live] bad persona.json, ignoring: {e}")
    system_prompt = persona.get("system_prompt") or SYSTEM_PROMPT
    voice = persona.get("voice") or None
    WAKE_MODE = (persona.get("wake_mode") or WAKE_MODE).lower()
    llm_model = persona.get("model") or LLM_MODEL
    speaker = persona.get("speaker")
    if speaker is not None:
        speaker = int(speaker)

    model = _load_model()
    processed = set()
    REPLY_COOLDOWN = float(persona.get("cooldown") or 15.0)  # seconds between replies
    MAX_TOKENS = int(persona.get("max_tokens") or 160)      # caps spoken length
    global REASONING_EFFORT, REPLY_PROB
    if persona.get("reasoning_effort") is not None:
        REASONING_EFFORT = persona["reasoning_effort"]
    REPLY_PROB = float(persona.get("reply_prob") or REPLY_PROB)
    USE_TOOLS = bool(persona.get("tools")) and room_tools is not None
    last_reply_at = 0.0
    last_reply_norm = ""
    HISTORY = []                       # [(role, content)] recent turns, for continuity
    HISTORY_TURNS = int(persona.get("history_turns") or 8)
    SUPERVISED = os.environ.get("BRAIN_SUPERVISED") == "1"
    print(f"[brain.live] model loaded (name={name!r}, voice={voice!r}, model={llm_model!r}, speaker={speaker!r}), watching {wd}")
    while True:
        try:
            files = [f for f in sorted(wd.glob("seg_*.wav"))
                     if ".reply." not in f.name
                     and os.path.exists(str(f) + ".done")]
        except Exception:
            files = []
        if SUPERVISED and os.getppid() == 1:
            print("[brain.live] parent gone (reparented to init); exiting")
            return
        for f in files:
            if f.name in processed:
                continue
            if _is_silent(str(f)):
                print(f"[brain.live] {f.name}: silence (energy gate)")
                try:
                    f.with_suffix(".txt").write_text("")
                except Exception:
                    pass
                processed.add(f.name)
                continue
            t_stt0 = time.time()
            try:
                tx = transcribe(str(f), model=model)
            except Exception as e:
                print(f"[brain.live] transcribe error {f.name}: {e}")
                tx = ""
            marker = f.with_suffix(".txt")
            try:
                marker.write_text(tx or "")
            except Exception:
                pass
            stt_ms = int((time.time() - t_stt0) * 1000)
            print(f"[brain.live] {f.name}: {tx!r} (stt={stt_ms}ms)")
            ntx = _norm(tx)
            if ntx and last_reply_norm and (ntx in last_reply_norm or last_reply_norm[:40] in ntx):
                # the room is echoing the bot's own voice back through a mic
                print("[brain.live] echo of own reply, ignoring")
                processed.add(f.name)
                continue
            speak, why = _should_participate(tx, name)
            if tx and speak:
                if time.time() - last_reply_at < REPLY_COOLDOWN:
                    print(f"[brain.live] would speak ({why}) but within cooldown ({REPLY_COOLDOWN:.0f}s); skipping")
                else:
                    print(f"[brain.live] replying ({why})")
                    try:
                        t_llm0 = time.time()
                        fn = llm_reply_tools if USE_TOOLS else llm_reply
                        reply = _speakable(fn(tx, system_prompt=system_prompt,
                                              model=llm_model, max_tokens=MAX_TOKENS,
                                              history=HISTORY[-(HISTORY_TURNS*2):]))
                        HISTORY.append(("user", tx))
                        HISTORY.append(("assistant", reply))
                        del HISTORY[:max(0, len(HISTORY) - HISTORY_TURNS * 2)]
                        llm_ms = int((time.time() - t_llm0) * 1000)
                        print(f"[brain.live] reply: {reply!r} (llm={llm_ms}ms)")
                        t_tts0 = time.time()
                        synth(reply, str(f.with_suffix(".reply.wav")), voice=voice, speaker=speaker)
                        tts_ms = int((time.time() - t_tts0) * 1000)
                        print(f"[timing] stt={stt_ms} llm={llm_ms} tts={tts_ms} total={stt_ms+llm_ms+tts_ms}ms")
                        last_reply_at = time.time()
                        last_reply_norm = _norm(reply)
                    except Exception as e:
                        print(f"[brain.live] reply error: {e}")
            processed.add(f.name)
        time.sleep(0.25)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "transcribe":
        print(transcribe(sys.argv[2]))
    elif cmd == "reply":
        synth(sys.argv[3], sys.argv[2])
        print(f"wrote {sys.argv[2]}")
    elif cmd == "think":
        think(sys.argv[2], sys.argv[3], name=None)
    elif cmd == "gated":
        think(sys.argv[2], sys.argv[3], name=sys.argv[4])
    elif cmd == "listen":
        listen(sys.argv[2], sys.argv[3])
    else:
        print(__doc__)
        sys.exit(2)
