# .imagine / .edit — Discord image command wiring (Zeppo)

Dot-prefix Discord commands that **bypass the LLM** and call the image provider
(ComfyUI) directly. No agent turn, no tool call — the gateway hook routes straight
to `get_active_provider().generate(...)`.

## Commands

- `.imagine <prompt>` / `.image <prompt>` — text-to-image, 512×512 default.
- `.edit <prompt>` — image-to-image re-render, denoise 0.5. Source image = one
  attached to the command, or the image the message replies to.

## Flow

```
Discord message
  → native adapter (grabs reply-to image into media_urls)
  → gateway authorization gate (DISCORD_ALLOWED_USERS still applies)
  → post_gateway_admission hook (zeppo-image-commands plugin)
  → get_active_provider().generate(prompt, image_url=media_urls[0] or None)
  → "MEDIA:<abs-path>" reply  (gateway uploads it as the image)
```

The hook is **plugin-based** and survives `hermes update`. Two edits below are the
only fragile spots.

## Files (drop-in plugins — see `references/plugins/`)

| Dir | Install to |
|---|---|
| `references/plugins/comfyui-provider/` | `~/.hermes/plugins/image_gen/comfyui/` |
| `references/plugins/zeppo-image-commands/` | `~/.hermes/plugins/zeppo-image-commands/` |

Plugin discovery is by path: the image-gen provider is loaded as
`hermes_plugins.image_gen__comfyui`; the hook plugin declares
`provides_hooks: [post_gateway_admission]` and `register(ctx)` calls
`ctx.register_hook("post_gateway_admission", _on_post_gateway_admission)`.

**Critical: user plugins need `plugins.enabled` opt-in.** A plugin under
`~/.hermes/plugins/` is *discovered* but NOT loaded unless its key is listed in
`plugins.enabled` (config.yaml) — only *bundled* `kind: backend` plugins auto-load.
Add both, otherwise they register as nothing and `get_active_provider()` returns
`None` (the log then shows `check_image_generation_requirements returned False`):

```yaml
plugins:
  enabled:
    - mnemosyne        # (existing entries)
    - comfyui
    - zeppo-image-commands
  disabled: []
```

(The manifest key is `image_gen/comfyui`; the bare `name` `comfyui` is also accepted
in the enabled list — the gate matches either.)

## Config (`config.yaml`)

```yaml
image_gen:
  provider: comfyui
  model: Stable-diffusion/dreamlike-photoreal-2.0.ckpt
  comfyui:
    base_url: http://peeweeherman:8188
    models:
      - Stable-diffusion/dreamlike-photoreal-2.0.ckpt
      - SDXL/RealVisXL_V5.0_fp16.safetensors
```

`image_gen.provider` selects the plugin (`use_gateway` is a legacy nous-routing key —
omit it). ComfyUI runs on a remote box over Tailscale, so it never contends with the
vLLM brain for the local B70's VRAM.

## Two edits to re-apply after every `hermes update`

1. **CORE** — `gateway/run_inbound_consumer.py` (`run_post_admission_hook`): pass the
   attached media + reply fields into the hook so `.edit` can see the source image.

   ```python
   results = await ainvoke_hook(
       POST_ADMISSION_HOOK, session_key=session_key,
       platform=source.platform.value if source.platform else "",
       source=source.to_dict(), message_id=event.message_id, text=event.text or "",
       media_urls=list(getattr(event, "media_urls", None) or []),        # + add
       reply_to_message_id=getattr(event, "reply_to_message_id", None),  # + add
       reply_to_text=getattr(event, "reply_to_text", None),              # + add
   )
   ```

2. `plugins/platforms/discord/adapter.py` — `fetch_message` fallback so a
   reply-to-image works when the referenced message is no longer in discord.py's
   cache (it already captured `message.reference.resolved.attachments`):

   ```python
   resolved_reference = getattr(reference, "resolved", None) if reference else None
   if resolved_reference is None and reference is not None and getattr(reference, "message_id", None):
       try:
           resolved_reference = await message.channel.fetch_message(reference.message_id)
       except Exception:
           resolved_reference = None
   ```

## Design decisions (locked)

- **512×512 square default** — SD1.5 native (user asked "smaller, better quality").
  SDXL (RealVisXL) stays at its native 1024×1024 (512 is below native there = worse).
- **img2img denoise 0.5** — 0.6+ over-drifts on a strong prompt shift and the source
  subject is lost (verified: a "make it ink sketch" at 0.6 gave an unrelated image).
- **Reply-to-image** — solved inside the native Discord adapter; no relay-connector
  work needed. `message.reference.resolved.attachments` are already cached to
  `media_urls`; the added `fetch_message` covers uncached/older messages.
- **Send images with `MEDIA:<abs-path>`** — `[[as_document]]` is the legacy marker.

## Verify without Discord

```bash
# provider (needs the zeppo venv + repo on sys.path):
sudo -n -u zeppo /home/zeppo/.hermes/hermes-agent/venv/bin/python3 -c \
  "import json,requests; print(requests.get('http://peeweeherman:8188/system_stats').status_code)"

# hook (import via importlib.util, register provider into the registry, then):
#   await _on_post_gateway_admission(platform='discord', text='.imagine a fox', media_urls=[])
#   -> {'action':'handled','reply':'MEDIA:/home/zeppo/.hermes/cache/generated/images/...'}
```

Then a user-blessed `hermes gateway restart` and a live Discord test.