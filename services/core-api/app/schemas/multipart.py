"""Experimental recording and upload contract."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class Consent(BaseModel):
    version: int = Field(strict=True)
    basis: Literal["knows", "deceased"]


class RecordingOptions(BaseModel):
    version: int
    knows: str
    deceased: str
    max_audio_seconds: int
    max_audio_upload_bytes: int
    allowed_audio_types: tuple[str, ...]


class MultipartUpload(BaseModel):
    media_id: UUID
    mode: Literal["parts"]
    part_size: int
    part_count: int
    expires_at: datetime


class SignParts(BaseModel):
    part_numbers: list[int] = Field(min_length=1, max_length=20)


class SignedPart(BaseModel):
    number: int
    url: str


class SignedParts(BaseModel):
    parts: list[SignedPart]


class PartTag(BaseModel):
    number: int
    etag: str = Field(min_length=1, max_length=256)


class CompleteParts(BaseModel):
    parts: list[PartTag] = Field(min_length=1, max_length=10000)


class ReceivedPart(PartTag):
    size: int


class UploadProgress(BaseModel):
    part_size: int
    part_count: int
    received: list[ReceivedPart]
    expires_at: datetime
