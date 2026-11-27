"""Zeppo dot-prefix image commands — ``.imagine`` / ``.image`` / ``.edit``.

Intercepts inbound Discord messages that start with a dot-prefix image command
BEFORE they reach the LLM (``post_gateway_admission`` hook) and routes them
directly to the active image_gen provider (ComfyUI), returning the result as a
``MEDIA:<path>`` reply. Never calls the LLM.

Commands:
    .imagine <prompt>   text-to-image (default 512x512)
    .image   <prompt>   alias of .imagine
    .edit    <prompt>   image-to-image: re-render an image (attached to the
                        command, or the message it replies to) guided by <prompt>

The hook fires only AFTER the gateway's authorization gate, so the existing
DISCORD_ALLOWED_USERS gating still applies.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

_PREFIXES = (".imagine", ".image", ".edit")


def _parse(text: str) -> tuple[Optional[str], str]:
    """``(cmd, prompt)`` for a dot-prefix image command, or ``(None, "")``."""
    t = (text or "").strip()
    tl = t.lower()
    for prefix in _PREFIXES:
        if tl.startswith(prefix):
            rest = t[len(prefix):].strip()
            return prefix.lstrip("."), rest
    return None, ""


async def _on_post_gateway_admission(
    session_key: str = "",
    platform: str = "",
    source: Optional[dict] = None,
    message_id: str = "",
    text: str = "",
    media_urls: Optional[list] = None,
    reply_to_message_id: Optional[str] = None,
    reply_to_text: Optional[str] = None,
    **kwargs: Any,
) -> Optional[dict]:
    cmd, prompt = _parse(text)
    if cmd is None:
        return None

    # Zeppo is Discord-only; ignore other platforms so a shared gateway is not
    # affected. The hook fires post-authorization, so allowed-users gating holds.
    if "discord" not in (platform or "").lower():
        return None

    if not prompt:
        if cmd == "edit":
            usage = "`.edit <prompt>` — reply to (or attach) an image"
        else:
            usage = "`.imagine <prompt>`"
        return {"action": "handled", "reply": f"Usage: {usage}"}

    try:
        from agent.image_gen_registry import get_active_provider

        provider = get_active_provider()
        if provider is None:
            return {"action": "handled", "reply": "No image provider is configured."}

        image_url: Optional[str] = None
        if cmd == "edit":
            urls = [u for u in (media_urls or []) if u]
            if urls:
                image_url = urls[0]
            else:
                return {
                    "action": "handled",
                    "reply": "`.edit` needs a source image — attach one to the command, "
                             "or reply to a message that contains an image.",
                }

        def _run() -> dict:
            if cmd == "edit":
                return provider.generate(prompt, "square", image_url=image_url)
            return provider.generate(prompt, "square")

        # Blocking HTTP (ComfyUI ~3s) off the event loop.
        result = await asyncio.to_thread(_run)
    except Exception as exc:
        logger.warning("zeppo image command failed: %s", exc, exc_info=True)
        return {"action": "handled", "reply": f"Image command failed: {exc}"}

    result = result or {}
    if result.get("success"):
        return {"action": "handled", "reply": f"MEDIA:{result['image']}"}
    err = result.get("error") or result.get("error_type") or "unknown error"
    return {"action": "handled", "reply": f"Image generation failed: {err}"}


def register(ctx) -> None:
    """Plugin entry point — register the ``post_gateway_admission`` hook."""
    ctx.register_hook("post_gateway_admission", _on_post_gateway_admission)