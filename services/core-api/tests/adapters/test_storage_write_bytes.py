"""Tests for StorageAdapter.write_bytes (local and S3)."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from app.adapters.storage import LocalStorageAdapter, S3StorageAdapter


class TestLocalWriteBytes:
    @pytest.fixture
    def storage(self, tmp_path: Path) -> LocalStorageAdapter:
        return LocalStorageAdapter(
            base_path=str(tmp_path), api_url="http://localhost", secret_key="k"
        )

    def test_replaces_content(
        self, storage: LocalStorageAdapter, tmp_path: Path
    ) -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "p.jpg").write_bytes(b"old")
        storage.write_bytes("a/p.jpg", b"new!", "image/jpeg")
        assert (tmp_path / "a" / "p.jpg").read_bytes() == b"new!"
        assert storage.read_bytes("a/p.jpg", max_bytes=10) == b"new!"
        assert [f.name for f in (tmp_path / "a").iterdir()] == ["p.jpg"]

    def test_creates_missing_directories(
        self, storage: LocalStorageAdapter, tmp_path: Path
    ) -> None:
        storage.write_bytes("x/y/z.jpg", b"data", "image/jpeg")
        assert (tmp_path / "x" / "y" / "z.jpg").read_bytes() == b"data"

    def test_refuses_path_outside_base(
        self, storage: LocalStorageAdapter, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError):
            storage.write_bytes("../escape.jpg", b"data", "image/jpeg")
        assert not (tmp_path.parent / "escape.jpg").exists()


class TestS3WriteBytes:
    @pytest.fixture
    def storage(self) -> S3StorageAdapter:
        with patch("app.adapters.storage.boto3.client", return_value=MagicMock()):
            return S3StorageAdapter(bucket="b", region="us-east-1")

    def test_versioned_bucket_deletes_old_version(
        self, storage: S3StorageAdapter
    ) -> None:
        client = storage._ops_client
        client.head_object.return_value = {"VersionId": "v1", "ContentLength": 3}
        client.put_object.return_value = {"VersionId": "v2"}
        storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        client.head_object.assert_called_once_with(Bucket="b", Key="a/p.jpg")
        client.put_object.assert_called_once_with(
            Bucket="b", Key="a/p.jpg", Body=b"new", ContentType="image/jpeg"
        )
        client.delete_object.assert_called_once_with(
            Bucket="b", Key="a/p.jpg", VersionId="v1"
        )

    def test_unversioned_bucket_never_deletes(self, storage: S3StorageAdapter) -> None:
        client = storage._ops_client
        client.head_object.return_value = {"ContentLength": 3}
        client.put_object.return_value = {}
        storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        client.put_object.assert_called_once()
        client.delete_object.assert_not_called()

    def test_suspended_versioning_null_version_is_not_deleted(
        self, storage: S3StorageAdapter
    ) -> None:
        client = storage._ops_client
        client.head_object.return_value = {"VersionId": "null"}
        client.put_object.return_value = {"VersionId": "null"}
        storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        client.delete_object.assert_not_called()

    def test_missing_object_is_written_without_delete(
        self, storage: S3StorageAdapter
    ) -> None:
        client = storage._ops_client
        client.head_object.side_effect = ClientError(
            {"Error": {"Code": "404"}}, "HeadObject"
        )
        client.put_object.return_value = {"VersionId": "v1"}
        storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        client.put_object.assert_called_once()
        client.delete_object.assert_not_called()

    def test_head_errors_propagate_without_writing(
        self, storage: S3StorageAdapter
    ) -> None:
        client = storage._ops_client
        client.head_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied"}}, "HeadObject"
        )
        with pytest.raises(ClientError):
            storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        client.put_object.assert_not_called()
        client.delete_object.assert_not_called()

    def test_failed_put_keeps_old_version(self, storage: S3StorageAdapter) -> None:
        client = storage._ops_client
        client.head_object.return_value = {"VersionId": "v1"}
        client.put_object.side_effect = ClientError(
            {"Error": {"Code": "InternalError"}}, "PutObject"
        )
        with pytest.raises(ClientError):
            storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        client.delete_object.assert_not_called()
