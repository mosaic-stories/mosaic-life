"""Request and response bodies for the World API app-state routes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

StateScope = Literal["shared", "me"]


class AppStateWrite(BaseModel):
    """The document to store. ``value`` is any JSON the server never interprets."""

    value: Any = Field(description="Any JSON value, at most 64 KiB serialized")


class AppStateMeta(BaseModel):
    """A document without its value."""

    scope: StateScope
    key: str
    version: int
    updated_at: datetime


class AppStateDocument(AppStateMeta):
    value: Any


class AppStateList(BaseModel):
    items: list[AppStateMeta]
