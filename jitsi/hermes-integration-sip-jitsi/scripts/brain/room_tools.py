#!/usr/bin/env python3
"""Live-room tools for the Jitsi voice bot: web search, wikipedia, weather, time, news.

No third-party deps (urllib only) and no API keys. Each tool returns a short plain-text
blob sized for a spoken reply (a few hundred characters), because the consumer is a TTS
mouth, not a reader.

Usage from brain.py:
    import room_tools
    room_tools.run("search", "who won the 1994 world cup")
    room_tools.DESCRIPTIONS   # text block to put in the system prompt
"""
from __future__ import annotations

import datetime as _dt
import html
import json
import re
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (compatible; hermes-room-bot/1.0)"}
TIMEOUT = 12


def _get(url: str, headers: dict | None = None) -> str:
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "replace")


def _strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(re.sub(r"\s+", " ", s)).strip()


# --- tools -------------------------------------------------------------------

def search(query: str, limit: int = 4) -> str:
    """Web search via Bing's RSS endpoint (keyless). DuckDuckGo's HTML endpoint now
    returns a bot-challenge page, so it is only a fallback."""
    q = urllib.parse.quote_plus(query)
    try:
        raw = _get(f"https://www.bing.com/search?q={q}&format=rss&count={limit}")
        items = re.findall(r"<item>(.*?)</item>", raw, re.S)[:limit]
        out = []
        for it in items:
            t = re.search(r"<title>(.*?)</title>", it, re.S)
            d = re.search(r"<description>(.*?)</description>", it, re.S)
            title = _strip_tags(t.group(1)) if t else ""
            desc = _strip_tags(d.group(1)) if d else ""
            out.append(f"- {title}: {desc[:220]}")
        if out:
            return f"SEARCH RESULTS for {query!r}:\n" + "\n".join(out)
    except Exception:
        pass
    try:
        raw = _get(f"https://html.duckduckgo.com/html/?q={q}")
        titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', raw, re.S)
        snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', raw, re.S)
        if titles:
            return f"SEARCH RESULTS for {query!r}:\n" + "\n".join(
                f"- {_strip_tags(t)}: {_strip_tags(snips[i])[:200] if i < len(snips) else ''}"
                for i, t in enumerate(titles[:limit]))
    except Exception:
        pass
    return f"no results for {query}"


def wiki(topic: str) -> str:
    """Wikipedia REST summary — one tight paragraph."""
    t = urllib.parse.quote(topic.replace(" ", "_"))
    try:
        blob = json.loads(_get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{t}"))
    except Exception:
        hit = json.loads(_get(
            "https://en.wikipedia.org/w/api.php?action=opensearch&limit=1&format=json&search="
            + urllib.parse.quote(topic))) 
        if len(hit) > 1 and hit[1]:
            t = urllib.parse.quote(hit[1][0].replace(" ", "_"))
            blob = json.loads(_get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{t}"))
        else:
            return f"no wikipedia article for {topic}"
    return f"WIKIPEDIA ({blob.get('title')}): {blob.get('extract','')[:600]}"


def weather(place: str = "") -> str:
    """wttr.in, one line."""
    loc = urllib.parse.quote(place) if place else ""
    raw = _get(f"https://wttr.in/{loc}?format=j1")
    blob = json.loads(raw)
    cur = (blob.get("current_condition") or [{}])[0]
    area = ((blob.get("nearest_area") or [{}])[0].get("areaName") or [{}])[0].get("value", place or "here")
    desc = ((cur.get("weatherDesc") or [{}])[0].get("value") or "").strip()
    return (f"WEATHER {area}: {desc}, {cur.get('temp_F')}F / {cur.get('temp_C')}C, "
            f"feels {cur.get('FeelsLikeF')}F, humidity {cur.get('humidity')}%, "
            f"wind {cur.get('windspeedMiles')}mph")


def time_now(_: str = "") -> str:
    now = _dt.datetime.now().astimezone()
    return "TIME: " + now.strftime("%A %d %B %Y, %H:%M %Z")


def news(topic: str = "") -> str:
    """Google News RSS, keyless; top headlines."""
    if topic:
        url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(topic)
               + "&hl=en-US&gl=US&ceid=US:en")
    else:
        url = "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"
    raw = _get(url)
    items = re.findall(r"<item>(.*?)</item>", raw, re.S)[:5]
    out = []
    for it in items:
        t = re.search(r"<title>(.*?)</title>", it, re.S)
        d = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
        if t:
            when = _strip_tags(d.group(1))[:16] if d else ""
            out.append(f"- {_strip_tags(t.group(1))} ({when})")
    return "HEADLINES:\n" + "\n".join(out) if out else "no headlines"


TOOLS = {"search": search, "wiki": wiki, "weather": weather, "time": time_now, "news": news}

DESCRIPTIONS = (
    "You have live tools. To use one, reply with ONLY this line and nothing else:\n"
    "TOOL: name(argument)\n"
    "  search(query)  - web search, for news, facts, prices, sports, anything current\n"
    "  wiki(topic)    - one-paragraph encyclopedia summary\n"
    "  weather(place) - current conditions; empty argument means here\n"
    "  news(topic)    - recent headlines, optionally on a topic\n"
    "  time()         - current local date and time\n"
    "After you get TOOL RESULT, answer out loud in one or two spoken sentences."
)


def run(name: str, arg: str = "") -> str:
    fn = TOOLS.get((name or "").strip().lower())
    if not fn:
        return f"unknown tool {name!r}; available: {', '.join(TOOLS)}"
    try:
        return fn(arg)
    except Exception as e:                                   # network, parse, anything
        return f"tool {name} failed: {type(e).__name__}: {e}"


TOOL_CALL = re.compile(r"^\s*TOOL:\s*([a-z_]+)\s*\(\s*(.*?)\s*\)\s*$", re.I | re.M)


def parse_tool_call(text: str):
    m = TOOL_CALL.search(text or "")
    return (m.group(1), m.group(2)) if m else None


if __name__ == "__main__":
    import sys
    print(run(sys.argv[1], " ".join(sys.argv[2:])))
