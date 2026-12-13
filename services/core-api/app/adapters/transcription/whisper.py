"""Whisper-compatible speech recognition in bounded ten-minute chunks."""

import asyncio
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from opentelemetry import trace
from pydantic import BaseModel

from ...config import Settings
from . import Segment, Source, Transcript, TranscriptionFailure

tracer = trace.get_tracer("core-api.transcription")


class _Line(BaseModel):
    start: float
    end: float
    text: str


class _Result(BaseModel):
    language: str | None = None
    segments: list[_Line]


async def split(source: Source, directory: Path) -> list[Path]:
    protocols = (
        "http,https,tcp,tls"
        if urlsplit(source.location).scheme in ("http", "https")
        else "file"
    )
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "1",
        "-protocol_whitelist",
        protocols,
        "-format_whitelist",
        "matroska,webm,ogg,mov,mp4,m4a,3gp,3g2,mj2,aac,mp3,wav,flac",
        "-i",
        source.location,
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "32k",
        "-threads",
        "1",
        "-f",
        "segment",
        "-segment_time",
        "600",
        "-reset_timestamps",
        "1",
        str(directory / "%05d.mp3"),
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    files = sorted(directory.glob("*.mp3"))
    if code or not files:
        raise TranscriptionFailure(retryable=True)
    return files


class Whisper:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def transcribe(self, source: Source) -> Transcript:
        key = self.settings.transcription_whisper_api_key
        endpoint = (
            self.settings.transcription_whisper_base_url.rstrip("/")
            + "/v1/audio/transcriptions"
        )
        model = self.settings.transcription_whisper_model
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        segments: list[Segment] = []
        language = None
        with tempfile.TemporaryDirectory(prefix=f"{source.job_id}-") as tmp:
            parts = await split(source, Path(tmp))
            async with httpx.AsyncClient(headers=headers, timeout=300) as client:
                for index, part in enumerate(parts):
                    offset = index * 600000
                    if offset >= source.duration_ms:
                        break
                    with tracer.start_as_current_span(
                        "transcription.request",
                        attributes={"provider": "whisper", "mode": "part"},
                    ):
                        try:
                            with part.open("rb") as stream:
                                response = await client.post(
                                    endpoint,
                                    files={"file": ("audio.mp3", stream, "audio/mpeg")},
                                    data={
                                        "model": model,
                                        "response_format": "verbose_json",
                                        "timestamp_granularities[]": "segment",
                                    },
                                )
                            if response.is_error:
                                raise TranscriptionFailure(
                                    retryable=response.status_code in (408, 429)
                                    or response.status_code >= 500
                                )
                            result = _Result.model_validate_json(response.content)
                        except httpx.RequestError:
                            raise TranscriptionFailure(retryable=True) from None
                        except ValueError:
                            raise TranscriptionFailure from None
                    language = language or result.language
                    for line in result.segments:
                        start = max(offset, offset + round(line.start * 1000))
                        end = min(source.duration_ms, offset + round(line.end * 1000))
                        if end > start and line.text.strip():
                            segments.append(
                                Segment(
                                    start_ms=start, end_ms=end, text=line.text.strip()
                                )
                            )
        return Transcript(
            "whisper", model, language, segments, source.duration_ms / 1000
        )
