"""Provider checks and bounded Whisper transcription."""

import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.adapters.transcription import (
    Source,
    Transcript,
    TranscriptionFailure,
    get_provider,
)
from app.adapters.transcription.whisper import Whisper
from app.config import Settings


@pytest.mark.asyncio
async def test_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRANSCRIPTION_PROVIDER", raising=False)
    assert await get_provider(Settings()).transcribe(Source(uuid4(), "", 10)) is None
    assert isinstance(get_provider(Settings(transcription_provider="whisper")), Whisper)
    with pytest.raises(ValidationError):
        Settings(storage_backend="local", transcription_provider="transcribe")
    monkeypatch.setenv("TRANSCRIPTION_PROVIDER", "unknown")
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
@pytest.mark.parametrize("status", [200, 503, 400])
async def test_whisper(
    tmp_path: Path, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    tone = tmp_path / "source.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=duration={1500 if status == 200 else 1}:sample_rate=16000",
            "-b:a",
            "32k",
            str(tone),
        ],
        check=True,
    )
    source = Source(uuid4(), str(tone), 1500000 if status == 200 else 1000)
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        assert request.url.path == "/v1/audio/transcriptions"
        assert b"verbose_json" in request.content
        return httpx.Response(
            status,
            json={
                "language": "en",
                "segments": [{"start": 0, "end": 1, "text": "Hello"}],
            },
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs),
    )
    provider = get_provider(Settings(transcription_provider="whisper"))
    if status == 200:
        transcript = await provider.transcribe(source)
        assert isinstance(transcript, Transcript)
        assert len(calls) == 3
        assert [s.start_ms for s in transcript.segments] == [0, 600000, 1200000]
    else:
        with pytest.raises(TranscriptionFailure) as failure:
            await provider.transcribe(source)
        assert failure.value.retryable == (status == 503)
    assert not list(Path(tempfile.gettempdir()).glob(f"{source.job_id}-*"))


@pytest.mark.asyncio
async def test_amazon(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock
    from botocore.exceptions import ClientError
    from app.adapters.transcription import PollAgain
    from app.adapters.transcription.amazon import boto3

    session = MagicMock()
    monkeypatch.setattr(boto3, "Session", session)
    # A real boto3 client is not a context manager; a spec'd mock rejects `with`.
    client = MagicMock(
        spec=[
            "transcribe_audio",
            "get_transcription_job",
            "start_transcription_job",
            "delete_transcription_job",
            "close",
        ]
    )
    session.return_value.client.return_value = client
    provider = get_provider(
        Settings(
            storage_backend="s3",
            s3_media_bucket="media",
            transcription_provider="transcribe",
        )
    )
    client.transcribe_audio.return_value = {
        "TranscriptResponse": {
            "Metadata": {"LanguageCode": "en"},
            "Results": {
                "Items": [
                    {
                        "StartTime": s,
                        "EndTime": e,
                        "SpeakerLabel": speaker,
                        "Content": "word",
                    }
                    for s, e, speaker in [
                        (0, 1, "a"),
                        (1, 2, "b"),
                        (4, 5, "b"),
                        (5, 33, "b"),
                        (33, 35, "b"),
                    ]
                ]
            },
        }
    }
    short = Source(uuid4(), "audio", 40000)
    result = await provider.transcribe(short)
    assert isinstance(result, Transcript)
    assert [s.start_ms for s in result.segments] == [0, 1000, 4000, 33000]
    assert result.segments[1].speaker == "speaker_2"
    client.transcribe_audio.side_effect = ClientError(
        {"Error": {"Code": "ThrottlingException"}}, "TranscribeAudio"
    )
    with pytest.raises(TranscriptionFailure) as error:
        await provider.transcribe(short)
    assert error.value.retryable
    assert error.value.detail == "ThrottlingException"
    long = Source(uuid4(), "audio", 5400000)
    client.get_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}
    }
    assert await provider.transcribe(long) == PollAgain(f"mosaic-{long.job_id}")


@pytest.mark.asyncio
async def test_tidy_windows_and_fallback() -> None:
    from unittest.mock import AsyncMock, patch
    from app.adapters.ai import GenerateResult, Usage
    from app.adapters.transcription import Segment
    from app.services.capture.recording import RecordingTidy

    lines = [
        Segment(start_ms=i, end_ms=i + 500, text="it was a yellow kitchen")
        for i in (0, 910000)
    ]
    tidy = RecordingTidy(lines, uuid4(), uuid4(), uuid4())
    generate = AsyncMock(
        side_effect=[
            GenerateResult(text, Usage(10, 5), "bedrock", "haiku")
            for text in ("It was a yellow kitchen.", "summary")
        ]
    )
    with patch("app.services.capture.recording.get_provider_registry") as registry:
        registry.return_value.get_llm_provider.return_value.generate = generate
        result = await tidy([])
        assert result.text == "It was a yellow kitchen.\n\nit was a yellow kitchen"
        assert len(result.usage) == 2
        registry.side_effect = ValueError
        assert (
            await tidy([])
        ).text == "it was a yellow kitchen\n\nit was a yellow kitchen"
