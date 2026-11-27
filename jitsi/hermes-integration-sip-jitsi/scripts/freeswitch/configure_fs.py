#!/usr/bin/env python3
"""Configure FreeSWITCH registrar on robertdobbs (idempotent).

Reads sip-creds.txt (jigasi:<pw> / bot:<pw>), applies the Tailnet-pinned
registrar config to /home/chrismok/sip/freeswitch, and writes
docker-compose.yml. Secrets stay in files on this box; nothing is echoed.
"""
import os
import random
import string
import re
import sys

BASE = "/home/chrismok/sip"
CONF = os.path.join(BASE, "freeswitch")
TAILIP = "100.120.245.25"
RTPS, RTPE = "16384", "16484"   # 100-port window; audio-only, 1 bridged call


def read_creds():
    p = os.path.join(BASE, "sip-creds.txt")
    creds = {}
    with open(p) as f:
        for line in f:
            line = line.strip()
            if not line or ":" not in line:
                continue
            k, v = line.split(":", 1)
            creds[k.strip()] = v.strip()
    if "jigasi" not in creds or "bot" not in creds:
        sys.exit("FATAL: sip-creds.txt missing jigasi/bot entries")
    return creds


def sub_file(relpath, replacements):
    path = os.path.join(CONF, relpath)
    with open(path) as f:
        s = f.read()
    for old, new in replacements:
        if old not in s:
            print(f"  !! pattern not found in {relpath}: {old[:60]!r}")
            continue
        s = s.replace(old, new, 1)
    with open(path, "w") as f:
        f.write(s)
    print(f"  ok {relpath}")


def write_file(relpath, content):
    path = os.path.join(CONF, relpath)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)
    print(f"  wrote {relpath}")


def main():
    creds = read_creds()
    jpw, bpw = creds["jigasi"], creds["bot"]

    # ---- vars.xml: domain, external IPs, password, audio-only codecs ----
    dpw = "".join(random.choices(string.ascii_letters + string.digits, k=24))
    sub_file("vars.xml", [
        ('<X-PRE-PROCESS cmd="set" data="domain=$${local_ip_v4}"/>',
         f'<X-PRE-PROCESS cmd="set" data="domain={TAILIP}"/>'),
        ('<X-PRE-PROCESS cmd="stun-set" data="external_rtp_ip=stun:stun.freeswitch.org"/>',
         f'<X-PRE-PROCESS cmd="set" data="external_rtp_ip={TAILIP}"/>'),
        ('<X-PRE-PROCESS cmd="stun-set" data="external_sip_ip=stun:stun.freeswitch.org"/>',
         f'<X-PRE-PROCESS cmd="set" data="external_sip_ip={TAILIP}"/>'),
        ('<X-PRE-PROCESS cmd="set" data="default_password=1234"/>',
         f'<X-PRE-PROCESS cmd="set" data="default_password={dpw}"/>'),
        ('data="global_codec_prefs=OPUS,G722,PCMU,PCMA,H264,VP8"',
         'data="global_codec_prefs=OPUS,PCMU,PCMA,G722"'),
    ])

    # ---- internal.xml: pin RTP/SIP bind addresses to the Tailnet IP ----
    sub_file("sip_profiles/internal.xml", [
        ('<param name="rtp-ip" value="$${local_ip_v4}"/>',
         f'<param name="rtp-ip" value="{TAILIP}"/>'),
        ('<param name="sip-ip" value="$${local_ip_v4}"/>',
         f'<param name="sip-ip" value="{TAILIP}"/>'),
    ])

    # ---- switch.conf.xml: narrow RTP range ----
    sub_file("autoload_configs/switch.conf.xml", [
        ('<!-- <param name="rtp-start-port" value="16384"/> -->',
         f'<param name="rtp-start-port" value="{RTPS}"/>'),
        ('<!-- <param name="rtp-end-port" value="32768"/> -->',
         f'<param name="rtp-end-port" value="{RTPE}"/>'),
    ])

    # ---- acl.conf.xml: allow Tailnet CGNAT range for inbound SIP ----
    sub_file("autoload_configs/acl.conf.xml", [
        ('      <node type="allow" domain="$${domain}"/>\n',
         f'      <node type="allow" domain="${{domain}}"/>\n'
         '      <node type="allow" cidr="100.64.0.0/10"/>\n'),
    ])

    # ---- drop unneeded SIP profiles (external 5080 + IPv6) ----
    for rel in ("sip_profiles/external.xml",
                "sip_profiles/external-ipv6.xml",
                "sip_profiles/internal-ipv6.xml"):
        p = os.path.join(CONF, rel)
        if os.path.exists(p):
            os.remove(p)
            print(f"  removed {rel}")

    # ---- directory users: jigasi (2000), bot (2001) ----
    def user_xml(uid, ext, pw, name):
        return f"""<include>
  <user id="{uid}">
    <params>
      <param name="password" value="{pw}"/>
    </params>
    <variables>
      <variable name="toll_allow" value="local"/>
      <variable name="accountcode" value="{uid}"/>
      <variable name="user_context" value="default"/>
      <variable name="effective_caller_id_name" value="{name}"/>
      <variable name="effective_caller_id_number" value="{ext}"/>
    </variables>
  </user>
</include>
"""
    # remove vanilla demo users so only our two accounts exist
    for fname in os.listdir(os.path.join(CONF, "directory", "default")):
        if fname in ("jigasi.xml", "bot.xml"):
            continue
        if fname.endswith(".xml"):
            os.remove(os.path.join(CONF, "directory", "default", fname))
            print(f"  removed demo user {fname}")

    write_file("directory/default/jigasi.xml", user_xml("jigasi", "jigasi", jpw, "Jigasi"))
    write_file("directory/default/bot.xml", user_xml("bot", "bot", bpw, "HermesBot"))

    # ---- dialplan: bridge jigasi/bot <-> registered user, forward room header ----
    # NOTE: writes into the `public` context, not `default`. The internal SIP
    # profile uses context=public, so inbound calls from a registered user are
    # dialplan'd in `public`; a file under dialplan/default/ is never matched.
    write_file("dialplan/public/00_hermes_bridge.xml", """<include>
  <extension name="hermes_sip_bridge" continue="false">
    <condition field="destination_number" expression="^(jigasi|bot)$">
      <action application="export" data="dialed_extension=$1"/>
      <action application="export" data="sip_h_X-Room-Name=${sip_h_X-Room-Name}"/>
      <action application="export" data="sip_h_X-Domain-Base=${sip_h_X-Domain-Base}"/>
      <action application="set" data="hangup_after_bridge=true"/>
      <action application="bridge" data="user/${dialed_extension}@$${domain}"/>
    </condition>
  </extension>
</include>
""")

    # ---- docker-compose.yml ----
    compose = f"""services:
  freeswitch:
    image: safarov/freeswitch:latest
    container_name: sip-freeswitch
    restart: unless-stopped
    network_mode: host
    cap_add:
      - SYS_NICE
      - SYS_RESOURCE
    volumes:
      - {CONF}:/etc/freeswitch
    environment:
      - SOUND_RATES=           # empty -> skip sound download
      - EPMD=false
"""
    os.makedirs(BASE, exist_ok=True)
    with open(os.path.join(BASE, "docker-compose.yml"), "w") as f:
        f.write(compose)
    print("  wrote docker-compose.yml")

    print("DONE")


if __name__ == "__main__":
    main()
