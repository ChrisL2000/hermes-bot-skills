#!/usr/bin/env python3
"""Live media probe for a native Jingle/aiortc Jitsi bot.

Joins a room as a guest, streams a 440 Hz tone outbound, and prints one line per second so a run
is readable without watching it:

    ice state | connection state | inbound RMS | inbound frames | outbound chunks

Usage:
    RTC_CLIENT_PATH=/path/to/client/dir JITSI_CANDIDATE_IP=<bridge-reachable-ip> \
        ./rtc-live-probe.py <room> [seconds]

Requires: aiortc + numpy in the interpreter, and a room that ALREADY EXISTS (a guest cannot
create one where restrict_room_creation is on) with a human in it to confirm audibility —
`out_chunks` climbing does NOT prove anyone can hear it.

Expects a client class with `join(timeout)`, `.pc`, `.track`, `audio_in()` (async generator of
float arrays) and `say(pcm)`. Adjust the import to the client under test.
"""
import asyncio
import math
import os
import struct
import sys

sys.path.insert(0, os.environ.get("RTC_CLIENT_PATH", "."))
import jitsi_rtc  # noqa: E402

STATE = {"rms": 0.0, "peak": 0.0, "chunks": 0, "in_frames": 0}


def tone(frames: int, freq: float = 440.0, rate: int = 48000, amp: float = 0.12) -> bytes:
    return b"".join(
        struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * n / rate)))
        for n in range(frames)
    )


async def main() -> int:
    room = sys.argv[1]
    secs = float(sys.argv[2]) if len(sys.argv) > 2 else 30.0
    if os.environ.get("JITSI_CANDIDATE_IP"):
        print(f"[probe] candidate_ip={os.environ['JITSI_CANDIDATE_IP']}")

    rtc = jitsi_rtc.JitsiRTC(room, "hermes-probe")
    await rtc.join(timeout=45)
    print(f"[probe] joined; pc={rtc.pc.connectionState} ice={rtc.pc.iceConnectionState}")

    async def read_in():
        import numpy as np
        async for arr in rtc.audio_in():
            STATE["in_frames"] += 1
            try:
                STATE["rms"] = float(np.sqrt(np.mean(arr ** 2)))
                STATE["peak"] = max(STATE["peak"], STATE["rms"])
            except Exception:
                pass

    async def feed():
        chunk = tone(960)  # 20 ms @ 48 kHz
        while True:
            await rtc.say(chunk)
            STATE["chunks"] += 1

    reader = asyncio.ensure_future(read_in())
    feeder = asyncio.ensure_future(feed())
    try:
        for i in range(int(secs)):
            await asyncio.sleep(1)
            print(f"[t+{i + 1:02d}s] ice={rtc.pc.iceConnectionState:12s} "
                  f"conn={rtc.pc.connectionState:12s} in_rms={STATE['rms']:.4f} "
                  f"in_frames={STATE['in_frames']} out_chunks={STATE['chunks']}")
    finally:
        # cancel BEFORE closing: an uncancelled feeder keeps pushing into a dead track
        reader.cancel()
        feeder.cancel()
        try:
            await rtc.pc.close()
        except Exception:
            pass
        try:
            rtc.ws.close()
        except Exception:
            pass

    print(f"[probe] summary ice={rtc.pc.iceConnectionState} conn={rtc.pc.connectionState} "
          f"in_frames={STATE['in_frames']} in_peak_rms={STATE['peak']:.4f} "
          f"out_chunks={STATE['chunks']}")
    return 0 if rtc.pc.connectionState in ("connected", "completed") else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
