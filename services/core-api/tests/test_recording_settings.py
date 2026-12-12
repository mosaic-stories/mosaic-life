"""Recording upload configuration."""

import pytest
from pydantic import ValidationError

from app.config.settings import Settings, normalize_content_type


def test_audio_and_image_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = ("MAX_IMAGE_UPLOAD_BYTES", "MAX_AUDIO_UPLOAD_BYTES", "MAX_AUDIO_SECONDS")
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    settings = Settings()
    assert settings.max_upload_size_bytes == 10 * 1024**2
    assert settings.max_audio_upload_bytes == 500 * 1024**2
    assert settings.max_audio_seconds == 7200
    assert not set(settings.allowed_audio_types).intersection(
        settings.allowed_content_types
    )
    for key, value in zip(keys, ("125", "250", "60"), strict=True):
        monkeypatch.setenv(key, value)
    settings = Settings()
    assert settings.max_upload_size_bytes == 125
    assert settings.max_audio_upload_bytes == 250
    assert settings.max_audio_seconds == 60
    monkeypatch.setenv("MAX_AUDIO_SECONDS", "0")
    with pytest.raises(ValidationError):
        Settings()


def test_recorder_content_type() -> None:
    assert normalize_content_type(" Audio/WebM ;codecs=opus") == "audio/webm"
    assert normalize_content_type("audio/mp4") == "audio/mp4"
