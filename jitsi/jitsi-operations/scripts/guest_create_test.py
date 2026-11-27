"""Anonymous (guest) BOSH session to meet.dobbscloud.com that asks Jicofo to
start a brand-new room. Prints Jicofo's reply so we can see whether login is
required. Joins nothing and creates nothing on success paths beyond the ask."""
import random, re, ssl, sys, time, urllib.request, uuid

URL = "https://meet.dobbscloud.com/http-bind"
GUEST = "guest.meet.jitsi"
ROOM = sys.argv[1] if len(sys.argv) > 1 else f"logintest{random.randint(10000, 99999)}"
rid = random.randint(10**6, 10**7)
sid = None
ctx = ssl.create_default_context()


def post(inner="", **attrs):
    global rid
    rid += 1
    a = " ".join(f"{k.replace('__', ':')}='{v}'" for k, v in attrs.items())
    s = f" sid='{sid}'" if sid else ""
    body = (f"<body rid='{rid}'{s} xmlns='http://jabber.org/protocol/httpbind' "
            f"xmlns:xmpp='urn:xmpp:xbosh' {a}>{inner}</body>")
    req = urllib.request.Request(URL, body.encode(), {"Content-Type": "text/xml; charset=utf-8", "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36", "Origin": "https://meet.dobbscloud.com"})
    with urllib.request.urlopen(req, context=ctx, timeout=70) as r:
        return r.read().decode()


r = post(to=GUEST, wait=20, hold=1, ver="1.6", xmpp__version="1.0", xml__lang="en")
sid = re.search(r"sid=['\"]([^'\"]+)", r).group(1)
if "ANONYMOUS" not in r:
    r = post()
print("mechanisms:", re.findall(r"<mechanism>([^<]+)", r))
r = post("<auth xmlns='urn:ietf:params:xml:ns:xmpp-sasl' mechanism='ANONYMOUS'/>")
print("sasl:", "success" if "<success" in r else r[:300])
post(to=GUEST, xmpp__restart="true")
r = post("<iq type='set' id='b1'><bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'/></iq>")
print("bound jid:", re.search(r"<jid>([^<]+)", r).group(1))

room_jid = f"{ROOM}@muc.meet.jitsi"
r = post(f"<iq type='set' id='c1' to='focus.meet.jitsi'>"
     f"<conference xmlns='http://jitsi.org/protocol/focus' room='{room_jid}' "
     f"machine-uid='{uuid.uuid4().hex}'/></iq>")
deadline = time.time() + 25
while time.time() < deadline:
    if "id='c1'" in r or 'id="c1"' in r:
        print("conference reply for", room_jid, ":\n", r)
        break
    r = post()
post(type="terminate")
