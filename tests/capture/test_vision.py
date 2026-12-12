import base64
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from vision import PAGES, app, page


def send(image: Image.Image, model: str = "test-vision", fmt: str = "JPEG"):
    buffer = BytesIO()
    image.save(buffer, format=fmt)
    data = base64.b64encode(buffer.getvalue()).decode()
    part = {"image_url": {"url": f"data:image/jpeg;base64,{data}"}}
    return TestClient(app).post(
        "/v1/chat/completions", json={"model": model, "messages": [{"content": [part]}]}
    )


def test_matches_image_instead_of_request_position():
    for i in (2, 0, 1, 0):
        response = send(page(i)).json()
        assert response["choices"][0]["message"]["content"] == f"en\n{PAGES[i]}"
        assert response["usage"] == {"prompt_tokens": 1000 + i, "completion_tokens": 50 + i}


def test_unknown_input_is_an_error():
    assert send(page(1), "unknown-model").status_code == 400
    assert send(page(0), fmt="PNG").status_code == 400
    assert send(Image.new("RGB", (620, 800))).status_code == 400
