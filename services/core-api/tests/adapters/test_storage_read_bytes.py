"""Tests for StorageAdapter.read_bytes (local and S3)."""

import io
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from app.adapters.storage import (
    LocalStorageAdapter,
    ObjectNotFoundError,
    ObjectTooLargeError,
    S3StorageAdapter,
)


class TestLocalReadBytes:
    @pytest.fixture
    def storage(self, tmp_path: Path) -> LocalStorageAdapter:
        return LocalStorageAdapter(
            base_path=str(tmp_path), api_url="http://localhost", secret_key="k"
        )

    def test_reads_content(self, storage: LocalStorageAdapter, tmp_path: Path) -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "page.jpg").write_bytes(b"abc123")
        assert storage.read_bytes("a/page.jpg", max_bytes=100) == b"abc123"

    def test_allows_exactly_max_bytes(
        self, storage: LocalStorageAdapter, tmp_path: Path
    ) -> None:
        (tmp_path / "f").write_bytes(b"x" * 10)
        assert storage.read_bytes("f", max_bytes=10) == b"x" * 10

    def test_refuses_object_over_limit(
        self, storage: LocalStorageAdapter, tmp_path: Path
    ) -> None:
        (tmp_path / "f").write_bytes(b"x" * 11)
        with pytest.raises(ObjectTooLargeError) as exc_info:
            storage.read_bytes("f", max_bytes=10)
        assert exc_info.value.size == 11
        assert exc_info.value.max_bytes == 10
        assert "limit is 10 bytes" in str(exc_info.value)

    def test_missing_object(self, storage: LocalStorageAdapter) -> None:
        with pytest.raises(ObjectNotFoundError):
            storage.read_bytes("nope", max_bytes=10)

    def test_refuses_path_outside_base(
        self, storage: LocalStorageAdapter, tmp_path: Path
    ) -> None:
        outside = tmp_path.parent / "outside.bin"
        outside.write_bytes(b"secret")
        try:
            with pytest.raises(ObjectNotFoundError):
                storage.read_bytes("../outside.bin", max_bytes=100)
        finally:
            outside.unlink()


class TestS3ReadBytes:
    @pytest.fixture
    def storage(self) -> S3StorageAdapter:
        with patch("app.adapters.storage.boto3.client", return_value=MagicMock()):
            return S3StorageAdapter(bucket="b", region="us-east-1")

    @staticmethod
    def _object(data: bytes, content_length: int | None = None) -> dict[str, object]:
        return {
            "Body": io.BytesIO(data),
            "ContentLength": len(data) if content_length is None else content_length,
        }

    def test_reads_content(self, storage: S3StorageAdapter) -> None:
        storage._ops_client.get_object.return_value = self._object(b"abc123")
        assert storage.read_bytes("a/page.jpg", max_bytes=100) == b"abc123"
        storage._ops_client.get_object.assert_called_once_with(
            Bucket="b", Key="a/page.jpg"
        )

    def test_refuses_object_over_limit_without_reading(
        self, storage: S3StorageAdapter
    ) -> None:
        body = MagicMock()
        storage._ops_client.get_object.return_value = {
            "Body": body,
            "ContentLength": 11,
        }
        with pytest.raises(ObjectTooLargeError) as exc_info:
            storage.read_bytes("f", max_bytes=10)
        assert exc_info.value.size == 11
        body.read.assert_not_called()
        body.close.assert_called_once()

    def test_refuses_when_body_exceeds_declared_length(
        self, storage: S3StorageAdapter
    ) -> None:
        storage._ops_client.get_object.return_value = self._object(
            b"x" * 50, content_length=5
        )
        with pytest.raises(ObjectTooLargeError):
            storage.read_bytes("f", max_bytes=10)

    def test_missing_object(self, storage: S3StorageAdapter) -> None:
        storage._ops_client.get_object.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey"}}, "GetObject"
        )
        with pytest.raises(ObjectNotFoundError):
            storage.read_bytes("nope", max_bytes=10)

    def test_other_client_errors_propagate(self, storage: S3StorageAdapter) -> None:
        storage._ops_client.get_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied"}}, "GetObject"
        )
        with pytest.raises(ClientError):
            storage.read_bytes("f", max_bytes=10)
