"""Image generation through the public Pollinations API (no key required)."""
import re
import urllib.parse
from pathlib import Path

import requests

from Backend.Config import get_settings
from Backend.Logger import get_logger

log = get_logger("images")


def _output_path(prompt: str) -> Path:
    folder = get_settings().images_dir
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w-]+", "_", prompt).strip("_")[:80] or "image"
    path, n = folder / f"{stem}.png", 2
    while path.exists():
        path, n = folder / f"{stem}_{n}.png", n + 1
    return path


def GenerateImages(prompt: str) -> Path:
    """Generate an image and return the saved file's path."""
    if get_settings().demo_mode:
        raise RuntimeError("Image generation is not used in demo mode")
    url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt, safe='')}"
    response = requests.get(
        url, params={"width": 1024, "height": 1024, "nologo": "true", "private": "true"}, timeout=120)
    response.raise_for_status()
    if not response.headers.get("Content-Type", "").startswith("image/"):
        raise RuntimeError("Image service did not return an image")
    path = _output_path(prompt)
    path.write_bytes(response.content)
    log.info("Image saved: %s", path.name)
    return path
