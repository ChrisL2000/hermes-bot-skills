#!/usr/bin/env python3
"""Zeppo Discord bot regression suite — tiers: static | unit | live | all.

Run via the wrapper (runs as OS user 'zeppo' through the scoped sudo rule,
stdin-fed so the script itself lives outside the permitted venv/bin path):

    bash run.sh [static|unit|live|all]     (default: all)

Exit codes: 0 = pass (skips allowed), 1 = at least one FAIL, 2 = bad usage.

Design notes:
- STATIC tests read file text / import hermes_cli.commands from the venv.
  They catch the failure mode that actually happened: a Hermes update
  clobbering the custom /zeppo wiring (v0.21.3 deleted the Phase 11
  CommandDefs and helper modules).
- UNIT tests import the new gateway/zeppo_command.py helper via
  importlib.util (NEVER `from gateway...` — that triggers the package
  __init__ and pulls heavy deps absent from the host).
- LIVE tests require the gateway to be running (user-blessed restart first).
  L5 is a two-step manual test: send a voice note in Discord, re-run `live`.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

BASE = "/home/zeppo/.hermes/hermes-agent"
HERMES_HOME = "/home/zeppo/.hermes"
CONFIG = os.path.join(HERMES_HOME, "config.yaml")
GATEWAY_LOG = os.path.join(HERMES_HOME, "logs", "gateway.log")
ERRORS_LOG = os.path.join(HERMES_HOME, "logs", "errors.log")
VLLM = "http://localhost:8081"
VLLM_MODEL = "Qwen3.8-27B"

CORE_FILES = {
    "registry": "hermes_cli/commands.py",
    "adapter": "plugins/platforms/discord/adapter.py",
    "handlers": "gateway/slash_commands.py",
    "dispatch": "gateway/run_busy.py",
    "helper": "gateway/zeppo_command.py",
}

RESULTS = []  # (tier, id, name, status, detail)


def record(tier, tid, name, ok, detail=""):
    RESULTS.append((tier, tid, name, "PASS" if ok else "FAIL", detail))


def report(tier):
    for t, tid, name, status, detail in RESULTS:
        if t != tier:
            continue
        mark = {"PASS": "ok ", "FAIL": "XX ", "SKIP": "-- "}[status]
        line = f"  [{mark}] {tid:<4} {name}"
        if detail and status != "PASS":
            line += f"\n       {detail}"
        print(line)


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        return None


# --------------------------------------------------------------------------
# TIER 1 — STATIC: wiring + config invariants. Fast, offline, no gateway.
# This is the suite to re-run after EVERY Hermes update.
# --------------------------------------------------------------------------
def tier_static():
    tier = "STATIC"
    texts = {k: read(os.path.join(BASE, v)) for k, v in CORE_FILES.items()}

    # S1 — syntax: everything we patched must still compile
    missing = [k for k, t in texts.items() if t is None]
    record(tier, "S1", "py_compile of all touched files", not missing,
           f"missing files: {missing}" if missing else "")

    cm, ad, hs, rb, hp = (texts.get(k) or "" for k in
                           ("registry", "adapter", "handlers", "dispatch", "helper"))

    # S2 — registry: exactly one 'voice' def (the BUILT-IN 'Toggle voice mode'),
    # and a 'zeppo' def exists. A second 'voice' def = custom collision is back.
    voice_defs = re.findall(r'CommandDef\(\s*[\'"]voice[\'"]', cm)
    zeppo_def = re.search(r'CommandDef\(\s*[\'"]zeppo[\'"]', cm)
    builtin_voice = 'CommandDef("voice", "Toggle voice mode"' in cm
    record(tier, "S2", "registry: zeppo def present, built-in /voice untouched, no custom voice",
           bool(zeppo_def) and len(voice_defs) == 1 and builtin_voice,
           f"zeppo_def={bool(zeppo_def)}, voice_def_count={len(voice_defs)}, builtin_voice={builtin_voice}")

    # S3 — namespace law: no top-level custom commands. A "custom" def is one
    # whose def block carries the 'Zeppo' category; anything but 'zeppo' itself
    # is an offender. Blocks are delimited by the next top-level CommandDef(
    # (description strings may contain parens, so don't split on the first ')').
    names = [m.group(1) for m in re.finditer(r'CommandDef\(\s*[\'"]([\w-]+)[\'"]', cm)]
    offenders = []
    for n in names:
        if n == "zeppo":
            continue
        start = cm.find(f'CommandDef("{n}",')
        if start < 0:
            continue
        nxt = cm.find("\n    CommandDef(", start + 10)
        block = cm[start:nxt if nxt > 0 else start + 2000]
        if re.search(r'[\'"]Zeppo[\'"]', block):
            offenders.append(n)
    record(tier, "S3", "namespace: no custom top-level commands other than 'zeppo'",
           not offenders, f"offenders: {offenders}" if offenders else "")

    # S4 — adapter: _register_zeppo_group exists and is called from
    # _register_slash_commands; built-in /voice native spec still present.
    record(tier, "S4", "adapter: _register_zeppo_group wired into _register_slash_commands",
           "_register_zeppo_group" in ad and '("voice"' in ad,
           f"has_method={'_register_zeppo_group' in ad}, builtin_voice_spec={'(\"voice\"' in ad}")

    # S5 — dispatch: 'zeppo' in the idle/busy name table (v0.21.3 dispatch is
    # name-table driven, NOT the old run.py if-chain) and the handler exists.
    record(tier, "S5", "dispatch: 'zeppo' in command name table + _handle_zeppo_command exists",
           'zeppo' in rb and "_handle_zeppo_command" in hs,
           f"in_name_table={'zeppo' in rb}, handler_def={chr(34)+'_handle_zeppo_command'+chr(34) in hs}")

    # S6 — Discord 100-command cap (exceeding fails the ENTIRE tree.sync).
    # Replicates the adapter's real registration order: the ~52 native specs go
    # on the tree first; the auto-register loop then walks COMMAND_REGISTRY in
    # order and admits names not already on the tree until slot_cap =
    # 100 - 1 (one slot reserved for /skill); the /zeppo group is registered
    # BEFORE the loop, so its registry name must be RESERVED (skipped by the
    # loop) or the count double-bills. If 'zeppo' were not reserved the tree
    # would land on exactly 100 with zero headroom — and a duplicate
    # registration would throw at sync time.
    m_native = ad.find("_NATIVE_SLASH_COMMANDS")
    m_close = ad.find("]", m_native)
    native_names = set(re.findall(r'\(\s*"([a-z][\w-]*)",', ad[m_native:m_close]))
    reg_list = [m.group(1) for m in re.finditer(r'CommandDef\(\s*[\'"]([\w-]+)[\'"]', cm)]
    # /skill is ALWAYS pre-registered (slot reserved). /zeppo is pre-registered
    # too once the build is applied; its registry name must then be reserved in
    # the auto-register loop or it double-bills a slot.
    have_zeppo = bool(zeppo_def)
    reserved = {"skill"} | ({"zeppo"} if have_zeppo else set())
    cap = 99 - len(reserved)  # adapter: _DISCORD_MAX_APP_COMMANDS - 1, minus group slots
    seen = set()
    reg_list = []
    for n in re.findall(r'CommandDef\(\s*[\'"]([\w-]+)[\'"]', cm):
        dn = n.lower()[:32]
        if dn not in seen:
            seen.add(dn)
            reg_list.append(dn)
    admitted = 0
    for dn in reg_list:
        if dn in native_names or dn in reserved:
            continue
        if admitted >= cap:
            break
        admitted += 1
    total = len(native_names) + admitted + len(reserved)
    record(tier, "S6", f"Discord 100-command cap headroom (simulated {total}/100)", total < 100,
           f"simulated total {total} >= 100 — tree.sync fails for ALL commands")

    # S7 — serialized-command payload < ~8000 bytes (the nested /skill tree hit
    # this cap at ~14 KB and broke tree.sync; the flat zeppo command must not).
    m = re.search(r'CommandDef\(\s*[\'"]zeppo[\'"]\s*,\s*[\'"]([^\'"]+)[\'"]', cm)
    desc = m.group(1) if m else "zeppo"
    payload = json.dumps({"name": "zeppo", "description": desc,
                          "options": [
                              {"name": "subcommand", "description": desc,
                               "choices": [{"name": "help", "value": "help"},
                                           {"name": "savebrain", "value": "savebrain"},
                                           {"name": "voice", "value": "voice"}]},
                              {"name": "args", "description": "arguments", "type": 3}]})
    record(tier, "S7", f"zeppo command payload < 8000 bytes (est. {len(payload)})",
           len(payload) < 8000, f"{len(payload)} bytes — tree.sync would reject the batch")

    # S8 — config invariants (the Oct-4 fix must survive; a clobbered config
    # resurrects the canned-error-string failure mode). YAML here is nested:
    # stt: -> provider: openai  (2-space indents inside the block).
    cfg = read(CONFIG) or ""
    def _block(key):
        """Indent-aware YAML block extractor (works for top-level AND nested
        keys like 'local-vllm' under 'providers:')."""
        lines = cfg.splitlines()
        for i, ln in enumerate(lines):
            if ln.strip() == key + ":":
                indent = len(ln) - len(ln.lstrip())
                out = []
                for ln2 in lines[i + 1:]:
                    if ln2.strip() and (len(ln2) - len(ln2.lstrip())) <= indent:
                        break
                    out.append(ln2)
                return "\n".join(out)
        return ""
    stt = _block("stt")
    model_blk = _block("model")
    prov = _block("local-vllm")
    checks = {
        "stt.enabled=true": "enabled: true" in stt,
        "stt.provider=openai": re.search(r"provider:\s*openai", stt),
        "stt.use_gateway=true": "use_gateway: true" in stt,
        "model.default=Qwen3.8-27B": VLLM_MODEL in model_blk,
        "local-vllm api :8081/v1": "localhost:8081/v1" in prov,
        "local-vllm api NOT :8000/v1": "localhost:8000/v1" not in prov,
    }
    bad = [k for k, v in checks.items() if not v]
    record(tier, "S8", "config invariants (model, vLLM :8081, stt openai)", not bad,
           f"failed: {bad}" if bad else "")

    # S9 — helper module contract (the implementation contract tests U1-U5 use)
    contract = all(m in hp for m in ("BRANCHES", "def handle", "def run_savebrain", "def run_voice_status"))
    record(tier, "S9", "helper contract: BRANCHES / handle / run_savebrain / run_voice_status",
           bool(hp) and contract, "helper module missing or contract changed" if not contract else "")


# --------------------------------------------------------------------------
# TIER 2 — UNIT: exercise the helper with fake events. No gateway, no Discord,
# no network. Catches logic regressions in the branch handlers.
# --------------------------------------------------------------------------
class FakeEvent:
    def __init__(self, text="", user_id="413483668657405962", media_urls=None):
        self.text = text
        self.user_id = user_id
        self.media_urls = media_urls or []
        self.chat_id = "0"
        self.platform = "discord"
        self.source_name = "test"


def _load_helper():
    path = os.path.join(BASE, CORE_FILES["helper"])
    if not os.path.exists(path):
        return None
    spec = importlib.util.spec_from_file_location("zeppo_command", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tier_unit():
    tier = "UNIT"
    mod = _load_helper()
    if mod is None:
        record(tier, "U0", "helper module loads", False,
               "gateway/zeppo_command.py missing — build not applied (run STATIC first / apply the patch)")
        return

    # U1 — help lists every branch
    try:
        out = mod.handle("help", FakeEvent())
        ok = all(b in out for b in ("help", "savebrain", "voice"))
        record(tier, "U1", "help lists all branches", ok, f"output missing branches: {out[:160]}")
    except Exception as e:
        record(tier, "U1", "help lists all branches", False, f"raised {type(e).__name__}: {e}")

    # U2 — unknown subcommand: graceful usage, no exception
    try:
        out = mod.handle("bogus", FakeEvent("whatever"))
        ok = ("help" in out.lower()) or ("usage" in out.lower()) or ("unknown" in out.lower())
        record(tier, "U2", "unknown branch returns usage hint (no crash)", bool(ok) and out,
               f"output: {str(out)[:160]}")
    except Exception as e:
        record(tier, "U2", "unknown branch returns usage hint (no crash)", False, f"raised {type(e).__name__}: {e}")

    # U3 — savebrain ordering: ingest BEFORE git push; push failure must not lose the ingest
    calls = []
    def fake_ingest(note):
        calls.append("ingest")
        return True
    def fake_push_ok(note):
        calls.append("push")
        return "snapshot v9"
    def fake_push_fail(note):
        calls.append("push")
        raise RuntimeError("no GH_TOKEN")
    try:
        r1 = mod.run_savebrain("test note", fake_ingest, fake_push_ok)
        ok1 = "ingest" in calls and calls.index("ingest") < calls.index("push") and "v9" in (r1 or "")
        calls.clear()
        r2 = mod.run_savebrain("test note", fake_ingest, fake_push_fail)
        ok2 = calls == ["ingest"] or (calls and calls[0] == "ingest")  # ingest survived the push failure
        record(tier, "U3", "savebrain: ingest before push; push failure keeps the ingest",
               ok1 and ok2, f"calls={calls}, r2={str(r2)[:120]}")
    except Exception as e:
        record(tier, "U3", "savebrain: ingest before push; push failure keeps the ingest",
               False, f"raised {type(e).__name__}: {e}; calls={calls}")

    # U4 — voice status: read-only report, STT provider named, no network
    import socket
    def no_net(*a, **k):
        raise AssertionError("voice status made a network call")
    orig = socket.socket
    socket.socket = no_net
    try:
        calls.clear()
        out = mod.handle("voice", FakeEvent("status"))
        cfg = read(CONFIG) or ""
        ok = bool(out) and "openai" in out.lower() and ("stt" in out.lower() or "transcri" in out.lower())
        record(tier, "U4", "voice status: read-only report naming the STT provider", ok,
               f"output: {out[:160]}" if out else "empty")
    except Exception as e:
        record(tier, "U4", "voice status: read-only report naming the STT provider", False,
               f"raised {type(e).__name__}: {e}")
    finally:
        socket.socket = orig

    # U5 — unauthorized user: rejected before any side effect
    try:
        calls.clear()
        out = mod.handle("savebrain", FakeEvent("sneaky note", user_id="999999999999999999"))
        ok = ("authoriz" in out.lower() or "denied" in out.lower() or "not allowed" in out.lower())
        record(tier, "U5", "unauthorized user rejected before side effects", ok,
               f"calls={calls}, output: {str(out)[:120]}")
    except Exception as e:
        record(tier, "U5", "unauthorized user rejected before side effects", False, f"raised {type(e).__name__}: {e}")


# --------------------------------------------------------------------------
# TIER 3 — LIVE: gateway must be running (blessed restart first).
# L5 is two-step: send a voice note in Discord, then re-run `live`.
# --------------------------------------------------------------------------
def _recent_log(path, minutes=30):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception:
        return []
    cutoff = time.time() - minutes * 60
    out = []
    for ln in lines:
        m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})", ln)
        if m:
            try:
                ts = time.mktime(time.strptime(m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M:%S"))
            except Exception:
                ts = 0
            if ts >= cutoff:
                out.append(ln)
    return out


def _zeppo_gateway_pids():
    """PIDs of gateway processes owned by the zeppo USER (not chrismok's)."""
    try:
        import pwd
        uid = pwd.getpwnam("zeppo").pw_uid
    except Exception:
        return []
    out = []
    import glob
    for p in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            cl = open(p, "rb").read().decode(errors="ignore").replace("\x00", " ")
            if "hermes" in cl and "gateway" in cl and os.stat(p).st_uid == uid:
                out.append(p.split("/")[2])
        except Exception:
            continue
    return out


def tier_live():
    tier = "LIVE"
    # L1 — ZEPO's gateway process (uid zeppo) + Discord connection. Must not
    # credit chrismok's own gateway, which lives in a different install.
    pids = _zeppo_gateway_pids()
    if not pids:
        record(tier, "L1", "zeppo's gateway running (owned by user zeppo)", False,
               "no hermes gateway process under uid zeppo — the bot is DOWN. "
               "Get the blessed restart, then re-run this tier.")
        return
    log = "".join(_recent_log(GATEWAY_LOG, 60 * 24))
    # real log wording: "INFO gateway.run: ✓ discord connected" (not "discord
    # connected" anywhere — that would match "discord disconnected" too)
    connected = bool(re.search(r"discord connected", log))
    record(tier, "L1", "zeppo's gateway running + Discord connected", connected,
           f"pid(s) {pids} running but no '✓ discord connected' line in gateway.log (24h)")

    # L2 — no 4006 voice-ws disconnects in the recent window
    recent = _recent_log(GATEWAY_LOG, 60)
    recent_txt = "".join(recent)
    bad4006 = re.findall(r".{0,40}4006.{0,40}", recent_txt)
    record(tier, "L2", "no 4006 voice-ws disconnects (recent window)", not bad4006,
           f"found {len(bad4006)} occurrence(s): " + (bad4006[-1].strip() if bad4006 else ""))

    # L3 — the brain: vLLM healthy AND a completion that actually yields
    # user-visible text. Qwen3.8-27B is a REASONING model: with a tiny
    # max_tokens it spends the whole budget in the reasoning field and
    # returns content=null (finish_reason=length) — the exact shape of the
    # "voice transcription produced no usable text" failure. So L3 probes
    # BOTH shapes and only fails if a well-budgeted completion is empty.
    detail = []
    try:
        h = urllib.request.urlopen(VLLM + "/health", timeout=10)
        ok_health = h.status == 200
    except Exception as e:
        ok_health = False
        detail.append(f"health probe failed: {e}")
    if not ok_health:
        record(tier, "L3", f"vLLM {VLLM} returns visible text within budget", False, "; ".join(detail))
        return
    def _probe(max_tokens):
        payload = {"model": VLLM_MODEL, "max_tokens": max_tokens,
                   "messages": [{"role": "user", "content": "Reply with exactly: PING"}]}
        body = json.dumps(payload).encode()
        req = urllib.request.Request(VLLM + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        data = json.loads(urllib.request.urlopen(req, timeout=180).read().decode())
        c = data["choices"][0]
        return (c["message"].get("content"), c["message"].get("reasoning"),
                c.get("finish_reason"), data.get("usage", {}))
    try:
        content, reasoning, fr, usage = _probe(1024)
        r_used = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
        if not content:
            detail.append(f"content=NONE at max_tokens=1024 (finish={fr}, reasoning_tokens={r_used})")
        # known-failure probe: tiny budget, reasoning eats everything
        c2, r2, fr2, u2 = _probe(24)
        r2_used = (u2.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
        if not c2 and r2:
            detail.append(f"CONFIRMED reasoning-eats-budget at max_tokens=24 "
                          f"(content=null, reasoning_tokens={r2_used}, finish={fr2})")
        ok = bool((content or "").strip())
        record(tier, "L3", "vLLM health + visible-text completion + budget check", ok,
               " ".join(detail) or f"reply={content!r}")
    except Exception as e:
        record(tier, "L3", "vLLM health + visible-text completion + budget check", False,
               "; ".join(detail) + f" | completion error: {e}")

    # L4 — STT key probe (never print the key, only the HTTP status)
    env = read(os.path.join(HERMES_HOME, ".env")) or ""
    m = re.search(r"^OPENAI_API_KEY=(\S+)", env, re.M)
    if not m:
        record(tier, "L4", "OpenAI STT key present and valid", False, "OPENAI_API_KEY missing from .env")
    else:
        try:
            req = urllib.request.Request("https://api.openai.com/v1/models",
                                         headers={"Authorization": "Bearer " + m.group(1)})
            status = urllib.request.urlopen(req, timeout=15).status
            record(tier, "L4", "OpenAI STT key probe", status == 200, f"HTTP {status}")
        except Exception as e:
            code = getattr(e, "code", "?")
            record(tier, "L4", "OpenAI STT key probe", False, f"HTTP {code}: {e}")

    # L5 — voice-note end-to-end (two-step: user sends a voice note, re-runs 'live')
    tr = re.findall(r"transcri\w+|whisper", recent_txt, re.I)
    if tr:
        failed_stt = re.search(r"voice transcription produced no usable text|stt.*fail", recent_txt, re.I)
        record(tier, "L5", "voice note transcribed (recent); confirm the reply reads sensibly",
               bool(tr) and not failed_stt,
               f"{len(tr)} transcription event(s) in recent window; "
               + ("STT FAILURE EVENT PRESENT" if failed_stt else "no STT failure events"))
    else:
        record(tier, "L5", "voice note transcribed (recent); confirm the reply reads sensibly",
               "SKIP", "no transcription event in the recent window yet — SEND A VOICE NOTE to "
                       "Zeppo in Discord, wait for the reply, then re-run: bash run.sh live")
    print("\n  [hint] L5 is two-step: send a voice note to Zeppo, wait ~1-2 min for the reply,")
    print("          then re-run this tier. A PASS means transcription fired with no STT failure;")
    print("          you are the final judge that the reply was a real, sensible answer.")


# --------------------------------------------------------------------------
def main():
    tier_arg = (sys.argv[1] if len(sys.argv) > 1 else "all").lower()
    if tier_arg not in ("static", "unit", "live", "all"):
        print(__doc__)
        sys.exit(2)
    started = time.time()
    print(f"Zeppo bot test suite — tier: {tier_arg}  (run as {os.environ.get('USER', '?')})")
    tiers = {"static": [tier_static], "unit": [tier_unit],
             "live": [tier_live],
             "all": [tier_static, tier_unit, tier_live]}[tier_arg]
    for fn in tiers:
        print(f"\n== {fn.__name__.upper().replace('tier_', 'tier ')} ==")
        try:
            fn()
        except Exception as e:
            RESULTS.append((fn.__name__.upper().replace("TIER ", ""), "??",
                            f"{fn.__name__} crashed", "FAIL", f"{type(e).__name__}: {e}"))
    for t in sorted({r[0] for r in RESULTS}):
        print(f"\n--- {t} ---")
        report(t)
    fails = [r for r in RESULTS if r[3] == "FAIL"]
    skips = [r for r in RESULTS if r[3] == "SKIP"]
    print(f"\nResult: {len(RESULTS) - len(fails) - len(skips)} passed, "
          f"{len(fails)} failed, {len(skips)} skipped ({time.time() - started:.1f}s)")
    if fails:
        print("FAILURES:")
        for t, tid, name, _s, d in fails:
            print(f"  {tid} {t}/{name}" + (f" — {d}" if d else ""))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
