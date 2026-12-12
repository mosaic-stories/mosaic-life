"""Synchronous and batch Amazon Transcribe, normalized to timed lines."""

import asyncio
from contextlib import closing
from typing import Any

import boto3  # type: ignore[import-untyped]
import httpx
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import BotoCoreError, ClientError  # type: ignore[import-untyped]
from opentelemetry import trace

from ...config import Settings
from ..storage import get_storage_adapter, audio_source
from . import PollAgain, Segment, Source, Transcript, TranscriptionFailure

tracer = trace.get_tracer("core-api.transcription")


def segments(items: list[dict[str, Any]], duration: int) -> list[Segment]:
    """Sync items use PascalCase, batch uses lower-case alternatives."""
    lines: list[Segment] = []
    labels: dict[str, str] = {}
    for item in items:
        word = item.get("Content") or item.get("alternatives", [{}])[0].get(
            "content", ""
        )
        if not word:
            continue
        if item.get("type") == "punctuation" or word in ".,?!:;":
            if lines:
                lines[-1].text += word
            continue
        start = max(
            0, round(float(item.get("StartTime", item.get("start_time", 0))) * 1000)
        )
        end = min(
            duration, round(float(item.get("EndTime", item.get("end_time", 0))) * 1000)
        )
        if end <= start:
            continue
        raw = item.get("SpeakerLabel") or item.get("speaker_label")
        speaker = labels.setdefault(raw, f"speaker_{len(labels) + 1}") if raw else None
        if (
            not lines
            or lines[-1].speaker != speaker
            or start - lines[-1].end_ms > 1500
            or end - lines[-1].start_ms > 30000
        ):
            lines.append(
                Segment(start_ms=start, end_ms=end, text=word, speaker=speaker)
            )
        else:
            lines[-1].end_ms = end
            lines[-1].text += " " + word
    return lines


def _inline_mp3(path: str) -> bytes:
    import subprocess

    url = audio_source(get_storage_adapter(), path)
    try:
        return subprocess.check_output(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "1",
                "-protocol_whitelist",
                "http,https,tcp,tls",
                "-format_whitelist",
                "matroska,webm,ogg,mov,mp4,m4a,3gp,3g2,mj2,aac,mp3,wav,flac",
                "-i",
                url,
                "-map",
                "0:a:0",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-b:a",
                "32k",
                "-f",
                "mp3",
                "pipe:1",
            ],
            timeout=240,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.SubprocessError:
        raise TranscriptionFailure from None


class Amazon:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def transcribe(self, source: Source) -> Transcript | PollAgain:
        mode = "sync" if source.duration_ms <= 3600000 else "batch"
        with tracer.start_as_current_span(
            "transcription.request", attributes={"provider": "transcribe", "mode": mode}
        ):
            try:
                return await asyncio.to_thread(self._request, source, mode)
            except ClientError as exc:
                error = exc.response["Error"]["Code"]
                raise TranscriptionFailure(
                    retryable=error
                    in {
                        "LimitExceededException",
                        "Throttling",
                        "ThrottlingException",
                        "InternalFailureException",
                        "ServiceUnavailableException",
                        "ConflictException",
                    }
                    or exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
                    >= 500,
                    detail=error,
                ) from None
            except (BotoCoreError, httpx.HTTPError, TimeoutError) as exc:  # fmt: skip
                raise TranscriptionFailure(
                    retryable=True, detail=type(exc).__name__
                ) from None
            except (KeyError, ValueError, TypeError) as exc:  # fmt: skip
                raise TranscriptionFailure(detail=type(exc).__name__) from None

    def _request(self, source: Source, mode: str) -> Transcript | PollAgain:
        uri = f"s3://{self.settings.s3_media_bucket}/{source.location}"
        media = {"MediaFileUri": uri}
        with closing(
            boto3.Session().client(
                "transcribe",
                region_name=self.settings.aws_region,
                config=Config(read_timeout=900, retries={"total_max_attempts": 1}),
            )
        ) as client:
            if mode == "sync":
                options = {
                    "LanguageDetectionMode": "IDENTIFY_LANGUAGE",
                    "ShowSpeakerLabels": True,
                    "MaxSpeakerLabels": 10,
                }
                try:
                    result = client.transcribe_audio(Media=media, **options)
                except ClientError as exc:
                    if (
                        exc.response["Error"]["Code"] != "BadRequestException"
                        or "format" not in exc.response["Error"]["Message"].lower()
                    ):
                        raise
                    result = client.transcribe_audio(
                        Media={"MediaBytes": _inline_mp3(source.location)}, **options
                    )
                body = result["TranscriptResponse"]
                return Transcript(
                    "transcribe",
                    "transcribe-sync",
                    body["Metadata"].get("LanguageCode"),
                    segments(body["Results"]["Items"], source.duration_ms),
                    source.duration_ms / 1000,
                )
            name = f"mosaic-{source.job_id}"
            try:
                job = client.get_transcription_job(TranscriptionJobName=name)[
                    "TranscriptionJob"
                ]
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in {
                    "BadRequestException",
                    "NotFoundException",
                }:
                    raise
                client.start_transcription_job(
                    TranscriptionJobName=name,
                    Media=media,
                    IdentifyLanguage=True,
                    Settings={"ShowSpeakerLabels": True, "MaxSpeakerLabels": 10},
                )
                return PollAgain(name)
            if job["TranscriptionJobStatus"] in {"QUEUED", "IN_PROGRESS"}:
                return PollAgain(name)
            if job["TranscriptionJobStatus"] != "COMPLETED":
                client.delete_transcription_job(TranscriptionJobName=name)
                raise TranscriptionFailure
            url = job["Transcript"]["TranscriptFileUri"]
            response = httpx.get(url, timeout=60)
            response.raise_for_status()
            lines = segments(response.json()["results"]["items"], source.duration_ms)
            client.delete_transcription_job(TranscriptionJobName=name)
            return Transcript(
                "transcribe",
                "transcribe-batch",
                job.get("LanguageCode"),
                lines,
                source.duration_ms / 1000,
            )
