"""Tests for OpenAI provider adapter."""

from unittest.mock import AsyncMock, patch

from unittest.mock import Mock

import pytest

from app.adapters.ai import AIProviderError, GenerateMessage, ImagePart, TextPart
from app.adapters.openai import OpenAIProvider
from app.adapters.telemetry import AI_MODEL, AI_OPERATION, AI_PROVIDER


class TestOpenAIProvider:
    """Tests for OpenAIProvider."""

    @pytest.fixture
    def provider(self) -> OpenAIProvider:
        return OpenAIProvider(
            api_key="test-key",
            base_url="https://api.openai.com/v1",
            default_chat_model="gpt-4o-mini",
            default_embedding_model="text-embedding-3-small",
        )

    @pytest.mark.asyncio
    async def test_stream_generate_yields_chunks(
        self, provider: OpenAIProvider
    ) -> None:
        """Streaming response should yield content deltas."""

        async def mock_lines():
            lines = [
                'data: {"choices":[{"delta":{"content":"Hello"}}]}',
                'data: {"choices":[{"delta":{"content":" world"}}]}',
                "data: [DONE]",
            ]
            for line in lines:
                yield line

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.aiter_lines = mock_lines

        mock_stream_cm = AsyncMock()
        mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
        mock_stream_cm.__aexit__ = AsyncMock(return_value=None)

        mock_client = Mock()
        mock_client.stream = Mock(return_value=mock_stream_cm)

        mock_client_cm = AsyncMock()
        mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(provider, "_client", return_value=mock_client_cm):
            chunks = []
            async for chunk in provider.stream_generate(
                messages=[{"role": "user", "content": "Hi"}],
                system_prompt="You are helpful",
                model_id="gpt-4o-mini",
            ):
                chunks.append(chunk)

        assert chunks == ["Hello", " world"]

    @pytest.mark.asyncio
    async def test_embed_texts_returns_embeddings(
        self, provider: OpenAIProvider
    ) -> None:
        """Embeddings endpoint response should parse into vectors."""

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {"embedding": [0.1, 0.2, 0.3]},
                {"embedding": [0.4, 0.5, 0.6]},
            ]
        }

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        mock_client_cm = AsyncMock()
        mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(provider, "_client", return_value=mock_client_cm):
            vectors = await provider.embed_texts(["one", "two"])

        assert vectors == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]

    @pytest.mark.asyncio
    async def test_embed_texts_raises_provider_error_on_http_failure(
        self,
        provider: OpenAIProvider,
    ) -> None:
        """HTTP failure should raise AIProviderError."""

        mock_response = Mock()
        mock_response.status_code = 429
        mock_response.json.return_value = {"error": {"message": "Rate limited"}}
        mock_response.text = ""

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        mock_client_cm = AsyncMock()
        mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(provider, "_client", return_value=mock_client_cm):
            with pytest.raises(AIProviderError) as exc:
                await provider.embed_texts(["one"])

        assert exc.value.retryable is True
        assert "Rate limited" in exc.value.message
        assert exc.value.code == "rate_limit"
        assert exc.value.provider == "openai"
        assert exc.value.operation == "embed_texts"

    @pytest.mark.asyncio
    async def test_stream_generate_emits_normalized_telemetry(
        self, provider: OpenAIProvider
    ) -> None:
        """Streaming path should emit shared telemetry keys."""

        async def mock_lines():
            lines = [
                'data: {"choices":[{"delta":{"content":"Hello"}}]}',
                "data: [DONE]",
            ]
            for line in lines:
                yield line

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.aiter_lines = mock_lines

        mock_stream_cm = AsyncMock()
        mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
        mock_stream_cm.__aexit__ = AsyncMock(return_value=None)

        mock_client = Mock()
        mock_client.stream = Mock(return_value=mock_stream_cm)

        mock_client_cm = AsyncMock()
        mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client_cm.__aexit__ = AsyncMock(return_value=None)

        mock_span = Mock()
        mock_span_cm = Mock()
        mock_span_cm.__enter__ = Mock(return_value=mock_span)
        mock_span_cm.__exit__ = Mock(return_value=None)

        with (
            patch.object(provider, "_client", return_value=mock_client_cm),
            patch(
                "app.adapters.openai.tracer.start_as_current_span",
                return_value=mock_span_cm,
            ),
        ):
            chunks = []
            async for chunk in provider.stream_generate(
                messages=[{"role": "user", "content": "Hi"}],
                system_prompt="You are helpful",
                model_id="gpt-4o-mini",
            ):
                chunks.append(chunk)

        assert chunks == ["Hello"]
        mock_span.set_attribute.assert_any_call(AI_PROVIDER, "openai")
        mock_span.set_attribute.assert_any_call(AI_OPERATION, "stream_generate")
        mock_span.set_attribute.assert_any_call(AI_MODEL, "gpt-4o-mini")


class TestOpenAIMetricsRecording:
    """Tests for Prometheus metrics recording in OpenAI adapter."""

    @pytest.fixture
    def provider(self) -> OpenAIProvider:
        return OpenAIProvider(api_key="test-key")

    @pytest.mark.asyncio
    async def test_stream_generate_records_duration_metric(
        self, provider: OpenAIProvider
    ) -> None:
        """Test that stream_generate records AI request duration metric."""

        async def mock_lines():
            lines = [
                'data: {"choices":[{"delta":{"content":"Hi"}}]}',
                "data: [DONE]",
            ]
            for line in lines:
                yield line

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.aiter_lines = mock_lines

        mock_stream_cm = AsyncMock()
        mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
        mock_stream_cm.__aexit__ = AsyncMock(return_value=None)

        mock_client = Mock()
        mock_client.stream = Mock(return_value=mock_stream_cm)

        mock_client_cm = AsyncMock()
        mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client_cm.__aexit__ = AsyncMock(return_value=None)

        with (
            patch.object(provider, "_client", return_value=mock_client_cm),
            patch("app.adapters.openai.AI_REQUEST_DURATION") as mock_hist,
        ):
            async for _ in provider.stream_generate(
                messages=[{"role": "user", "content": "Hi"}],
                system_prompt="You are helpful.",
                model_id="gpt-4o-mini",
            ):
                pass

            mock_hist.labels.assert_called_once_with(
                provider="openai",
                model="gpt-4o-mini",
                operation="stream_generate",
                persona_id="",
            )
            mock_hist.labels.return_value.observe.assert_called_once()

    @pytest.mark.asyncio
    async def test_embed_texts_records_embedding_duration(
        self, provider: OpenAIProvider
    ) -> None:
        """Test that embed_texts records embedding duration metric."""

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"data": [{"embedding": [0.1] * 1024}]}

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        mock_client_cm = AsyncMock()
        mock_client_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client_cm.__aexit__ = AsyncMock(return_value=None)

        with (
            patch.object(provider, "_client", return_value=mock_client_cm),
            patch("app.adapters.openai.AI_EMBEDDING_DURATION") as mock_hist,
        ):
            await provider.embed_texts(["Hello"])

            mock_hist.labels.assert_called_once_with(
                provider="openai",
                model="text-embedding-3-small",
            )
            mock_hist.labels.return_value.observe.assert_called_once()


class TestOpenAIGenerate:
    """Tests for the non-streaming, image-capable ``generate`` call."""

    @pytest.fixture
    def provider(self) -> OpenAIProvider:
        return OpenAIProvider(
            api_key="test-key",
            base_url="https://api.openai.com/v1",
            default_chat_model="gpt-4o-mini",
            default_embedding_model="text-embedding-3-small",
        )

    @staticmethod
    def _stub(provider: OpenAIProvider, response: Mock):
        client = AsyncMock()
        client.post = AsyncMock(return_value=response)
        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)
        return client, patch.object(provider, "_client", return_value=client_cm)

    @staticmethod
    def _ok(text: str = "Dear Anna") -> Mock:
        response = Mock(status_code=200)
        response.json.return_value = {
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 7},
        }
        return response

    def test_supports_images(self, provider: OpenAIProvider) -> None:
        assert provider.supports_images is True

    @pytest.mark.asyncio
    async def test_generate_text_only(self, provider: OpenAIProvider) -> None:
        client, ctx = self._stub(provider, self._ok("Hello there"))

        with ctx:
            result = await provider.generate(
                [GenerateMessage("user", [TextPart("Hi")])],
                "Be brief.",
                "us.anthropic.claude-sonnet-5-5",
                max_tokens=256,
            )

        assert result.text == "Hello there"
        assert result.provider == "openai"
        # A Bedrock-style alias falls back to the configured chat model.
        assert result.model == "gpt-4o-mini"
        assert client.post.call_args.args[0] == "/chat/completions"
        payload = client.post.call_args.kwargs["json"]
        assert payload["model"] == "gpt-4o-mini"
        assert payload["max_tokens"] == 256
        assert "stream" not in payload
        assert payload["messages"] == [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Hi"},
        ]

    @pytest.mark.asyncio
    async def test_generate_text_and_two_images_use_data_urls(
        self, provider: OpenAIProvider
    ) -> None:
        import base64

        client, ctx = self._stub(provider, self._ok())
        one, two = b"\xff\xd8one", b"\x89PNGtwo"

        with ctx:
            await provider.generate(
                [
                    GenerateMessage(
                        "user",
                        [
                            TextPart("Transcribe."),
                            ImagePart(one, "image/jpeg"),
                            ImagePart(two, "image/png"),
                        ],
                    )
                ],
                "sys",
                "gpt-4o",
            )

        payload = client.post.call_args.kwargs["json"]
        assert payload["model"] == "gpt-4o"
        assert payload["messages"][1]["content"] == [
            {"type": "text", "text": "Transcribe."},
            {
                "type": "image_url",
                "image_url": {
                    "url": "data:image/jpeg;base64," + base64.b64encode(one).decode()
                },
            },
            {
                "type": "image_url",
                "image_url": {
                    "url": "data:image/png;base64," + base64.b64encode(two).decode()
                },
            },
        ]

    @pytest.mark.asyncio
    async def test_generate_maps_usage(self, provider: OpenAIProvider) -> None:
        _, ctx = self._stub(provider, self._ok())

        with ctx:
            result = await provider.generate(
                [GenerateMessage("user", [TextPart("Hi")])], "sys", "gpt-4o"
            )

        assert result.usage.input_tokens == 120
        assert result.usage.output_tokens == 7
        assert result.stop_reason == "stop"

    @pytest.mark.asyncio
    async def test_generate_rate_limit_is_retryable(
        self, provider: OpenAIProvider
    ) -> None:
        response = Mock(status_code=429, text="Rate limited")
        response.json.return_value = {"error": {"message": "Rate limited"}}
        _, ctx = self._stub(provider, response)

        with ctx:
            with pytest.raises(AIProviderError) as exc:
                await provider.generate(
                    [GenerateMessage("user", [TextPart("Hi")])], "sys", "gpt-4o"
                )

        assert exc.value.code == "rate_limit"
        assert exc.value.retryable is True
        assert exc.value.provider == "openai"
        assert exc.value.operation == "generate"
