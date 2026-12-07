"""AI provider abstractions.

This module defines protocol interfaces used by routes/services so provider
implementations can be swapped without business-logic changes.
"""

import base64
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from ..models.ai import AIMessage
    from ..adapters.storytelling import PreparedStoryTurn
    from ..schemas.retrieval import ChunkResult


class AIProviderError(Exception):
    """Standard error envelope for AI provider operations."""

    def __init__(
        self,
        message: str,
        retryable: bool = False,
        code: str = "unknown",
        provider: str | None = None,
        operation: str | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.code = code
        self.provider = provider
        self.operation = operation


@dataclass(frozen=True)
class TextPart:
    """A run of text in a message."""

    text: str


@dataclass(frozen=True)
class ImagePart:
    """An image in a message, as raw bytes with its media type (``image/jpeg``)."""

    data: bytes
    media_type: str


@dataclass(frozen=True)
class GenerateMessage:
    """One turn passed to ``LLMProvider.generate``, made of text and image parts."""

    role: Literal["user", "assistant"]
    content: list[TextPart | ImagePart] = field(default_factory=list)


@dataclass(frozen=True)
class Usage:
    """Tokens reported by the provider for one call. ``None`` when not reported."""

    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class GenerateResult:
    """The outcome of one non-streaming model call.

    ``model`` is the resolved model id the provider ran, not the requested alias.
    """

    text: str
    usage: Usage
    provider: str
    model: str
    stop_reason: str | None = None


def to_openai_chat_messages(
    system_prompt: str, messages: list[GenerateMessage]
) -> list[dict[str, Any]]:
    """Build OpenAI-style chat messages from multi-part messages.

    Text-only turns use a plain string; turns with images use content parts, the
    images as base64 ``data:`` URLs under ``image_url``.
    """
    chat: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for msg in messages:
        if all(isinstance(part, TextPart) for part in msg.content):
            text = "\n\n".join(
                part.text for part in msg.content if isinstance(part, TextPart)
            )
            chat.append({"role": msg.role, "content": text})
            continue
        parts: list[dict[str, Any]] = []
        for part in msg.content:
            if isinstance(part, TextPart):
                parts.append({"type": "text", "text": part.text})
            else:
                encoded = base64.b64encode(part.data).decode("ascii")
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{part.media_type};base64,{encoded}"
                        },
                    }
                )
        chat.append({"role": msg.role, "content": parts})
    return chat


def parse_openai_chat_result(
    data: dict[str, Any], *, provider: str, model: str
) -> GenerateResult:
    """Read text, usage and finish reason from a non-streaming chat completion."""
    choices = data.get("choices") or []
    first = choices[0] if choices else {}
    content = (first.get("message") or {}).get("content")
    usage = data.get("usage") or {}
    return GenerateResult(
        text=content if isinstance(content, str) else "",
        usage=Usage(
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        ),
        provider=provider,
        model=model,
        stop_reason=first.get("finish_reason"),
    )


class LLMProvider(Protocol):
    """Protocol for LLM generation/streaming."""

    # Whether ``generate`` accepts ``ImagePart`` content.
    supports_images: bool

    async def generate(
        self,
        messages: list[GenerateMessage],
        system_prompt: str,
        model_id: str,
        max_tokens: int = 1024,
    ) -> GenerateResult: ...

    def stream_generate(
        self,
        messages: list[dict[str, str]],
        system_prompt: str,
        model_id: str,
        max_tokens: int = 1024,
        guardrail_id: str | None = None,
        guardrail_version: str | None = None,
    ) -> AsyncGenerator[str, None]: ...


class EmbeddingProvider(Protocol):
    """Protocol for embedding generation."""

    async def embed_texts(
        self,
        texts: list[str],
        model_id: str = "titan-embed-text-v2",
        dimensions: int = 1024,
    ) -> list[list[float]]: ...


class VectorStore(Protocol):
    """Protocol for vector storage and retrieval operations."""

    async def store_chunks(
        self,
        db: "AsyncSession",
        story_id: "UUID",
        chunks: list[tuple[str, list[float]]],
        legacy_id: "UUID",
        visibility: str,
        author_id: "UUID",
    ) -> int: ...

    async def delete_chunks_for_story(
        self,
        db: "AsyncSession",
        story_id: "UUID",
    ) -> int: ...

    async def retrieve_context(
        self,
        db: "AsyncSession",
        query: str,
        legacy_id: "UUID",
        user_id: "UUID",
        top_k: int = 5,
    ) -> list["ChunkResult"]: ...


class AgentMemory(Protocol):
    """Protocol for conversation memory access and persistence."""

    async def get_context_messages(
        self,
        db: "AsyncSession",
        conversation_id: "UUID",
    ) -> list[dict[str, str]]: ...

    async def save_message(
        self,
        db: "AsyncSession",
        conversation_id: "UUID",
        role: str,
        content: str,
        token_count: int | None = None,
        blocked: bool = False,
    ) -> "AIMessage": ...

    async def mark_message_blocked(
        self,
        db: "AsyncSession",
        message_id: "UUID",
    ) -> None: ...


class ContentGuardrail(Protocol):
    """Protocol for provider-specific guardrail configuration."""

    def get_bedrock_guardrail(self) -> tuple[str | None, str | None]: ...


class StorytellingAgent(Protocol):
    """Protocol for orchestrating AI storytelling chat turns."""

    async def prepare_turn(
        self,
        db: "AsyncSession",
        conversation_id: "UUID",
        user_id: "UUID",
        user_query: str,
        legacy_id: "UUID",
        persona_id: str,
        legacy_name: str,
        top_k: int = 5,
    ) -> "PreparedStoryTurn": ...

    def stream_response(
        self,
        turn: "PreparedStoryTurn",
        model_id: str,
        max_tokens: int,
    ) -> AsyncGenerator[str, None]: ...

    async def save_assistant_message(
        self,
        db: "AsyncSession",
        conversation_id: "UUID",
        content: str,
        token_count: int | None = None,
    ) -> "AIMessage": ...


def get_llm_provider(region: str | None = None) -> LLMProvider:
    """Compatibility wrapper returning configured LLM provider."""
    from ..providers.registry import get_provider_registry

    return get_provider_registry().get_llm_provider(region=region)


def get_embedding_provider(region: str | None = None) -> EmbeddingProvider:
    """Compatibility wrapper returning configured embedding provider."""
    from ..providers.registry import get_provider_registry

    return get_provider_registry().get_embedding_provider(region=region)
