"""Private, test-only HTTP double for the existing LiteLLM adapter."""

import base64
from io import BytesIO
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from PIL import Image, ImageDraw, ImageFont

app = FastAPI()
LETTER = Path(__file__).with_name("letter.json")
PAGES = json.loads(LETTER.read_text())["pages"]
WIDTHS = (640, 660, 680)


def page(index: int) -> Image.Image:
    image = Image.new("RGB", (WIDTHS[index], 800), "ivory")
    ImageDraw.Draw(image).multiline_text(
        (40, 60), PAGES[index], fill="navy", font=ImageFont.load_default(size=24)
    )
    return image


@app.post("/v1/chat/completions")
def read(payload: dict) -> dict:
    try:
        url = payload["messages"][-1]["content"][0]["image_url"]["url"]
        prefix, data = url.split(",", 1)
        if payload["model"] != "test-vision" or prefix != "data:image/jpeg;base64":
            raise ValueError
        with Image.open(BytesIO(base64.b64decode(data, validate=True))) as image:
            image.load()
            if image.format != "JPEG" or image.height != 800:
                raise ValueError
            i = WIDTHS.index(image.width)
    except (KeyError, IndexError, TypeError, ValueError, OSError, AttributeError):
        raise HTTPException(400, "Unknown test image or model") from None
    return {
        "choices": [{"message": {"content": f"en\n{PAGES[i]}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1000 + i, "completion_tokens": 50 + i},
    }


@app.post("/v1/embeddings")
def embed(payload: dict) -> dict:
    return {"data": [{"embedding": [0.5] * 1024} for _ in payload["input"]]}
