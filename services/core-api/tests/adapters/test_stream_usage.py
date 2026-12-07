"""Streaming adapters report the usage the provider sent (design D8, option a)."""

import json
from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import AsyncMock, Mock, call, patch

import pytest

from app.adapters.bedrock import BedrockAdapter
from app.adapters.litellm import LiteLLMAdapter
from app.adapters.openai import OpenAIProvider

MESSAGES = [{"role": "user", "content": "Hi"}]


def _async_cm(value: Any) -> AsyncMock:
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=value)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm


def _sse_client(lines: list[str]) -> Mock:
    async def aiter_lines() -> AsyncGenerator[str, None]:
        for line in lines:
            yield line

    response = Mock(status_code=200)
    response.aiter_lines = aiter_lines
    client = Mock()
    client.stream = Mock(return_value=_async_cm(response))
    return client


OPENAI_STYLE_LINES = [
    'data: {"choices":[{"delta":{"content":"Hello"}}],"usage":null}',
    'data: {"choices":[{"delta":{"content":" world"}}],"usage":null}',
    'data: {"choices":[],"usage":{"prompt_tokens":21,"completion_tokens":5}}',
    "data: [DONE]",
]


class TestBedrockStreamUsage:
    @staticmethod
    def _client(events: list[dict[str, Any]]) -> AsyncMock:
        async def stream() -> AsyncGenerator[dict[str, Any], None]:
            for event in events:
                yield event

        client = AsyncMock()
        client.converse_stream = AsyncMock(return_value={"stream": stream()})
        return client

    @pytest.mark.asyncio
    async def test_reports_input_and_output_tokens(self) -> None:
        adapter = BedrockAdapter()
        client = self._client(
            [
                {"contentBlockDelta": {"delta": {"text": "Hello"}}},
                {"messageStop": {"stopReason": "end_turn"}},
                {"metadata": {"usage": {"inputTokens": 120, "outputTokens": 9}}},
            ]
        )
        with (
            patch.object(adapter, "_get_client", return_value=_async_cm(client)),
            patch("app.adapters.bedrock.report_usage") as report,
        ):
            chunks = [
                c
                async for c in adapter.stream_generate(
                    MESSAGES, "sys", "us.anthropic.claude-sonnet-5-5"
                )
            ]

        assert chunks == ["Hello"]
        report.assert_called_once_with(
            "bedrock", "us.anthropic.claude-sonnet-5-5", 120, 9
        )

    @pytest.mark.asyncio
    async def test_no_usage_event_reports_nothing(self) -> None:
        adapter = BedrockAdapter()
        client = self._client([{"contentBlockDelta": {"delta": {"text": "Hi"}}}])
        with (
            patch.object(adapter, "_get_client", return_value=_async_cm(client)),
            patch("app.adapters.bedrock.report_usage") as report,
        ):
            _ = [c async for c in adapter.stream_generate(MESSAGES, "sys", "raw-id")]

        report.assert_not_called()

    @pytest.mark.asyncio
    async def test_embeddings_report_input_tokens_per_call(self) -> None:
        adapter = BedrockAdapter()

        async def invoke_model(**_: Any) -> dict[str, Any]:
            body = AsyncMock()
            body.read.return_value = json.dumps(
                {"embedding": [0.1, 0.2], "inputTextTokenCount": 4}
            ).encode()
            return {"body": body}

        client = AsyncMock()
        client.invoke_model = invoke_model
        with (
            patch.object(adapter, "_get_client", return_value=_async_cm(client)),
            patch("app.adapters.bedrock.report_usage") as report,
        ):
            await adapter.embed_texts(["one", "two"], model_id="raw-embed")

        report.assert_called_once_with("bedrock", "raw-embed", 8, None)


class TestLiteLLMStreamUsage:
    @pytest.mark.asyncio
    async def test_requests_and_reports_usage(self) -> None:
        adapter = LiteLLMAdapter(base_url="http://litellm:4000", api_key="k")
        client = _sse_client(OPENAI_STYLE_LINES)
        with (
            patch.object(adapter, "_client", return_value=_async_cm(client)),
            patch("app.adapters.litellm.report_usage") as report,
        ):
            chunks = [
                c async for c in adapter.stream_generate(MESSAGES, "sys", "model-a")
            ]

        assert chunks == ["Hello", " world"]
        payload = client.stream.call_args.kwargs["json"]
        assert payload["stream_options"] == {"include_usage": True}
        report.assert_called_once_with("litellm", "model-a", 21, 5)

    @pytest.mark.asyncio
    async def test_stream_without_usage_reports_nothing(self) -> None:
        adapter = LiteLLMAdapter(base_url="http://litellm:4000", api_key="k")
        client = _sse_client(
            ['data: {"choices":[{"delta":{"content":"Hi"}}]}', "data: [DONE]"]
        )
        with (
            patch.object(adapter, "_client", return_value=_async_cm(client)),
            patch("app.adapters.litellm.report_usage") as report,
        ):
            _ = [c async for c in adapter.stream_generate(MESSAGES, "sys", "m")]

        report.assert_not_called()

    @pytest.mark.asyncio
    async def test_embeddings_report_prompt_tokens(self) -> None:
        adapter = LiteLLMAdapter(base_url="http://litellm:4000", api_key="k")
        response = Mock(status_code=200)
        response.json.return_value = {
            "data": [{"embedding": [0.1]}],
            "usage": {"prompt_tokens": 6},
        }
        client = Mock()
        client.post = AsyncMock(return_value=response)
        with (
            patch.object(adapter, "_client", return_value=_async_cm(client)),
            patch("app.adapters.litellm.report_usage") as report,
        ):
            await adapter.embed_texts(["x"], model_id="embed-m")

        report.assert_called_once_with("litellm", "embed-m", 6, None)


class TestOpenAIStreamUsage:
    @pytest.fixture
    def provider(self) -> OpenAIProvider:
        return OpenAIProvider(api_key="k", default_chat_model="gpt-4o-mini")

    @pytest.mark.asyncio
    async def test_requests_and_reports_usage(self, provider: OpenAIProvider) -> None:
        client = _sse_client(OPENAI_STYLE_LINES)
        with (
            patch.object(provider, "_client", return_value=_async_cm(client)),
            patch("app.adapters.openai.report_usage") as report,
        ):
            chunks = [
                c
                async for c in provider.stream_generate(MESSAGES, "sys", "gpt-4o-mini")
            ]

        assert chunks == ["Hello", " world"]
        payload = client.stream.call_args.kwargs["json"]
        assert payload["stream_options"] == {"include_usage": True}
        assert report.call_args_list == [call("openai", "gpt-4o-mini", 21, 5)]

    @pytest.mark.asyncio
    async def test_embeddings_report_prompt_tokens(
        self, provider: OpenAIProvider
    ) -> None:
        response = Mock(status_code=200)
        response.json.return_value = {
            "data": [{"embedding": [0.1]}],
            "usage": {"prompt_tokens": 3, "total_tokens": 3},
        }
        client = Mock()
        client.post = AsyncMock(return_value=response)
        with (
            patch.object(provider, "_client", return_value=_async_cm(client)),
            patch("app.adapters.openai.report_usage") as report,
        ):
            await provider.embed_texts(["x"], model_id="text-embedding-3-small")

        report.assert_called_once_with("openai", "text-embedding-3-small", 3, None)

    @pytest.mark.asyncio
    async def test_generate_does_not_report(self, provider: OpenAIProvider) -> None:
        """``generate`` callers (page reading) record usage themselves."""
        from app.adapters.ai import GenerateMessage, TextPart

        response = Mock(status_code=200)
        response.json.return_value = {
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
        client = Mock()
        client.post = AsyncMock(return_value=response)
        with (
            patch.object(provider, "_client", return_value=_async_cm(client)),
            patch("app.adapters.openai.report_usage") as report,
        ):
            await provider.generate(
                [GenerateMessage(role="user", content=[TextPart("hi")])], "sys", ""
            )

        report.assert_not_called()
