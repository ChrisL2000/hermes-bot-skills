#!/usr/bin/env python3
"""Verify a prosody account password over BOSH -- the path the Jitsi web client uses.

Why BOSH and not XMPP-WebSocket: on this deployment WSS lands on the anonymous guest vhost
and always reports ANONYMOUS, which hides a broken password. /http-bind with to='meet.jitsi'
offers PLAIN/SCRAM only when the vhost really is internal_hashed.

Reads the password from $PWSEC so it never lands in a file or a log.

    PWSEC='<pw>' bosh_plain_check.py chrismok meet.jitsi
    PWSEC='definitely-wrong' bosh_plain_check.py chrismok meet.jitsi   # negative control

Exit 0 = accepted, 1 = rejected, 2 = could not reach SASL.
"""
import base64
import os
import re
import sys

import requests

user = sys.argv[1]
domain = sys.argv[2]
url = sys.argv[3] if len(sys.argv) > 3 else "https://meet.dobbscloud.com/http-bind"
pw = os.environ.get("PWSEC")
if not pw:
    sys.exit("PWSEC not set")

NS = "http://jabber.org/protocol/httpbind"
S = requests.Session()
S.headers.update({"Content-Type": "text/xml; charset=utf-8"})


def post(xml):
    return S.post(url, data=xml, timeout=20).text


rid = 1000
body = (f"<body rid='{rid}' to='{domain}' xml:lang='en' wait='10' hold='1' "
        f"content='text/xml; charset=utf-8' ver='1.6' xmlns='{NS}'/>")
resp = post(body)
m = re.search(r"sid=['\"]([^'\"]+)", resp)
if not m:
    print("NO_SESSION:", resp[:200])
    sys.exit(2)
sid = m.group(1)

feat = resp if "mechanisms" in resp else ""
while not feat:
    rid += 1
    feat = post(f"<body rid='{rid}' sid='{sid}' xmlns='{NS}'/>")
    if "failure" in feat:
        print("SESSION_FAILURE:", feat[:160])
        sys.exit(2)
if "PLAIN" not in feat:
    print("NO_PLAIN (token/anonymous vhost -- a password cannot work here):",
          re.sub(r"<[^>]+>", " ", feat)[:160])
    sys.exit(2)

rid += 1
payload = base64.b64encode(f"\0{user}\0{pw}".encode()).decode()
resp = post(f"<body rid='{rid}' sid='{sid}' xmlns='{NS}'>"
            f"<auth xmlns='urn:ietf:params:xml:ns:xmpp-sasl' mechanism='PLAIN'>{payload}</auth></body>")
if "success" in resp:
    print(f"OK: {user}@{domain} authenticated over BOSH")
    sys.exit(0)
err = re.search(r"<failure[^>]*>(.*?)</failure>", resp, re.S)
print(f"REJECTED: {user}@{domain} -> {(err.group(1).strip() if err else resp[:140])}")
sys.exit(1)
