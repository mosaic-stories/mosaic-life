"""Transcription boundary shared by hosted and self-hosted instances."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, Field

from ...config import Settings, get_settings


class Segment(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str
    speaker: str | None = None


@dataclass(frozen=True)
class Transcript:
    provider: str
    model: str
    language: str | None
    segments: list[Segment]
    audio_seconds: float

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.segments)


@dataclass(frozen=True)
class Source:
    job_id: UUID
    location: str
    duration_ms: int


@dataclass(frozen=True)
class PollAgain:
    name: str


class TranscriptionFailure(Exception):
    def __init__(self, *, retryable: bool = False, detail: str | None = None):
        super().__init__(detail)
        self.retryable = retryable
        # The underlying error (an AWS error code or exception type), for logs.
        self.detail = detail


class TranscriptionProvider(Protocol):
    async def transcribe(self, source: Source) -> Transcript | PollAgain | None: ...


class Disabled:
    async def transcribe(self, source: Source) -> None:
        return None


def get_provider(settings: Settings | None = None) -> TranscriptionProvider:
    config = settings or get_settings()
    if config.transcription_provider == "whisper":
        from .whisper import Whisper

        return Whisper(config)
    if config.transcription_provider == "transcribe":
        from .amazon import Amazon

        return Amazon(config)
    return Disabled()
