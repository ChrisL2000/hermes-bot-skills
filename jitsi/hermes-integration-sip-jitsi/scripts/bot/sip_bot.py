#!/usr/bin/env python3
"""Hermes conference bot — SIP client (Component 3 / ears-and-mouth, SIP leg).

Registers as `bot` to the FreeSWITCH registrar on robertdobbs, then places a
call to the `jigasi` extension carrying the target conference room in the
X-Room-Name SIP header. Jigasi bridges that call into the named room on
meet.dobbscloud.com.

Only the SIP signaling + RTP transport live here. No STT/LLM/TTS intelligence
(that is Component 2 / the brain, a separate process).

Usage:
    python3 sip_bot.py register           # just REGISTER and exit (200 OK check)
    python3 sip_bot.py dial <room>        # register + dial jigasi for <room>
    python3 sip_bot.py call <room> [secs] # register + dial + hold audio N secs

Config comes from sip.json in this directory (never hardcoded, never in args).
"""
import json
import os
import pathlib
import queue
import subprocess
import sys
import threading
import time

import pjsua2 as pj

HERE = os.path.dirname(os.path.abspath(__file__))

# --- graceful shutdown + single-instance lock ---------------------------------
# pkill/SIGTERM used to kill Python outright, skipping the finally block that
# calls hangup() — leaving FreeSWITCH holding an orphaned bridge (a ghost bot
# stuck in the room). This installs a handler that merely flips a flag; every
# pump loop checks it and winds down through the normal hangup -> libDestroy
# path on the way out.
STOP_REQUESTED = False
TEARING_DOWN = False

def _on_signal(signum, frame):
    global STOP_REQUESTED
    STOP_REQUESTED = True
    _start_stop_watchdog()

_lock_fd = None
ACTIVE_CALL = None
_watchdog_started = False


def _start_stop_watchdog(grace=6.0):
    """Last-resort teardown: if the pump loop does not finish the graceful hangup
    in `grace` seconds (seen when pjsua holds the GIL inside a C callback), send
    the BYE from a helper thread and exit. Without this FreeSWITCH keeps the
    bridge open and the bot stays a ghost in the room."""
    global _watchdog_started
    if _watchdog_started:
        return
    _watchdog_started = True

    def _wd():
        time.sleep(grace)
        print("[teardown] watchdog: forcing hangup + exit", file=sys.stderr)
        try:
            c = ACTIVE_CALL
            if c is not None and c.isActive():
                c.hangup(pj.CallOpParam())
                time.sleep(0.4)
        except Exception:
            pass
        os._exit(0)

    threading.Thread(target=_wd, daemon=True).start()

def acquire_lock():
    global _lock_fd
    try:
        import fcntl
        _lock_fd = open("/tmp/jitsi_sip_bot.lock", "w")
        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (OSError, ImportError):
        return False

def release_lock():
    global _lock_fd
    if _lock_fd is not None:
        try:
            import fcntl
            fcntl.flock(_lock_fd, fcntl.LOCK_UN)
            _lock_fd.close()
        except Exception:
            pass
        _lock_fd = None


def load_config(bot_name=None):
    """Resolve bot config: Hermes config.yaml `jitsi:` section wins, sip.json is fallback.

    Returns a flat dict carrying the SIP transport fields (user/server/ports/
    bind_ip/secret) plus the persona fields (name, system_prompt, voice, model,
    room). Secrets are NOT stored in config.yaml — `secret` is read from the
    JITSI_SIP_SECRET env var (Hermes .env) and only falls back to sip.json.
    """
    hermes_home = os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes"))
    cfg_path = os.path.join(hermes_home, "config.yaml")

    try:
        import yaml
        with open(cfg_path) as f:
            raw = yaml.safe_load(f) or {}
        jitsi = raw.get("jitsi") or {}
        bots = jitsi.get("bots") or {}

        # choose bot: explicit arg > default_bot > the only bot > first
        if not bot_name:
            bot_name = jitsi.get("default_bot")
        if bot_name not in bots:
            if len(bots) == 1:
                bot_name = next(iter(bots))
            else:
                bot_name = next(iter(bots), None)
        bot = (bots.get(bot_name) or {}) if bot_name else {}
        sip = bot.get("sip") or {}

        cfg = {
            "user": sip.get("user"),
            "server": sip.get("server"),
            "server_port": sip.get("server_port", 5060),
            "bind_ip": sip.get("bind_ip"),
            "sip_port": sip.get("sip_port", 5080),
            "name": bot.get("name") or bot_name or "BobDobbs",
            "system_prompt": bot.get("system_prompt"),
            "voice": bot.get("voice"),
            "model": bot.get("model"),
            "llm_url": bot.get("llm_url"),
            "llm_key_file": bot.get("llm_key_file"),
            "speaker": bot.get("speaker"),
            "wake_mode": bot.get("wake_mode"),
            "max_tokens": bot.get("max_tokens"),
            "cooldown": bot.get("cooldown"),
            "reply_prob": bot.get("reply_prob"),
            "reasoning_effort": bot.get("reasoning_effort"),
            "history_turns": bot.get("history_turns"),
            "tools": bot.get("tools"),
            "presence_enabled": bot.get("presence_enabled"),
            "presence_ssh": bot.get("presence_ssh"),
            "presence_poll_secs": bot.get("presence_poll_secs"),
            "announce_join": bot.get("announce_join"),
            "announce_leave": bot.get("announce_leave"),
            "jicofo_container": bot.get("jicofo_container"),
            "chunk_secs": bot.get("chunk_secs"),
            "whisper_model": bot.get("whisper_model"),
            "whisper_threads": bot.get("whisper_threads"),
            "room": bot.get("room"),
        }
        cfg["secret"] = os.environ.get("JITSI_SIP_SECRET")
        if not cfg["server"]:
            cfg["server"] = os.environ.get("JITSI_SIP_SERVER")
        if not cfg["user"]:
            cfg["user"] = os.environ.get("JITSI_SIP_USER", "bot")
        if not cfg.get("bind_ip"):
            cfg["bind_ip"] = os.environ.get("JITSI_SIP_BIND_IP")
        return cfg
    except (ImportError, FileNotFoundError) as e:
        # Hermes config absent or unreadable -> fall back to the legacy sip.json
        with open(os.path.join(HERE, "sip.json")) as f:
            cfg = json.load(f)
        cfg["secret"] = os.environ.get("JITSI_SIP_SECRET", cfg.get("secret"))
        return cfg


class BotAccount(pj.Account):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.reg_ok = False

    def onRegState(self, prm):
        code = prm.code
        reason = prm.reason
        acc_info = self.getInfo()
        uri = acc_info.uri
        print(f"[register] {uri}: code={code} reason={reason}")
        if code == 200:
            self.reg_ok = True
        elif code and code >= 300:
            self.reg_ok = False


class BotCall(pj.Call):
    def __init__(self, acc, room):
        super().__init__(acc)
        self.room = room
        self.answered = False

    def onCallState(self, prm):
        # During teardown pjsua frees call slots while it still walks the call
        # list; letting the SWIG director re-enter Python here is what triggers
        # `pjsua_call_set_user_data: Assertion ... failed` (SIGABRT / exit 134).
        if TEARING_DOWN:
            return
        info = self.getInfo()
        state = info.state
        state_text = info.stateText
        print(f"[call] room={self.room} state={state} ({state_text}) lastStatus={info.lastStatusCode}")
        if state == pj.PJSIP_INV_STATE_CONFIRMED:
            self.answered = True


def make_transport_cfg(cfg):
    tc = pj.TransportConfig()
    # bind SIP to the Tailnet IP only (never the public interface)
    tc.boundAddress = cfg.get("bind_ip", "100.93.126.10")
    tc.port = int(cfg.get("sip_port", 5080))
    return tc


def make_ep_cfg(cfg):
    epc = pj.EpConfig()
    epc.logConfig.level = 4          # fewer logs
    epc.logConfig.consoleLevel = 4
    epc.uaConfig.maxCalls = 4
    # Wideband end to end: the default 16 kHz conference clock caps the whole
    # path at 8 kHz of bandwidth, which is what makes the bot sound muffled even
    # though the SIP leg negotiates opus/48000. The recorder then writes 48 kHz
    # chunks; brain.py resamples them to 16 kHz for whisper.
    epc.medConfig.clockRate = 48000
    epc.medConfig.sndClockRate = 48000
    return epc


def set_null_audio(ep):
    # Headless: no physical sound card. Use pjsip's null audio device so the
    # RTP/conference bridge still spins up without a default ALSA device.
    try:
        ep.audDevManager().setNullDev()
    except Exception as e:
        print(f"setNullDev failed: {e}")


def set_codec_priority(ep):
    """Prefer wideband codecs on the SIP leg so whispered STT gets real audio.

    Default pjsua2 order puts PCMU/PCMA (8 kHz) first; whisper on 4 kHz of
    bandwidth hallucinates badly. Opus (48 kHz) is what jigasi already offers on
    its leg, so matching it end-to-end means no narrowband transcode anywhere.
    Priority is 0-255 (bigger = preferred, 0 = disabled)."""
    prefs = [
        ("opus/48000", 255),
        ("G722/16000", 220),
        ("G722/8000", 200),
        ("PCMU/8000", 180),
        ("PCMA/8000", 170),
    ]
    for cid, prio in prefs:
        try:
            ep.codecSetPriority(cid, prio)
        except Exception as e:
            print(f"setCodecPriority({cid}) failed: {e}")


def build_account_cfg(cfg):
    ac = pj.AccountConfig()
    # Display name in the SIP identity is what FreeSWITCH reads as cid_name and
    # forwards on to Jigasi -> Jitsi participant name. Default to the persona
    # name so the bot shows as "Bob" (etc.) instead of the bare SIP user "bot".
    display = cfg.get("display_name") or cfg.get("name") or cfg["user"]
    ac.idUri = f'"{display}" <sip:{cfg["user"]}@{cfg["server"]}>'
    ac.regConfig.registrarUri = f"sip:{cfg['server']}:{cfg.get('server_port', 5060)}"
    cred = pj.AuthCredInfo("digest", "*", cfg["user"], 0, cfg["secret"])
    ac.sipConfig.authCreds.append(cred)
    ac.regConfig.timeoutSec = 30
    ac.regConfig.retryIntervalSec = 5
    return ac


def _last_status(call):
    """Last SIP status for logging. getInfo() raises once the INVITE session is
    gone (PJSIP_ESESSIONTERMINATED), and an uncaught raise here aborts the whole
    process during interpreter shutdown (pjsua2 Endpoint.__del__ -> libDestroy
    -> assertion -> exit 134)."""
    try:
        return call.getInfo().lastStatusCode
    except Exception:
        return "n/a"


def make_call(cfg, room, hold_secs):
    ep = pj.Endpoint()
    ep.libCreate()
    ep.libInit(make_ep_cfg(cfg))
    set_null_audio(ep)
    set_codec_priority(ep)

    tc = make_transport_cfg(cfg)
    ep.transportCreate(pj.PJSIP_TRANSPORT_UDP, tc)
    ep.libStart()

    acc = BotAccount(cfg)
    acc.create(build_account_cfg(cfg))

    # wait for registration to settle
    deadline = time.time() + 15
    while time.time() < deadline:
        ep.libHandleEvents(50)
        if acc.reg_ok:
            break
    if not acc.reg_ok:
        print("FATAL: registration did not reach 200 OK", file=sys.stderr)
        destroy(ep, acc)
        sys.exit(1)
    print(f"registered as bot@{cfg['server']}")

    global ACTIVE_CALL
    call = BotCall(acc, room)
    ACTIVE_CALL = call

    # Build an out-of-dialog INVITE to the jigasi extension with custom headers.
    prm = pj.CallOpParam()
    # X-Room-Name is what jigasi reads (JITSI_MEET_ROOM_HEADER_NAME).
    hdr = pj.SipHeader()
    hdr.hName = "X-Room-Name"
    hdr.hValue = room
    prm.txOption.headers.push_back(hdr)

    print(f"dialing jigasi for room '{room}' ...")
    uri = f"sip:jigasi@{cfg['server']}"
    try:
        call.makeCall(uri, prm)
    except pj.Error as e:
        print(f"FATAL makeCall error: {e}", file=sys.stderr)
        destroy(ep, acc, call)
        sys.exit(1)

    # progress events until answered or timeout
    deadline = time.time() + 30
    while time.time() < deadline and not call.answered:
        ep.libHandleEvents(50)
    if call.answered:
        print(f"CALL ANSWERED: room={room}")
    else:
        print(f"call not answered within 30s (lastStatus={_last_status(call)})", file=sys.stderr)

    if hold_secs > 0:
        print(f"holding for {hold_secs}s ...")
        end = time.time() + hold_secs
        while time.time() < end:
            ep.libHandleEvents(50)
    else:
        # keep a couple seconds to observe, then hang up
        end = time.time() + 3
        while time.time() < end:
            ep.libHandleEvents(50)

    if call.answered:
        call.hangup(pj.CallOpParam())
        time.sleep(0.3)

    destroy(ep, acc, call)
    return call.answered


def destroy(ep, *objs):
    """Tear down the endpoint in the ONE order pjsua tolerates.

    The old version only nulled `thisown` and called libDestroy(). That still
    aborts with `pjsua_call_set_user_data: Assertion ... failed` (exit 134)
    because libDestroy walks the call list while the SWIG director can still
    re-enter Python. Correct order:
      1. set TEARING_DOWN so onCallState stops calling back into pjsua;
      2. hang up a live call and pump events until the BYE is sent;
      3. drop ownership on every wrapper;
      4. libDestroy().
    """
    global TEARING_DOWN
    TEARING_DOWN = True

    has_call = False
    for o in objs:
        try:
            if hasattr(o, "hangup") and hasattr(o, "isActive"):
                has_call = True
                if o.isActive():
                    o.hangup(pj.CallOpParam())
        except Exception:
            pass
    # let the BYE and the media teardown go out
    for _ in range(40):
        try:
            ep.libHandleEvents(10)
        except Exception:
            break

    if has_call:
        # pjsua2 cannot destroy an endpoint that still has Python Call
        # subclasses registered: during libDestroy() the C layer frees call
        # slots while the SWIG director still re-enters Python, which hits
        # `pjsua_call_set_user_data: Assertion 'call_id < max_calls' failed`
        # (SIGABRT / exit 134). The BYE is already on the wire at this point, so
        # exit the process directly rather than walking into the abort.
        print("[teardown] call closed; exiting before libDestroy", file=sys.stderr)
        # os._exit skips Python's buffer flush, which silently swallows every
        # print() made while stdout is redirected to a file.
        try:
            sys.stdout.flush(); sys.stderr.flush()
        except Exception:
            pass
        os._exit(0)

    for o in objs:
        try:
            o.thisown = False
        except Exception:
            pass
    try:
        ep.libDestroy()
    except Exception:
        pass


def wav_duration(path):
    import wave
    with wave.open(path, "rb") as w:
        return w.getnframes() / float(w.getframerate())


# --- presence (join/leave announcements) --------------------------------------
# The bot is a SIP participant, so it cannot see Jitsi presence directly. Jicofo
# exposes per-room membership on its container-local debug port; we read it over
# ssh (the PVE/dobbscloudeast host runs it on 127.0.0.1:8888) and diff the human
# occupant set. jigasi/jibri/transcriber members are ignored so the bot does not
# announce itself.
JICOFO_ROOM_URL = "localhost:8888/debug/conference/%s%%40muc.meet.jitsi"


def _presence_members(ssh_target, room, jicofo_container, timeout=10):
    """{id: participant_record} for HUMANS in the room, or None on failure.

    Backed by room_profile.participants() so every join/leave event can be logged
    with the full Jicofo record (role, codecs, mute state, jid, features).
    """
    try:
        sys.path.insert(0, HERE)
        import room_profile
        recs = room_profile.participants(ssh_target=ssh_target, room=room, container=jicofo_container)
    except Exception as e:
        print(f"[presence] poll failed: {e}")
        return None
    if not recs:
        return None
    return {r["id"]: r for r in recs if r.get("kind") == "human"}


def _log_room_event(room, event, record):
    try:
        sys.path.insert(0, HERE)
        import room_profile
        path = room_profile.append_event(room, {"event": event, "participant": record})
        print(f"[room] {event}: {record.get('label')} ({record.get('role')}) -> {path}")
    except Exception as e:
        print(f"[room] event log failed: {e}")


def _prejoin_snapshot(room, cfg, workdir):
    """Read the room BEFORE dialing: participants, counts, config, IP evidence."""
    try:
        sys.path.insert(0, HERE)
        import room_profile
        snap = room_profile.room_snapshot(
            ssh_target=cfg.get("presence_ssh") or "chrismok@100.83.185.118",
            room=room,
            container=cfg.get("jicofo_container") or "jitsi-migrate-11248-jicofo-1")
        snap["client_ip_evidence"] = room_profile.web_client_ips(
            ssh_target=cfg.get("presence_ssh") or "chrismok@100.83.185.118",
            room=room,
            container=cfg.get("web_container") or "jitsi-migrate-11248-web-1")
        snap["media_peers"] = room_profile.media_peer_addresses(
            ssh_target=cfg.get("presence_ssh") or "chrismok@100.83.185.118")
        if workdir is not None:
            try:
                (workdir / "room_profile.json").write_text(json.dumps(snap, indent=2))
            except Exception:
                pass
        room_profile.append_event(room, {"event": "pre_join_snapshot", "snapshot": snap})
        humans = [p["label"] for p in snap["participants"] if p["kind"] == "human"]
        print(f"[room] pre-join: {snap['participant_count']} participant(s), humans={humans}, "
              f"title={snap['title']!r}, ip_evidence={len(snap['client_ip_evidence'])}")
        return snap
    except Exception as e:
        print(f"[room] pre-join snapshot failed: {e}")
        return None


def _presence_watcher(ssh_target, room, jicofo_container, poll_secs, out_queue, stop_evt):
    baseline = None
    while not stop_evt.is_set():
        cur = _presence_members(ssh_target, room, jicofo_container)
        if cur is not None:
            if baseline is None:
                baseline = cur
                print(f"[presence] baseline: {len(cur)} human(s) {sorted(cur.values())}")
            else:
                for k in cur.keys() - baseline.keys():
                    out_queue.put(("join", cur[k]))
                    _log_room_event(room, "join", cur[k])
                for k in baseline.keys() - cur.keys():
                    out_queue.put(("leave", baseline[k]))
                    _log_room_event(room, "leave", baseline[k])
                baseline = cur
        stop_evt.wait(poll_secs)


def _speak_text(cfg, text, workdir, idx):
    """Synthesize an announcement with the bot's own voice; return wav path."""
    brain_py = os.path.abspath(os.path.join(HERE, "..", "brain", "brain.py"))
    brain_venv_py = os.path.abspath(os.path.join(HERE, "..", "brain", "venv", "bin", "python"))
    out = os.path.join(str(workdir), f"ann_{idx:03d}.wav")
    env = dict(os.environ)
    if cfg.get("llm_url"):
        env["BRAIN_LLM_URL"] = cfg["llm_url"]
    if cfg.get("voice"):
        env["BRAIN_VOICE"] = cfg["voice"]
    if cfg.get("speaker") is not None:
        env["BRAIN_SPEAKER"] = str(cfg["speaker"])
    r = subprocess.run([brain_venv_py, brain_py, "reply", out, text],
                       capture_output=True, text=True, timeout=180, env=env)
    if r.returncode != 0 or not os.path.exists(out):
        print(f"[presence] synth failed: {r.stderr.strip()[:200]}")
        return None
    return out


def _play_wav(ep, call_media, path):
    dur = wav_duration(path)
    print(f"[mouth] speaking {os.path.basename(path)} ({dur:.2f}s) ...")
    rp = pj.AudioMediaPlayer()
    rp.createPlayer(path, pj.PJMEDIA_FILE_NO_LOOP)
    rp.startTransmit(call_media)
    end = time.time() + dur + 0.3
    while time.time() < end and not STOP_REQUESTED:
        ep.libHandleEvents(50)
    try:
        rp.stopTransmit(call_media)
    except pj.Error:
        pass
    del rp
    time.sleep(0.3)


# --- voice chooser -----------------------------------------------------------
# piper voices live as <name>.onnx (+ <name>.onnx.json) in brain/voices/. The
# global catalog (rhasspy/piper-voices voices.json) maps <name> -> {files: {
# relpath: {size_bytes, md5_digest}}}. Download = base_url + relpath.
VOICES_DIR = os.path.abspath(os.path.join(HERE, "..", "brain", "voices"))
VOICES_JSON_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/voices.json"
VOICES_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


def _voices_catalog():
    import urllib.request
    import json as _json
    req = urllib.request.Request(VOICES_JSON_URL, headers={"User-Agent": "hermes-sip-bot/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return _json.loads(r.read().decode("utf-8"))


def list_voices():
    """Print installed piper voices and the subset of the catalog available to install."""
    import glob
    installed = {os.path.basename(p)[:-5] for p in glob.glob(os.path.join(VOICES_DIR, "*.onnx"))}
    print(f"=== installed voices (brain/voices) ===")
    for v in sorted(installed):
        print(f"  * {v}")
    if not installed:
        print("  (none)")

    try:
        cat = _voices_catalog()
    except Exception as e:
        print(f"\n(cannot reach catalog: {e})")
        return

    en = {k: v for k, v in cat.items()
          if v.get("language", {}).get("family") == "en"}
    print(f"\n=== English voices available to install ({len(en)}) ===")
    print("  name                     quality  size    speakers")
    for k in sorted(en):
        v = en[k]
        onnx = next((f for f in v["files"] if f.endswith(".onnx")), None)
        size = v["files"][onnx]["size_bytes"] // (1024 * 1024) if onnx else 0
        mark = " (installed)" if k in installed else ""
        print(f"  {k:<25} {v.get('quality','?'):<8} {size:>3}MB  spk={v.get('num_speakers',1)}{mark}")
    print("\nset one with:  sip_bot.py set-voice <name> [bot_key]")


def set_voice(name, bot_key=None):
    """Download a piper voice (if missing) and set it in jitsi.bots.<bot_key>.voice."""
    import pathlib
    import urllib.request
    import json as _json

    onnx = os.path.join(VOICES_DIR, f"{name}.onnx")
    jcfg = os.path.join(VOICES_DIR, f"{name}.onnx.json")

    if not (os.path.exists(onnx) and os.path.exists(jcfg)):
        try:
            cat = _voices_catalog()
            entry = cat.get(name)
        except Exception as e:
            print(f"cannot reach catalog to look up {name!r}: {e}", file=sys.stderr)
            sys.exit(1)
        if not entry:
            print(f"unknown voice {name!r}; run `sip_bot.py voices` to list names", file=sys.stderr)
            sys.exit(1)
        os.makedirs(VOICES_DIR, exist_ok=True)
        for relpath in entry["files"]:
            if not (relpath.endswith(".onnx") or relpath.endswith(".onnx.json")):
                continue
            url = VOICES_BASE_URL + relpath
            dest = os.path.join(VOICES_DIR, os.path.basename(relpath))
            print(f"downloading {relpath} ...")
            req = urllib.request.Request(url, headers={"User-Agent": "hermes-sip-bot/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    f.write(chunk)
            print(f"  -> {dest}")
    else:
        print(f"voice {name!r} already installed")

    # set the config
    import subprocess as _sp
    target = f"jitsi.bots.{bot_key}.voice" if bot_key else "jitsi.bots." + _default_bot_key() + ".voice"
    r = _sp.run(["hermes", "config", "set", target, name, "--force"], capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip())
    if r.returncode != 0:
        print("config set failed", file=sys.stderr)
        sys.exit(1)
    print(f"set {target} = {name} (take effect on next `converse`)")


def _default_bot_key():
    try:
        import yaml
        hermes_home = os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes"))
        with open(os.path.join(hermes_home, "config.yaml")) as f:
            raw = yaml.safe_load(f) or {}
        return raw.get("jitsi", {}).get("default_bot", "bob")
    except Exception:
        return "bob"


def _voice_speaker_map(voice):
    """Return the speaker_id_map dict (name -> id) for a voice, or {} if single."""
    import json as _json
    cfg_path = os.path.join(VOICES_DIR, f"{voice}.onnx.json")
    if not os.path.exists(cfg_path):
        print(f"voice {voice!r} not installed (config missing). Run `set-voice {voice}` first.", file=sys.stderr)
        sys.exit(1)
    with open(cfg_path) as f:
        cfg = _json.load(f)
    return cfg.get("speaker_id_map") or {}


def random_speaker(bot_key=None):
    """Pick a random speaker id from the bot's current voice and set it in config."""
    import random as _random
    import subprocess as _sp
    cfg = load_config(bot_key or _default_bot_key())
    voice = cfg.get("voice") or "en_US-lessac-high"
    sm = _voice_speaker_map(voice)
    n = len(sm)
    if n <= 1:
        print(f"voice {voice!r} is single-speaker ({n} speakers); no random choice possible.")
        print("choose a multi-speaker voice first, e.g.: sip_bot.py set-voice en_US-libritts_r-medium")
        sys.exit(1)
    spk_id = _random.randrange(n)
    spk_name = next((k for k, v in sm.items() if v == spk_id), str(spk_id))
    target = f"jitsi.bots.{bot_key or _default_bot_key()}.speaker"
    r = _sp.run(["hermes", "config", "set", target, str(spk_id), "--force"],
                capture_output=True, text=True)
    if r.returncode != 0:
        print("config set failed", file=sys.stderr)
        sys.exit(1)
    print(f"voice {voice!r}: {n} speakers")
    print(f"random speaker: id={spk_id} name={spk_name!r}")
    print(f"set {target} = {spk_id}")


def set_speaker(speaker_id, bot_key=None):
    """Set an explicit speaker id (0..n-1) for the bot's current voice."""
    import subprocess as _sp
    cfg = load_config(bot_key or _default_bot_key())
    voice = cfg.get("voice") or "en_US-lessac-high"
    sm = _voice_speaker_map(voice)
    n = len(sm)
    try:
        sid = int(speaker_id)
    except ValueError:
        print(f"invalid speaker id {speaker_id!r}; must be an integer", file=sys.stderr)
        sys.exit(2)
    if n <= 1:
        print(f"voice {voice!r} is single-speaker; no speaker selection.", file=sys.stderr)
        sys.exit(1)
    if not (0 <= sid < n):
        print(f"speaker id {sid} out of range for {voice!r} (0..{n-1})", file=sys.stderr)
        sys.exit(1)
    target = f"jitsi.bots.{bot_key or _default_bot_key()}.speaker"
    r = _sp.run(["hermes", "config", "set", target, str(sid), "--force"],
                capture_output=True, text=True)
    if r.returncode != 0:
        print("config set failed", file=sys.stderr)
        sys.exit(1)
    spk_name = next((k for k, v in sm.items() if v == sid), str(sid))
    print(f"set {target} = {sid} (name={spk_name!r})")


def make_call_play(cfg, room, wav):
    """Same as make_call, but once answered, plays a WAV into the call's RTP."""
    ep = pj.Endpoint()
    ep.libCreate()
    ep.libInit(make_ep_cfg(cfg))
    set_null_audio(ep)
    set_codec_priority(ep)

    tc = make_transport_cfg(cfg)
    ep.transportCreate(pj.PJSIP_TRANSPORT_UDP, tc)
    ep.libStart()

    acc = BotAccount(cfg)
    acc.create(build_account_cfg(cfg))

    deadline = time.time() + 15
    while time.time() < deadline:
        ep.libHandleEvents(50)
        if acc.reg_ok:
            break
    if not acc.reg_ok:
        print("FATAL: registration did not reach 200 OK", file=sys.stderr)
        destroy(ep, acc)
        sys.exit(1)
    print(f"registered as bot@{cfg['server']}")

    global ACTIVE_CALL
    call = BotCall(acc, room)
    ACTIVE_CALL = call
    prm = pj.CallOpParam()
    hdr = pj.SipHeader()
    hdr.hName = "X-Room-Name"
    hdr.hValue = room
    prm.txOption.headers.push_back(hdr)

    print(f"dialing jigasi for room '{room}' ...")
    uri = f"sip:jigasi@{cfg['server']}"
    try:
        call.makeCall(uri, prm)
    except pj.Error as e:
        print(f"FATAL makeCall error: {e}", file=sys.stderr)
        destroy(ep, acc, call)
        sys.exit(1)

    # progress until answered
    deadline = time.time() + 30
    while time.time() < deadline and not call.answered:
        ep.libHandleEvents(50)
    if not call.answered:
        print(f"call not answered (lastStatus={_last_status(call)})", file=sys.stderr)
        destroy(ep, acc, call)
        sys.exit(1)
    print(f"CALL ANSWERED: room={room}")

    # give jigasi a moment to finish attaching its media, then play the WAV
    time.sleep(1.5)
    dur = wav_duration(wav)
    print(f"playing '{wav}' ({dur:.2f}s) into the call ...")
    player = pj.AudioMediaPlayer()
    player.createPlayer(wav)
    call_media = call.getAudioMedia(-1)
    player.startTransmit(call_media)
    end = time.time() + dur + 1.0
    while time.time() < end:
        ep.libHandleEvents(50)

    player.stopTransmit(call_media)
    time.sleep(0.4)
    if call.answered:
        call.hangup(pj.CallOpParam())
        time.sleep(0.3)

    destroy(ep, acc, call, player)
    return True


def make_call_converse(cfg, room, name, max_secs):
    """Continuous named listener.

    Dial in, stay in the room, and only speak when addressed by `name`.
    Records rolling audio chunks into a scratch dir; a persistent brain process
    transcribes each, checks for the name, and emits a reply WAV when addressed.
    """
    import pathlib
    import shutil
    import signal

    global STOP_REQUESTED
    STOP_REQUESTED = False
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    if not acquire_lock():
        print("FATAL: another bot (sip_bot.py) is already running/joining.", file=sys.stderr)
        print("       /tmp/jitsi_sip_bot.lock is held. Wait for it to exit, or clear with:", file=sys.stderr)
        print("       fuser -k /tmp/jitsi_sip_bot.lock", file=sys.stderr)
        sys.exit(1)

    ep = pj.Endpoint()
    ep.libCreate()
    ep.libInit(make_ep_cfg(cfg))
    set_null_audio(ep)
    set_codec_priority(ep)

    tc = make_transport_cfg(cfg)
    ep.transportCreate(pj.PJSIP_TRANSPORT_UDP, tc)
    ep.libStart()

    acc = BotAccount(cfg)
    acc.create(build_account_cfg(cfg))

    deadline = time.time() + 15
    while time.time() < deadline:
        ep.libHandleEvents(50)
        if acc.reg_ok:
            break
    if not acc.reg_ok:
        print("FATAL: registration did not reach 200 OK", file=sys.stderr)
        destroy(ep, acc)
        sys.exit(1)
    print(f"registered as bot@{cfg['server']}")

    global ACTIVE_CALL
    call = BotCall(acc, room)
    ACTIVE_CALL = call
    prm = pj.CallOpParam()
    hdr = pj.SipHeader()
    hdr.hName = "X-Room-Name"
    hdr.hValue = room
    prm.txOption.headers.push_back(hdr)

    _prejoin_snapshot(room, cfg, None)

    print(f"dialing jigasi for room '{room}' ...")
    uri = f"sip:jigasi@{cfg['server']}"
    try:
        call.makeCall(uri, prm)
    except pj.Error as e:
        print(f"FATAL makeCall error: {e}", file=sys.stderr)
        destroy(ep, acc, call)
        sys.exit(1)

    deadline = time.time() + 30
    while time.time() < deadline and not call.answered:
        ep.libHandleEvents(50)
    if not call.answered:
        print(f"call not answered (lastStatus={_last_status(call)})", file=sys.stderr)
        destroy(ep, acc, call)
        sys.exit(1)
    print(f"CALL ANSWERED: room={room}")

    call_media = call.getAudioMedia(-1)

    # clean scratch dir + start the persistent brain listener
    workdir = pathlib.Path("/tmp/jitsi_bot_work")
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    # write persona.json so the brain uses the bot's configured identity/voice/model
    persona = {}
    if cfg.get("system_prompt"):
        persona["system_prompt"] = cfg["system_prompt"]
    if cfg.get("voice"):
        persona["voice"] = cfg["voice"]
    if cfg.get("model"):
        persona["model"] = cfg["model"]
    if cfg.get("speaker") is not None:
        persona["speaker"] = cfg["speaker"]
    if cfg.get("wake_mode"):
        persona["wake_mode"] = cfg["wake_mode"]
    for k in ("max_tokens", "cooldown", "reply_prob", "reasoning_effort", "history_turns", "tools"):
        if cfg.get(k) is not None:
            persona[k] = cfg[k]
    if persona:
        import json as _json
        (workdir / "persona.json").write_text(_json.dumps(persona))

    brain_py = os.path.abspath(os.path.join(HERE, "..", "brain", "brain.py"))
    brain_venv_py = os.path.abspath(os.path.join(HERE, "..", "brain", "venv", "bin", "python"))
    # LLM endpoint/key: bot config may point the brain at a hosted provider
    # (jitsi.bots.<key>.llm_url / .llm_key_file) instead of the local vLLM.
    brain_env = dict(os.environ)
    brain_env["BRAIN_SUPERVISED"] = "1"
    if cfg.get("llm_url"):
        brain_env["BRAIN_LLM_URL"] = cfg["llm_url"]
    if cfg.get("llm_key_file"):
        brain_env["BRAIN_LLM_KEY_FILE"] = cfg["llm_key_file"]
    if cfg.get("model"):
        brain_env["BRAIN_LLM_MODEL"] = cfg["model"]
    if cfg.get("wake_mode"):
        brain_env["BRAIN_WAKE_MODE"] = cfg["wake_mode"]
    if cfg.get("whisper_model"):
        brain_env["BRAIN_WHISPER_MODEL"] = cfg["whisper_model"]
    if cfg.get("whisper_threads"):
        brain_env["BRAIN_WHISPER_THREADS"] = str(cfg["whisper_threads"])
    brain_proc = subprocess.Popen(
        [brain_venv_py, brain_py, "listen", name, str(workdir)],
        stdout=open("/tmp/jitsi_brain_listener.log", "w"),
        stderr=subprocess.STDOUT,
        env=brain_env,
    )
    print(f"[brain] persistent listener started (name={name!r}) pid={brain_proc.pid} -> /tmp/jitsi_brain_listener.log")

    # ready cue
    cue = os.path.join(HERE, "cue_listen.wav")
    cue_player = None
    if os.path.exists(cue):
        print("[ears] playing ready cue ...")
        cue_player = pj.AudioMediaPlayer()
        cue_player.createPlayer(cue, pj.PJMEDIA_FILE_NO_LOOP)
        cue_player.startTransmit(call_media)
        cend = time.time() + wav_duration(cue) + 0.4
        while time.time() < cend and not STOP_REQUESTED:
            ep.libHandleEvents(50)
        cue_player.stopTransmit(call_media)
        time.sleep(0.2)

    # Chunk length is the hard floor on reply latency: the brain only sees a
    # finished chunk, so a reply can never begin sooner than one chunk after
    # the speaker stopped. Tunable per bot via jitsi.bots.<key>.chunk_secs.
    CHUNK = float(cfg.get("chunk_secs") or 6.0)

    # Presence watcher: announce humans joining/leaving the room. Disabled unless
    # the bot config enables it (jitsi.bots.<key>.presence_enabled).
    presence_q = queue.Queue()
    presence_stop = threading.Event()
    presence_thread = None
    if cfg.get("presence_enabled"):
        presence_thread = threading.Thread(
            target=_presence_watcher,
            args=(cfg.get("presence_ssh") or "chrismok@100.83.185.118",
                  room,
                  cfg.get("jicofo_container") or "jitsi-migrate-11248-jicofo-1",
                  float(cfg.get("presence_poll_secs") or 15),
                  presence_q,
                  presence_stop),
            daemon=True,
        )
        presence_thread.start()
        print(f"[presence] watching {room} every {cfg.get('presence_poll_secs') or 15}s")
    ann_idx = 0

    def record_chunk(i):
        """Record one chunk to seg_NNNN.wav and drop a `.done` marker.

        The brain only transcribes a `seg_*.wav` once its `.done` marker exists —
        otherwise it sees the chunk the instant recording starts, transcribes
        near-silence, and never re-reads it. (A `.part` rename does NOT work:
        pjsua2's createRecorder infers the format from the extension and
        `.wav.part` -> PJ_ENOTSUP.)
        """
        path = str(workdir / f"seg_{i:04d}.wav")
        rec = pj.AudioMediaRecorder()
        rec.createRecorder(path)
        call_media.startTransmit(rec)
        end = time.time() + CHUNK
        while time.time() < end and call.answered and not STOP_REQUESTED:
            ep.libHandleEvents(50)
        try:
            rec.stopTransmit(call_media)
        except pj.Error:
            pass  # far end already hung up: the media port is gone
        for _ in range(10):
            ep.libHandleEvents(50)  # flush WAV header
        del rec
        open(path + ".done", "w").close()
        return path

    printed_reply = set()
    start = time.time()
    i = 0
    try:
        while call.answered and (time.time() - start) < max_secs and not STOP_REQUESTED:
            record_chunk(i)
            i += 1

            # join/leave announcements first (short, time-sensitive)
            while not presence_q.empty():
                kind, who = presence_q.get()
                ann_idx += 1
                tmpl = cfg.get("announce_join") if kind == "join" else cfg.get("announce_leave")
                if not tmpl:
                    continue
                text = str(tmpl).replace("{name}", who)
                print(f"[presence] {kind}: {who} -> {text!r}")
                wav = _speak_text(cfg, text, workdir, ann_idx)
                if wav:
                    _play_wav(ep, call_media, wav)

            # Speak ONLY the newest finished reply, then mark all current ones
            # spoken — otherwise a burst of same-name chunks stacks into a
            # backlog that all plays out at once at the end.
            # BUG (fixed): this used to mark EVERY reply as spoken after each
            # playback pass, including ones that landed while the mouth was still
            # talking. When replies arrive faster than they are spoken (2-4 s of
            # generation vs 10 s of speech) the queue silently drains and the bot
            # goes quiet forever. Track only what was actually played, and drop a
            # backlog older than ~25 s instead of speaking stale lines.
            replies = sorted(workdir.glob("seg_*.reply.wav"))
            pending = [r for r in replies if r.name not in printed_reply]
            if pending:
                newest = pending[-1]
                if True:
                    time.sleep(0.2)
                    if newest.stat().st_size > 0:
                        dur = wav_duration(str(newest))
                        seg = newest.with_name(newest.name.replace(".reply.wav", ".wav"))
                        lag_ms = int((time.time() - seg.stat().st_mtime) * 1000) if seg.exists() else -1
                        print(f"[mouth] speaking reply {newest.name} ({dur:.2f}s, end_of_speech_to_play={lag_ms}ms) ...")
                        rp = pj.AudioMediaPlayer()
                        # pjmedia's wav player LOOPS unless told otherwise: with
                        # a fixed play window the tail of the file's start was
                        # replayed, which sounds like the bot repeating itself.
                        rp.createPlayer(str(newest), pj.PJMEDIA_FILE_NO_LOOP)
                        rp.startTransmit(call_media)
                        end = time.time() + dur + 0.3
                        while time.time() < end and not STOP_REQUESTED:
                            ep.libHandleEvents(50)
                        try:
                            rp.stopTransmit(call_media)
                        except pj.Error:
                            pass
                        del rp
                        time.sleep(0.3)
                for rw in pending:
                    printed_reply.add(rw.name)
    finally:
        presence_stop.set()
        print("[brain] stopping listener ...")
        try:
            brain_proc.terminate()
            brain_proc.wait(timeout=5)
        except Exception:
            brain_proc.kill()

    if call.answered:
        call.hangup(pj.CallOpParam())
        time.sleep(0.3)

    teardown_objs = [acc, call]
    if cue_player is not None:
        teardown_objs.append(cue_player)
    destroy(ep, *teardown_objs)
    release_lock()
    return True



# --- voice corpus recorder ---------------------------------------------------

# --- resumable voice dataset -------------------------------------------------
DATASET_ROOT = os.path.expanduser("~/jitsi-corpus")


def _dataset_paths():
    root = pathlib.Path(DATASET_ROOT)
    wavs = root / "wavs"
    wavs.mkdir(parents=True, exist_ok=True)
    return root, wavs, root / "metadata.csv", root / "sessions.jsonl"


def _migrate_legacy(root):
    """Fold old per-date sessions (root/<date>/wavs + metadata.csv) into the flat
    layout so the dataset is one continuous, resumable set."""
    import shutil
    moved = 0
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name in ("wavs",):
            continue
        wdir, meta = d / "wavs", d / "metadata.csv"
        if not wdir.is_dir():
            continue
        for w in wdir.glob("*.wav"):
            target = root / "wavs" / w.name
            if not target.exists():
                shutil.move(str(w), str(target))
                moved += 1
        if meta.exists():
            with open(root / "metadata.csv", "a") as out:
                for ln in meta.read_text().splitlines():
                    if "|" in ln:
                        out.write(ln + "\n")
        shutil.rmtree(d, ignore_errors=True)
    return moved



def _refuse_if_another_corpus_running():
    """Two concurrent corpus runs record every prompt twice and append duplicate
    metadata rows (seen 2026-11-23: 383 rows for 185 files)."""
    import subprocess as _sp
    out = _sp.run(["pgrep", "-af", "sip_bot.py corpus"], capture_output=True, text=True).stdout
    mine = {os.getpid(), os.getppid()}
    others = []
    for ln in out.splitlines():
        pid_s, _, args = ln.partition(" ")
        if not pid_s.isdigit() or "pgrep" in args:
            continue
        if int(pid_s) in mine:
            continue
        others.append(ln)
    if others:
        print("[corpus] another corpus run is already active:", file=sys.stderr)
        for ln in others:
            print("   " + ln[:120], file=sys.stderr)
        sys.exit(2)

def corpus_status():
    root, wavs, meta, sessions = _dataset_paths()
    moved = _migrate_legacy(root)
    if moved:
        print(f"migrated      {moved} wavs from date-scoped sessions")
    rows = []
    if meta.exists():
        rows = [l for l in meta.read_text().splitlines() if "|" in l]
    import wave
    total = 0.0
    per_prompt = {}
    missing = []
    for ln in rows:
        name, text = ln.split("|", 1)
        w = wavs / name
        if not w.exists():
            continue
        try:
            import wave as _w
            with _w.open(str(w)) as f:
                total += f.getnframes() / f.getframerate()
        except Exception:
            continue
        per_prompt[text] = per_prompt.get(text, 0) + 1
    prompts_file = os.path.join(HERE, "corpus_prompts.txt")
    all_prompts = [l.strip() for l in open(prompts_file) if l.strip()]
    missing = [p for p in all_prompts if p not in per_prompt]
    print(f"dataset       {root}")
    print(f"takes         {len(rows)}")
    print(f"audio         {total/60:.1f} min ({total:.0f}s)")
    print(f"prompts done  {len(per_prompt)}/{len(all_prompts)}")
    print(f"missing       {len(missing)}")
    if sessions.exists():
        runs = [l for l in sessions.read_text().splitlines() if l.strip()]
        print(f"sessions      {len(runs)}")
        for ln in runs[-3:]:
            print("  " + ln[:120])
    if missing:
        print("next missing:")
        for p in missing[:5]:
            print("  - " + p)
    return 0


def corpus_export(dest=None):
    """Write a training-ready copy: wavs + LJSpeech metadata + a README."""
    import shutil
    root, wavs, meta, sessions = _dataset_paths()
    _migrate_legacy(root)
    out = pathlib.Path(dest) if dest else root / "export"
    (out / "wavs").mkdir(parents=True, exist_ok=True)
    rows = [l for l in meta.read_text().splitlines() if "|" in l] if meta.exists() else []
    kept = 0
    with open(out / "metadata.csv", "w") as fh:
        for ln in rows:
            name, text = ln.split("|", 1)
            src = wavs / name
            if not src.exists():
                continue
            shutil.copy2(src, out / "wavs" / name)
            fh.write(f"{name}|{text}\n")
            kept += 1
    (out / "README.txt").write_text(
        "Piper/VITS training set produced by sip_bot.py corpus-export.\n"
        f"takes: {kept}\nlayout: LJSpeech-ish (metadata.csv uses <file>|<text>)\n"
        "train with the piper-voice-training skill.\n")
    print(f"exported {kept} takes -> {out}")
    return 0


def _trim_and_write(raw, out, target_rate=22050, rms_floor=0.008):
    """Trim silence, downsample to the training rate, write 16-bit mono.

    Returns (seconds, rms) of the trimmed audio so the caller can reject empty
    takes (a prompt read too quietly produces a useless training row).
    """
    import wave
    import numpy as np
    with wave.open(str(raw), "rb") as w:
        sr, ch = w.getframerate(), w.getnchannels()
        pcm = w.readframes(w.getnframes())
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if not len(a):
        return 0.0, 0.0
    rms = float(np.sqrt(np.mean(np.square(a / 32768.0))))
    idx = np.where(np.abs(a) > 0.01 * 32768)[0]
    if not len(idx):
        return 0.0, rms
    pad = int(0.10 * sr)
    lo, hi = max(0, idx[0] - pad), min(len(a), idx[-1] + pad)
    a = a[lo:hi]
    if sr != target_rate:
        dur = len(a) / sr
        x_old = np.linspace(0, dur, num=len(a), endpoint=False)
        x_new = np.linspace(0, dur, num=int(dur * target_rate), endpoint=False)
        a = np.interp(x_new, x_old, a)
    out_np = np.clip(a, -32768, 32767).astype(np.int16)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(target_rate)
        w.writeframes(out_np.tobytes())
    return len(out_np) / target_rate, rms


def make_call_corpus(cfg, room, count=None, prompt_voice="am_adam"):
    """Record a training corpus in the room: the bot speaks a prompt, the human
    repeats it, and each take is saved as its own aligned wav.

    Layout (LJSpeech-ish):
        ~/jitsi-corpus/<date>/wavs/corpus_0001.wav
        ~/jitsi-corpus/<date>/metadata.csv          -> wav_basename|transcript
    """
    import datetime
    import pathlib
    import wave as _wave

    ep = pj.Endpoint(); ep.libCreate(); ep.libInit(make_ep_cfg(cfg))
    set_null_audio(ep); set_codec_priority(ep)
    ep.transportCreate(pj.PJSIP_TRANSPORT_UDP, make_transport_cfg(cfg))
    ep.libStart()
    acc = BotAccount(cfg); acc.create(build_account_cfg(cfg))
    deadline = time.time() + 15
    while time.time() < deadline and not acc.reg_ok:
        ep.libHandleEvents(50)
    if not acc.reg_ok:
        print("FATAL: registration failed", file=sys.stderr); destroy(ep, acc); return 1

    global ACTIVE_CALL
    call = BotCall(acc, room); ACTIVE_CALL = call
    prm = pj.CallOpParam()
    hdr = pj.SipHeader(); hdr.hName = "X-Room-Name"; hdr.hValue = room
    prm.txOption.headers.push_back(hdr)
    call.makeCall(f"sip:jigasi@{cfg['server']}", prm)
    deadline = time.time() + 30
    while time.time() < deadline and not call.answered:
        ep.libHandleEvents(50)
    if not call.answered:
        print("FATAL: call not answered (is the room open?)", file=sys.stderr)
        destroy(ep, acc, call); return 1
    call_media = call.getAudioMedia(-1)

    _refuse_if_another_corpus_running()
    root, wavs_dir, meta, sessions = _dataset_paths()
    _migrate_legacy(root)
    # one continuous dataset: every run appends, nothing is date-scoped
    with open(sessions, "a") as fh:
        fh.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} start "
                 f"room={room} prompts={count or 'all'}\n")
    prompts_file = os.path.join(HERE, "corpus_prompts.txt")
    with open(prompts_file) as fh:
        prompts = [l.strip() for l in fh if l.strip()]
    if count:
        prompts = prompts[:count]

    workdir = pathlib.Path("/tmp/jitsi_corpus_work"); workdir.mkdir(parents=True, exist_ok=True)
    brain_py = os.path.abspath(os.path.join(HERE, "..", "brain", "brain.py"))
    brain_venv_py = os.path.abspath(os.path.join(HERE, "..", "brain", "venv", "bin", "python"))
    env = dict(os.environ)
    if cfg.get("llm_url"): env["BRAIN_LLM_URL"] = cfg["llm_url"]
    env["BRAIN_VOICE"] = prompt_voice

    # resume: skip prompts already captured (a 40-minute sitting rarely happens
    # in one go; re-running must not re-record or overwrite good takes)
    done = set()
    if meta.exists():
        for ln in meta.read_text().splitlines():
            if "|" in ln:
                done.add(ln.split("|", 1)[1].strip())
    prompts = [p for p in prompts if p not in done]
    print(f"[corpus] {len(prompts)} prompts remaining -> {root} (already done: {len(done)})", flush=True)
    try:
        for i, line in enumerate(prompts, 1):
            if STOP_REQUESTED:
                break
            try:
                pw = workdir / f"prompt_{i:03d}.wav"
                subprocess.run([brain_venv_py, brain_py, "reply", str(pw), line],
                               capture_output=True, text=True, timeout=180, env=env)
                if not pw.exists():
                    print(f"[corpus] prompt synth failed for #{i}", file=sys.stderr, flush=True)
                    continue
                _play_wav(ep, call_media, str(pw))
                time.sleep(0.35)

                raw = workdir / f"raw_{i:03d}.wav"
                rec = pj.AudioMediaRecorder(); rec.createRecorder(str(raw))
                call_media.startTransmit(rec)
                end = time.time() + 5.5
                while time.time() < end and not STOP_REQUESTED and call.answered:
                    ep.libHandleEvents(50)
                dropped = not call.answered
                try:
                    rec.stopTransmit(call_media)
                except pj.Error:
                    pass
                # pjmedia writes the WAV header when the recorder is destroyed;
                # deleting too early leaves a headerless file ("not a WAVE file").
                for _ in range(20):
                    ep.libHandleEvents(20)
                del rec
                for _ in range(40):
                    ep.libHandleEvents(20)
                    try:
                        import wave as _w
                        with _w.open(str(raw), "rb") as _f:
                            if _f.getnframes() > 0:
                                break
                    except Exception:
                        time.sleep(0.05)
                if dropped:
                    print("[corpus] call dropped (room ended or you left) — stopping", flush=True)
                    break

                next_id = 1 + max([int(x.stem.split("_")[1]) for x in wavs_dir.glob("corpus_*.wav")] or [0])
                name = f"corpus_{next_id:04d}.wav"
                secs, rms = _trim_and_write(raw, wavs_dir / name)
                if secs < 0.4 or rms < 0.008:
                    print(f"[corpus] {i}/{len(prompts)} NO SPEECH (rms={rms:.4f})", flush=True)
                    continue
                with open(meta, "a") as fh:
                    fh.write(f"{name}|{line}\n")
                print(f"[corpus] {i}/{len(prompts)} ok {secs:.2f}s rms={rms:.3f} :: {line[:48]}", flush=True)
            except Exception:
                import traceback
                print(f"[corpus] take {i} failed:", file=sys.stderr, flush=True)
                traceback.print_exc()
                continue
    finally:
        if call.answered:
            try: call.hangup(pj.CallOpParam())
            except Exception: pass
            time.sleep(0.3)
        destroy(ep, acc, call)
        release_lock()
    with open(sessions, "a") as fh:
        fh.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} end "
                 f"takes_total={len(list(wavs_dir.glob('*.wav')))}\n")
    print(f"[corpus] done -> {root} ({len(list(wavs_dir.glob('*.wav')))} wavs)")
    return 0


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    cmd = sys.argv[1]
    cfg = load_config()

    if cmd == "register":
        room = "probe"
        ep = pj.Endpoint()
        ep.libCreate()
        ep.libInit(make_ep_cfg(cfg))
        tc = make_transport_cfg(cfg)
        ep.transportCreate(pj.PJSIP_TRANSPORT_UDP, tc)
        ep.libStart()
        acc = BotAccount(cfg)
        acc.create(build_account_cfg(cfg))
        deadline = time.time() + 15
        while time.time() < deadline:
            ep.libHandleEvents(50)
            if acc.reg_ok:
                print("REGISTER 200 OK")
                break
        ok = acc.reg_ok
        destroy(ep, acc)
        sys.exit(0 if ok else 1)

    elif cmd == "dial":
        room = sys.argv[2]
        make_call(cfg, room, hold_secs=0)

    elif cmd == "call":
        room = sys.argv[2]
        hold = int(sys.argv[3]) if len(sys.argv) > 3 else 10
        make_call(cfg, room, hold_secs=hold)

    elif cmd == "play":
        room = sys.argv[2]
        wav = sys.argv[3]
        make_call_play(cfg, room, wav)

    elif cmd == "converse":
        # bot key = argv[3] selects the persona block in jitsi.bots.<key> and
        # doubles as the default wake name; room defaults to config if unset.
        bot_key = sys.argv[3] if len(sys.argv) > 3 else None
        cfg = load_config(bot_key)
        name = cfg.get("name") or bot_key or "BobDobbs"
        room = sys.argv[2] if len(sys.argv) > 2 else cfg.get("room")
        if not room:
            print("FATAL: no room supplied and none in config (jitsi.bots.<key>.room)", file=sys.stderr)
            sys.exit(2)
        maxsecs = int(sys.argv[4]) if len(sys.argv) > 4 else 180
        make_call_converse(cfg, room, name, maxsecs)

    elif cmd == "corpus":
        room = sys.argv[2]
        count = int(sys.argv[3]) if len(sys.argv) > 3 else None
        if not acquire_lock():
            print("FATAL: another bot is running/joining.", file=sys.stderr)
            sys.exit(1)
        sys.exit(make_call_corpus(load_config(), room, count) or 0)

    elif cmd == "corpus-status":
        sys.exit(corpus_status())

    elif cmd == "corpus-export":
        sys.exit(corpus_export(sys.argv[2] if len(sys.argv) > 2 else None))

    elif cmd == "voices":
        list_voices()

    elif cmd == "set-voice":
        voice = sys.argv[2] if len(sys.argv) > 2 else None
        bot_key = sys.argv[3] if len(sys.argv) > 3 else None
        if not voice:
            print("usage: sip_bot.py set-voice <voice_name> [bot_key]", file=sys.stderr)
            sys.exit(2)
        set_voice(voice, bot_key)

    elif cmd == "random-speaker":
        bot_key = sys.argv[2] if len(sys.argv) > 2 else None
        random_speaker(bot_key)

    elif cmd == "set-speaker":
        speaker_id = sys.argv[2] if len(sys.argv) > 2 else None
        bot_key = sys.argv[3] if len(sys.argv) > 3 else None
        if speaker_id is None:
            print("usage: sip_bot.py set-speaker <id> [bot_key]", file=sys.stderr)
            sys.exit(2)
        set_speaker(speaker_id, bot_key)

    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
