"""ComfyUI image generation backend (remote/local ComfyUI server over HTTP).

Text-to-image and image-to-image (img2img) via ComfyUI's REST API, without the
WebSocket: POST /prompt, poll /history/<id>, download /view.

Config (``config.yaml`` ``image_gen`` block):

    image_gen:
      provider: comfyui
      model: Stable-diffusion/dreamlike-photoreal-2.0.ckpt      # default checkpoint
      comfyui:
        base_url: http://peeweeherman:8188
        models:                                                 # checkpoints on the server
          - Stable-diffusion/dreamlike-photoreal-2.0.ckpt
          - SDXL/RealVisXL_V5.0_fp16.safetensors

``model`` resolves ``image_gen.comfyui.model`` → ``image_gen.model`` → first entry
of ``comfyui.models`` → the class default; an unknown id falls back to the default
rather than being sent to the server (ComfyUI refuses unknown checkpoints).
"""

from __future__ import annotations

import base64
import logging
import random
import time
import uuid
from typing import Any, Optional

from agent.image_gen_provider import (
    ImageGenProvider,
    resolve_aspect_ratio,
    save_b64_image,
    success_response,
)
from plugins.image_gen._common import error_factory, load_image_gen_config, prompt_required_error

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://peeweeherman:8188"
DEFAULT_MODEL = "Stable-diffusion/dreamlike-photoreal-2.0.ckpt"

# (width, height) per aspect ratio for SD1.5 vs SDXL native resolutions.
_RESOLUTIONS: dict[str, dict[str, tuple[int, int]]] = {
    "sd": {"square": (512, 512), "landscape": (768, 512), "portrait": (512, 768)},
    "sdxl": {"square": (1024, 1024), "landscape": (1216, 832), "portrait": (832, 1216)},
}


def _is_sdxl(model: str) -> bool:
    m = model.lower()
    return "sdxl" in m or "realvis" in m or m.rstrip("/").split("/")[-1].startswith("xl")


def _load_image_bytes(ref: str) -> tuple[bytes, str]:
    """``(bytes, filename)`` from a URL, data URI or local path."""
    ref = (ref or "").strip()
    lower = ref.lower()
    if lower.startswith(("http://", "https://")):
        import requests

        resp = requests.get(ref, timeout=60)
        resp.raise_for_status()
        name = ref.split("?", 1)[0].rsplit("/", 1)[-1] or "image.png"
        return resp.content, name
    if lower.startswith("data:"):
        header, _, b64 = ref.partition(",")
        ext = (header.split("image/", 1)[1].split(";", 1)[0] if "image/" in header else "") or "png"
        return base64.b64decode(b64), f"image.{ext}"
    with open(ref, "rb") as fh:
        return fh.read(), ref.rsplit("/", 1)[-1] or "image.png"


class ComfyUIImageGenProvider(ImageGenProvider):
    @property
    def name(self) -> str:
        return "comfyui"

    @property
    def display_name(self) -> str:
        return "ComfyUI"

    # ---- config resolution ----
    def _base_url(self) -> str:
        cfg = load_image_gen_config("comfyui")
        return (str(cfg.get("base_url") or "").strip().rstrip("/") or DEFAULT_BASE_URL)

    def _allowed_models(self) -> list[str]:
        cfg = load_image_gen_config("comfyui")
        models = cfg.get("models") or []
        if isinstance(models, str):
            models = [models]
        return [str(m).strip() for m in models if str(m).strip()]

    def _resolve_model(self) -> str:
        allowed = self._allowed_models()
        scoped = str(load_image_gen_config("comfyui").get("model") or "").strip()
        top = str(load_image_gen_config().get("model") or "").strip()
        for cand in (scoped, top):
            if cand and (not allowed or cand in allowed):
                return cand
        if allowed:
            return allowed[0]
        return DEFAULT_MODEL

    # ---- provider surface ----
    def is_available(self) -> bool:
        # No API key: availability is just "configured". Never make a network call here.
        return True

    def capabilities(self) -> dict[str, Any]:
        return {"modalities": ["text", "image"], "max_reference_images": 1}

    def list_models(self) -> list[dict[str, Any]]:
        ids = self._allowed_models() or [DEFAULT_MODEL]
        return [
            {"id": mid, "display": mid, "speed": "~30-60s", "strengths": "local", "price": "free"}
            for mid in ids
        ]

    def default_model(self) -> Optional[str]:
        return self._resolve_model()

    # ---- workflow builders ----
    @staticmethod
    def _sampler_params(model: str) -> dict[str, Any]:
        if _is_sdxl(model):
            return {"steps": 30, "cfg": 7.0, "sampler": "euler", "scheduler": "normal"}
        return {"steps": 28, "cfg": 7.0, "sampler": "euler", "scheduler": "normal"}

    def _build_txt2img(self, model: str, prompt: str, aspect: str, seed: int) -> dict:
        w, h = _RESOLUTIONS["sdxl" if _is_sdxl(model) else "sd"][aspect]
        p = self._sampler_params(model)
        return {
            "3": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": p["steps"], "cfg": p["cfg"],
                "sampler_name": p["sampler"], "scheduler": p["scheduler"], "denoise": 1.0,
                "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]}},
            "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model}},
            "5": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["4", 1]}},
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "hermes_txt2img", "images": ["8", 0]}},
        }

    def _build_img2img(self, model: str, prompt: str, seed: int, uploaded_name: str, denoise: float) -> dict:
        p = self._sampler_params(model)
        return {
            "3": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": p["steps"], "cfg": p["cfg"],
                "sampler_name": p["sampler"], "scheduler": p["scheduler"], "denoise": denoise,
                "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["10", 0]}},
            "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["4", 1]}},
            "10": {"class_type": "VAEEncode", "inputs": {"pixels": ["11", 0], "vae": ["4", 2]}},
            "11": {"class_type": "LoadImage", "inputs": {"image": uploaded_name}},
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "hermes_edit", "images": ["8", 0]}},
        }

    # ---- ComfyUI API ----
    def _upload_image(self, requests, base_url: str, data: bytes, filename: str) -> str:
        import io

        bio = io.BytesIO(data)
        bio.name = filename
        r = requests.post(
            f"{base_url}/upload/image",
            files={"image": (filename, bio)},
            data={"type": "input", "overwrite": "true"},
            timeout=120,
        )
        r.raise_for_status()
        return r.json()["name"]

    def _submit_and_wait(self, requests, base_url: str, workflow: dict, timeout: float = 300.0) -> dict:
        client_id = str(uuid.uuid4())
        r = requests.post(f"{base_url}/prompt", json={"prompt": workflow, "client_id": client_id}, timeout=60)
        r.raise_for_status()
        prompt_id = r.json()["prompt_id"]

        deadline = time.time() + timeout
        while time.time() < deadline:
            hist = requests.get(f"{base_url}/history/{prompt_id}", timeout=30).json()
            if prompt_id in hist:
                return hist[prompt_id]
            time.sleep(1.5)
        raise TimeoutError(f"ComfyUI generation timed out after {int(timeout)}s")

    @staticmethod
    def _extract_output(history_entry: dict) -> tuple[str, str, str]:
        """``(filename, subfolder, type)`` of the first SaveImage output."""
        for node in (history_entry.get("outputs") or {}).values():
            images = node.get("images")
            if images:
                img = images[0]
                return img["filename"], img.get("subfolder", ""), img.get("type", "output")
        raise ValueError("ComfyUI returned no image output")

    # ---- generate ----
    def generate(
        self,
        prompt: str,
        aspect_ratio: str = "square",
        *,
        image_url: Optional[str] = None,
        reference_image_urls: Optional[list[str]] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        import requests

        prompt = (prompt or "").strip()
        aspect = resolve_aspect_ratio(aspect_ratio)
        if not prompt:
            return prompt_required_error("comfyui", aspect)

        model = self._resolve_model()
        base_url = self._base_url()
        fail = error_factory("comfyui", aspect, model=model, prompt=prompt)
        is_edit = bool((image_url or "").strip() or reference_image_urls)

        try:
            seed = random.randrange(0, 1 << 30)
            denoise = float(kwargs.get("denoise", 0.5))

            if not is_edit:
                workflow = self._build_txt2img(model, prompt, aspect, seed)
            else:
                sources = [ref for ref in ([image_url] if image_url else []) + list(reference_image_urls or []) if ref]
                if not sources:
                    return fail("Edit requires a source image", "invalid_argument")
                data, fname = _load_image_bytes(sources[0])
                uploaded = self._upload_image(requests, base_url, data, fname)
                workflow = self._build_img2img(model, prompt, seed, uploaded, denoise)

            entry = self._submit_and_wait(requests, base_url, workflow)
            status = entry.get("status", {})
            if status.get("status_str") == "error" or status.get("completed") is False:
                return fail(f"ComfyUI generation failed: {status}", "api_error")

            filename, subfolder, ftype = self._extract_output(entry)
            view_url = f"{base_url}/view?filename={filename}&subfolder={subfolder}&type={ftype}"
            r = requests.get(view_url, timeout=120)
            r.raise_for_status()
            img_path = str(save_b64_image(base64.b64encode(r.content).decode(), prefix="comfyui"))

            return success_response(
                image=img_path, model=model, prompt=prompt, aspect_ratio=aspect,
                provider="comfyui", modality="image" if is_edit else "text",
            )
        except TimeoutError as exc:
            return fail(str(exc), "timeout")
        except requests.RequestException as exc:
            return fail(f"ComfyUI request failed: {exc}", "connection_error")
        except Exception as exc:
            logger.debug("comfyui generate failed", exc_info=True)
            return fail(f"ComfyUI generation failed: {exc}", "api_error")


def register(ctx) -> None:
    """Plugin entry point — wire ``ComfyUIImageGenProvider`` into the registry."""
    ctx.register_image_gen_provider(ComfyUIImageGenProvider())