#!/usr/bin/env python3
"""Offline check: does the Jingle session-accept carry ICE candidates?

No network, no room, no credentials. Builds an SDP shaped like the answer a WebRTC library
produces for a bridge offer, then asserts the generated accept carries one <candidate/> per SDP
candidate and that transport-info still builds.

    ./venv/bin/python accept-candidate-check.py [module_dir]

module_dir defaults to a jitsi_rtc.py on PYTHONPATH; pass the directory containing the native
client module (the one exposing JitsiRTC with _accept_xml / _transport_info_xml).
"""
import sys

mod_dir = sys.argv[1] if len(sys.argv) > 1 else "."
sys.path.insert(0, mod_dir)
import jitsi_rtc  # noqa: E402

SDP = "\r\n".join([
    "v=0",
    "o=- 1234567890 2 IN IP4 127.0.0.1",
    "s=-",
    "t=0 0",
    "a=group:BUNDLE 0 1",
    "m=audio 9 UDP/TLS/RTP/SAVPF 111",
    "c=IN IP4 0.0.0.0",
    "a=rtcp-mux",
    "a=ice-ufrag:abcdefgh",
    "a=ice-pwd:0123456789abcdef0123456789",
    "a=fingerprint:sha-256 AA:BB:CC:DD",
    "a=setup:actpass",
    "a=mid:0",
    "a=rtpmap:111 opus/48000/2",
    "a=candidate:1 1 udp 2122260223 100.64.0.10 51234 typ host generation 0",
    "a=candidate:2 1 udp 1686052607 100.64.0.10 51234 typ srflx raddr 0.0.0.0 rport 0 generation 0",
    "m=video 9 UDP/TLS/RTP/SAVPF 100",
    "c=IN IP4 0.0.0.0",
    "a=rtcp-mux",
    "a=ice-ufrag:abcdefgh",
    "a=ice-pwd:0123456789abcdef0123456789",
    "a=fingerprint:sha-256 AA:BB:CC:DD",
    "a=mid:1",
    "a=rtpmap:100 VP8/90000",
    "a=candidate:1 1 udp 2122260223 100.64.0.10 51234 typ host generation 0",
    "", "",
])


class Probe(jitsi_rtc.JitsiRTC):
    def __init__(self, **kw):
        super().__init__("probe", "probe", log=lambda *a: None, **kw)


def main() -> int:
    rtc = Probe()
    rtc.sid = "testsid"
    accept = rtc._accept_xml(SDP)
    n_cand = accept.count("<candidate ")
    ti = rtc._transport_info_xml(SDP)
    ti_cand = ti.count("<candidate ") if ti else 0

    print(f"accept bytes   : {len(accept)}")
    print(f"candidates     : {n_cand} (expect 3: 2 audio + 1 video)")
    print(f"ufrag present  : {'ufrag=\"abcdefgh\"' in accept}")
    print(f"fingerprint    : {'AA:BB:CC:DD' in accept}")
    print(f"transport-info : {'built' if ti else 'None'} candidates={ti_cand} (expect 2, audio only)")

    ok = n_cand == 3 and 'ufrag="abcdefgh"' in accept and "AA:BB:CC:DD" in accept and ti_cand == 2
    print("RESULT:", "PASS" if ok else "FAIL")
    if not ok:
        print("If candidates are 0, the accept is sending ufrag/pwd/fingerprint without")
        print("candidates: the bridge starts ICE checks on receipt and the pair fails.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
