#!/usr/bin/env python3
"""SIP REGISTER round-trip test over the Tailnet, with qop=auth digest."""
import socket
import hashlib
import sys
import time
import re
import os

HOST = "100.120.245.25"
PORT = 5060
USER = sys.argv[1]
PASS = sys.argv[2]
REALM = HOST
LOCAL_IP = "100.93.126.10"

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(4)


def send(msg):
    s.sendto(msg.encode(), (HOST, PORT))
    try:
        data, _ = s.recvfrom(65535)
        return data.decode(errors="replace")
    except socket.timeout:
        return None


def md5(v):
    return hashlib.md5(v.encode()).hexdigest()


# --- try 1: unauthenticated REGISTER, expect 401 with nonce ---
callid = f"reg-{int(time.time())}@{LOCAL_IP}"
reg1 = (
    f"REGISTER sip:{HOST} SIP/2.0\r\n"
    f"Via: SIP/2.0/UDP {LOCAL_IP}:5080;branch=z9hG4bK-test0;rport\r\n"
    f"Max-Forwards: 70\r\n"
    f"From: <sip:{USER}@{HOST}>;tag=t0\r\n"
    f"To: <sip:{USER}@{HOST}>\r\n"
    f"Call-ID: {callid}\r\n"
    f"CSeq: 1 REGISTER\r\n"
    f"Contact: <sip:{USER}@{LOCAL_IP}:5080>\r\n"
    f"Expires: 3600\r\n"
    f"Content-Length: 0\r\n\r\n"
)
r1 = send(reg1)
m = re.search(r'nonce="([^"]+)"', r1 or "")
if not m:
    print("FAIL: no 401/nonce:", r1)
    sys.exit(1)
nonce = m.group(1)
print("got 401, nonce =", nonce)

# --- qop=auth digest ---
cnonce = os.urandom(8).hex()
nc = "00000001"
qop = "auth"
uri = f"sip:{HOST}"
ha1 = md5(f"{USER}:{REALM}:{PASS}")
ha2 = md5(f"REGISTER:{uri}")
response = md5(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}")

reg2 = (
    f"REGISTER sip:{HOST} SIP/2.0\r\n"
    f"Via: SIP/2.0/UDP {LOCAL_IP}:5080;branch=z9hG4bK-test1;rport\r\n"
    f"Max-Forwards: 70\r\n"
    f"From: <sip:{USER}@{HOST}>;tag=t1\r\n"
    f"To: <sip:{USER}@{HOST}>\r\n"
    f"Call-ID: {callid}\r\n"
    f"CSeq: 2 REGISTER\r\n"
    f"Contact: <sip:{USER}@{LOCAL_IP}:5080>\r\n"
    f"Expires: 3600\r\n"
    f'Authorization: Digest username="{USER}", realm="{REALM}", nonce="{nonce}", '
    f'uri="{uri}", response="{response}", algorithm=MD5, cnonce="{cnonce}", '
    f'qop={qop}, nc={nc}\r\n'
    f"Content-Length: 0\r\n\r\n"
)
r2 = send(reg2)
print("--- authenticated REGISTER response ---")
print(r2 if r2 else "FAIL: no response to authenticated REGISTER")
