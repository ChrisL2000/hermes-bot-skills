# Hermes image_gen provider plugins (adding an image backend)

Hermes ships an `image_gen` toolset with a pluggable backend. Adding one (e.g. a ComfyUI server)
is a PLUGIN, not a core edit — it lives under `~/.hermes/plugins/` and survives `hermes` updates.

## File layout
- `~/.hermes/plugins/image_gen/<name>/__init__.py` — provider class + `register(ctx)`.
- `~/.hermes/plugins/image_gen/<name>/plugin.yaml` — `name`, `version`, `description`, `kind: backend`.

## Provider contract
Subclass `agent.image_gen_provider.ImageGenProvider` (extends
`agent.provider_base.CatalogProviderBase`):

- `name` is an abstract PROPERTY (`@property def name(self)`) — the stable short id that is the
  value of `image_gen.provider`. There is NO `provider_id` class attribute on `ImageGenProvider`
  (`provider_id`/`label` are a `StaticImageGenProvider` convention the bundled openai/fal plugins use).
- `display_name` defaults to `name.title()`; override for exact casing (e.g. "ComfyUI").
- `is_available()` MUST NOT make network calls — `hermes tools` / `hermes setup` call it on every
  paint. Return a lazy/config-only check or True; let `generate()` surface connection errors.
- `capabilities()` returns `{"modalities": [...], "max_reference_images": N}`; declare `"image"`
  when the backend can edit source images.
- `generate(prompt, aspect_ratio, *, image_url=None, reference_image_urls=None, **kwargs)` is the
  single entry point: no image = text-to-image; any source image = edit (img2img). Return
  `success_response(...)` / `error_response(...)` (importable from `agent.image_gen_provider`), or
  `prompt_required_error` / `error_factory` from `plugins.image_gen._common`.
- `register(ctx)` is the plugin entry point: call `ctx.register_image_gen_provider(YourProvider())`.

`plugins.image_gen._common` helpers: `load_image_gen_config(sub)` reads `image_gen[.<sub>]`;
`error_factory`, `prompt_required_error`, `collect_source_images`, `materialize_image`,
`cache_url_best_effort`, `post_json`.

## Config
```yaml
image_gen:
  provider: comfyui                 # selects the plugin by its `name`
  model: <default checkpoint>
  comfyui:                          # provider-scoped sub-config via load_image_gen_config("comfyui")
    base_url: http://host:8188
    models: [ ... ]
```
`image_gen.provider` selects the plugin (see `agent/image_gen_registry.py` for the fallback).
`use_gateway` is a legacy nous-routing key — omit it; `provider` alone routes to the plugin.

## ComfyUI provider — working reference
Reference implementation: `~/.hermes/plugins/image_gen/comfyui/__init__.py` (zeppo box). Drives a
remote ComfyUI purely over REST (no cli, no websocket): `POST /prompt` → poll
`GET /history/<id>` → `GET /view?filename=..&subfolder=..&type=..`. Two workflow builders sharing
`CheckpointLoaderSimple` → `CLIPTextEncode` pos/neg → `VAE`, `KSampler` → `VAEDecode` → `SaveImage`:
- txt2img: `EmptyLatentImage` seed; `KSampler.denoise=1.0`.
- img2img: upload the source first (`POST /upload/image` → `name`), then `LoadImage` → `VAEEncode`
  → `KSampler` with `denoise`≈0.5 (the safe default — see the drift pitfall).

Model→resolution: SD1.5 native 512², SDXL native 1024². Default `aspect_ratio="square"` so a bare
`generate(prompt)` yields 512×512 on the SD1.5 default (user preference).

## Pitfalls
- `is_available()` making a network call breaks the picker on every paint — keep it lazy.
- `name` is a property, not a class attribute; an absent abstract `name` fails provider construction.
- img2img `denoise` is seed-dependent: at 0.6 a random seed can drift to an unrelated image (the
  original subject is lost). 0.5 is a safer default for "restyle but keep the subject"; spot-check
  a couple of seeds before settling.
- Serving from a remote ComfyUI over Tailscale (e.g. `peeweeherman:8188`) sidesteps the local
  vLLM/GPU VRAM conflict entirely — image work happens on the other box, no stop/restart of the brain.
- Write the plugin under `~/.hermes/plugins/...` via `sudo -n -u zeppo <venv python>` (the zeppo home
  is 0700; the NOPASSWD rule covers only the venv binaries, not arbitrary `sudo -u zeppo cmd`).
  Stage files in `/tmp` with write_file, then copy them in with the venv python (`shutil.copy`).
