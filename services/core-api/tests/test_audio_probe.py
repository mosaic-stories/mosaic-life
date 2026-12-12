"""Integration checks using generated media, including browser-style WebM."""

import shutil
import subprocess
from pathlib import Path

import pytest

from app.services.audio_probe import InvalidAudio, probe_audio

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
        reason="requires the API image's audio tools",
    ),
]


@pytest.mark.parametrize("streaming", [True, False])
async def test_tone(tmp_path: Path, streaming: bool) -> None:
    path = tmp_path / "recording"
    args = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1"]
    if streaming:
        path.write_bytes(
            subprocess.check_output([*args, "-c:a", "libopus", "-f", "webm", "pipe:1"])
        )
    else:
        subprocess.run([*args, "-f", "wav", str(path)], check=True)
    info = await probe_audio(str(path))
    assert (info.audio_streams, info.video_streams) == (1, 0)
    assert info.codec == ("opus" if streaming else "pcm_s16le")
    assert info.duration_ms == pytest.approx(1000, abs=30)


async def test_text_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "fake.mp3"
    path.write_text("this is not a recording")
    with pytest.raises(InvalidAudio):
        await probe_audio(str(path))
