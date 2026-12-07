"""Tests for LiteLLM adapter."""

from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.adapters.ai import AIProviderError


class TestLiteLLMAdapter:
    """Tests for LiteLLMAdapter."""

    def _make_adapter(self):
        from app.adapters.litellm import LiteLLMAdapter

        return LiteLLMAdapter(
            base_url="http://litellm:4000",
            api_key="sk-test-key",
        )

    def test_adapter_initializes(self) -> None:
        """Test adapter initializes with base_url and api_key."""
        adapter = self._make_adapter()
        assert adapter.base_url == "http://litellm:4000"
        assert adapter.api_key == "sk-test-key"

    @pytest.mark.asyncio
    async def test_stream_generate_yields_chunks(self) -> None:
        """Test stream_generate yields content chunks from SSE."""
        adapter = self._make_adapter()

        async def mock_lines():
            for line in [
                'data: {"choices":[{"delta":{"content":"Hello"}}]}',
                'data: {"choices":[{"delta":{"content":" world"}}]}',
                "data: [DONE]",
            ]:
                yield line

        response = Mock(status_code=200)
        response.aiter_lines = mock_lines

        stream_cm = AsyncMock()
        stream_cm.__aenter__ = AsyncMock(return_value=response)
        stream_cm.__aexit__ = AsyncMock(return_value=None)

        client = Mock()
        client.stream = Mock(return_value=stream_cm)

        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(adapter, "_client", return_value=client_cm):
            chunks = []
            async for chunk in adapter.stream_generate(
                messages=[{"role": "user", "content": "Hi"}],
                system_prompt="You are helpful.",
                model_id="claude-sonnet-5-5",
            ):
                chunks.append(chunk)

        assert chunks == ["Hello", " world"]

    @pytest.mark.asyncio
    async def test_stream_generate_sends_auth_header(self) -> None:
        """Test stream_generate sends Authorization header."""
        from app.adapters.litellm import LiteLLMAdapter

        adapter = LiteLLMAdapter(
            base_url="http://litellm:4000",
            api_key="sk-my-key",
        )

        # Capture the headers used to create the client
        captured_headers = {}

        async def mock_lines():
            yield "data: [DONE]"

        response = Mock(status_code=200)
        response.aiter_lines = mock_lines

        stream_cm = AsyncMock()
        stream_cm.__aenter__ = AsyncMock(return_value=response)
        stream_cm.__aexit__ = AsyncMock(return_value=None)

        client = Mock()
        client.stream = Mock(return_value=stream_cm)

        import httpx

        original_init = httpx.AsyncClient.__init__

        def capture_init(self_client, *args, **kwargs):
            nonlocal captured_headers
            captured_headers = kwargs.get("headers", {})
            original_init(self_client, *args, **kwargs)

        with patch.object(httpx.AsyncClient, "__init__", capture_init):
            with patch.object(
                httpx.AsyncClient, "__aenter__", AsyncMock(return_value=client)
            ):
                with patch.object(
                    httpx.AsyncClient, "__aexit__", AsyncMock(return_value=None)
                ):
                    async for _ in adapter.stream_generate(
                        messages=[{"role": "user", "content": "Hi"}],
                        system_prompt="You are helpful.",
                        model_id="claude-sonnet-5-5",
                    ):
                        pass

        assert captured_headers.get("Authorization") == "Bearer sk-my-key"

    @pytest.mark.asyncio
    async def test_stream_generate_malformed_json_skipped(self) -> None:
        """Test malformed SSE lines are skipped."""
        adapter = self._make_adapter()

        async def mock_lines():
            for line in [
                "data: not-json",
                'data: {"choices":[{"delta":{"content":"OK"}}]}',
                "data: [DONE]",
            ]:
                yield line

        response = Mock(status_code=200)
        response.aiter_lines = mock_lines

        stream_cm = AsyncMock()
        stream_cm.__aenter__ = AsyncMock(return_value=response)
        stream_cm.__aexit__ = AsyncMock(return_value=None)

        client = Mock()
        client.stream = Mock(return_value=stream_cm)

        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(adapter, "_client", return_value=client_cm):
            chunks = []
            async for chunk in adapter.stream_generate(
                messages=[{"role": "user", "content": "Hi"}],
                system_prompt="You are helpful.",
                model_id="claude-sonnet-5-5",
            ):
                chunks.append(chunk)

        assert chunks == ["OK"]

    @pytest.mark.asyncio
    async def test_stream_generate_rate_limit_error(self) -> None:
        """Test 429 maps to retryable rate_limit error."""
        adapter = self._make_adapter()

        error_response = Mock(status_code=429, text="Rate limited")
        error_response.json.return_value = {"error": {"message": "Rate limited"}}

        stream_cm = AsyncMock()
        stream_cm.__aenter__ = AsyncMock(return_value=error_response)
        stream_cm.__aexit__ = AsyncMock(return_value=None)

        client = Mock()
        client.stream = Mock(return_value=stream_cm)

        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(adapter, "_client", return_value=client_cm):
            with pytest.raises(AIProviderError) as exc:
                async for _ in adapter.stream_generate(
                    messages=[{"role": "user", "content": "Hi"}],
                    system_prompt="You are helpful.",
                    model_id="claude-sonnet-5-5",
                ):
                    pass

        assert exc.value.code == "rate_limit"
        assert exc.value.retryable is True
        assert exc.value.provider == "litellm"

    @pytest.mark.asyncio
    async def test_stream_generate_auth_error(self) -> None:
        """Test 401 maps to non-retryable auth_error."""
        adapter = self._make_adapter()

        error_response = Mock(status_code=401, text="Unauthorized")
        error_response.json.return_value = {"error": {"message": "Bad key"}}

        stream_cm = AsyncMock()
        stream_cm.__aenter__ = AsyncMock(return_value=error_response)
        stream_cm.__aexit__ = AsyncMock(return_value=None)

        client = Mock()
        client.stream = Mock(return_value=stream_cm)

        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(adapter, "_client", return_value=client_cm):
            with pytest.raises(AIProviderError) as exc:
                async for _ in adapter.stream_generate(
                    messages=[{"role": "user", "content": "Hi"}],
                    system_prompt="You are helpful.",
                    model_id="claude-sonnet-5-5",
                ):
                    pass

        assert exc.value.code == "auth_error"
        assert exc.value.retryable is False

    @pytest.mark.asyncio
    async def test_embed_texts_returns_embeddings(self) -> None:
        """Test embed_texts returns list of embedding vectors."""
        adapter = self._make_adapter()

        response = Mock(status_code=200)
        response.json.return_value = {
            "data": [
                {"embedding": [0.1, 0.2, 0.3]},
                {"embedding": [0.4, 0.5, 0.6]},
            ]
        }

        client = AsyncMock()
        client.post = AsyncMock(return_value=response)

        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(adapter, "_client", return_value=client_cm):
            result = await adapter.embed_texts(["Hello", "World"])

        assert len(result) == 2
        assert result[0] == [0.1, 0.2, 0.3]
        assert result[1] == [0.4, 0.5, 0.6]

    @pytest.mark.asyncio
    async def test_embed_texts_error_mapping(self) -> None:
        """Test embed_texts maps HTTP errors correctly."""
        adapter = self._make_adapter()

        error_response = Mock(status_code=429, text="Rate limited")
        error_response.json.return_value = {"error": {"message": "Rate limited"}}

        client = AsyncMock()
        client.post = AsyncMock(return_value=error_response)

        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(adapter, "_client", return_value=client_cm):
            with pytest.raises(AIProviderError) as exc:
                await adapter.embed_texts(["Hello"])

        assert exc.value.code == "rate_limit"
        assert exc.value.retryable is True
        assert exc.value.provider == "litellm"


class TestGetLiteLLMAdapter:
    """Tests for singleton getter."""

    def test_get_adapter_returns_instance(self) -> None:
        """Test get_litellm_adapter returns an instance."""
        import app.adapters.litellm as litellm_module

        litellm_module._adapter = None

        from app.adapters.litellm import LiteLLMAdapter, get_litellm_adapter

        adapter = get_litellm_adapter(
            base_url="http://litellm:4000",
            api_key="sk-test",
        )
        assert isinstance(adapter, LiteLLMAdapter)

    def test_get_adapter_returns_same_instance(self) -> None:
        """Test get_litellm_adapter returns singleton."""
        import app.adapters.litellm as litellm_module

        litellm_module._adapter = None

        from app.adapters.litellm import get_litellm_adapter

        adapter1 = get_litellm_adapter(
            base_url="http://litellm:4000",
            api_key="sk-test",
        )
        adapter2 = get_litellm_adapter(
            base_url="http://litellm:4000",
            api_key="sk-test",
        )
        assert adapter1 is adapter2

    def test_get_adapter_recreates_on_config_change(self) -> None:
        """Test get_litellm_adapter creates new instance when config changes."""
        import app.adapters.litellm as litellm_module

        litellm_module._adapter = None

        from app.adapters.litellm import get_litellm_adapter

        adapter1 = get_litellm_adapter(
            base_url="http://litellm:4000",
            api_key="sk-test",
        )
        adapter2 = get_litellm_adapter(
            base_url="http://litellm:5000",
            api_key="sk-test",
        )
        assert adapter1 is not adapter2


class TestLiteLLMGenerate:
    """Tests for the non-streaming, image-capable ``generate`` call."""

    def _make_adapter(self):
        from app.adapters.litellm import LiteLLMAdapter

        return LiteLLMAdapter(base_url="http://litellm:4000", api_key="sk-test-key")

    @staticmethod
    def _stub(adapter, response: Mock):
        client = AsyncMock()
        client.post = AsyncMock(return_value=response)
        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)
        return client, patch.object(adapter, "_client", return_value=client_cm)

    @staticmethod
    def _ok(text: str = "Dear Anna") -> Mock:
        response = Mock(status_code=200)
        response.json.return_value = {
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 7},
        }
        return response

    def test_supports_images(self) -> None:
        assert self._make_adapter().supports_images is True

    @pytest.mark.asyncio
    async def test_generate_text_only(self) -> None:
        from app.adapters.ai import GenerateMessage, TextPart

        adapter = self._make_adapter()
        client, ctx = self._stub(adapter, self._ok("Hello there"))

        with ctx:
            result = await adapter.generate(
                [GenerateMessage("user", [TextPart("Hi")])],
                "Be brief.",
                "claude-sonnet-5-5",
                max_tokens=256,
            )

        assert result.text == "Hello there"
        assert result.provider == "litellm"
        assert result.model == "claude-sonnet-5-5"
        path = client.post.call_args.args[0]
        payload = client.post.call_args.kwargs["json"]
        assert path == "/v1/chat/completions"
        assert "stream" not in payload
        assert payload["max_tokens"] == 256
        assert payload["messages"] == [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Hi"},
        ]

    @pytest.mark.asyncio
    async def test_generate_text_and_two_images_use_data_urls(self) -> None:
        import base64

        from app.adapters.ai import GenerateMessage, ImagePart, TextPart

        adapter = self._make_adapter()
        client, ctx = self._stub(adapter, self._ok())
        one, two = b"\xff\xd8one", b"\x89PNGtwo"

        with ctx:
            await adapter.generate(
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
                "claude-sonnet-5-5",
            )

        content = client.post.call_args.kwargs["json"]["messages"][1]["content"]
        assert content == [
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
    async def test_generate_maps_usage(self) -> None:
        from app.adapters.ai import GenerateMessage, TextPart

        adapter = self._make_adapter()
        _, ctx = self._stub(adapter, self._ok())

        with ctx:
            result = await adapter.generate(
                [GenerateMessage("user", [TextPart("Hi")])], "sys", "m"
            )

        assert result.usage.input_tokens == 120
        assert result.usage.output_tokens == 7
        assert result.stop_reason == "stop"

    @pytest.mark.asyncio
    async def test_generate_missing_usage_is_none(self) -> None:
        from app.adapters.ai import GenerateMessage, TextPart

        adapter = self._make_adapter()
        response = Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "x"}}]}
        _, ctx = self._stub(adapter, response)

        with ctx:
            result = await adapter.generate(
                [GenerateMessage("user", [TextPart("Hi")])], "sys", "m"
            )

        assert result.usage.input_tokens is None
        assert result.usage.output_tokens is None

    @pytest.mark.asyncio
    async def test_generate_rate_limit_is_retryable(self) -> None:
        from app.adapters.ai import GenerateMessage, TextPart

        adapter = self._make_adapter()
        response = Mock(status_code=429, text="Rate limited")
        response.json.return_value = {"error": {"message": "Rate limited"}}
        response.aread = AsyncMock()
        _, ctx = self._stub(adapter, response)

        with ctx:
            with pytest.raises(AIProviderError) as exc:
                await adapter.generate(
                    [GenerateMessage("user", [TextPart("Hi")])], "sys", "m"
                )

        assert exc.value.code == "rate_limit"
        assert exc.value.retryable is True
        assert exc.value.provider == "litellm"
        assert exc.value.operation == "generate"

    @pytest.mark.asyncio
    async def test_generate_connection_error_is_retryable(self) -> None:
        import httpx

        from app.adapters.ai import GenerateMessage, TextPart

        adapter = self._make_adapter()
        client = AsyncMock()
        client.post = AsyncMock(side_effect=httpx.ConnectError("down"))
        client_cm = AsyncMock()
        client_cm.__aenter__ = AsyncMock(return_value=client)
        client_cm.__aexit__ = AsyncMock(return_value=None)

        with patch.object(adapter, "_client", return_value=client_cm):
            with pytest.raises(AIProviderError) as exc:
                await adapter.generate(
                    [GenerateMessage("user", [TextPart("Hi")])], "sys", "m"
                )

        assert exc.value.retryable is True
        assert exc.value.code == "provider_unavailable"
