"""Tests for StorageAdapter.write_bytes (local and S3)."""

from pathlib import Path
from unittest.mock import MagicMock, call, patch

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

    def test_failed_delete_is_retried(self, storage: S3StorageAdapter) -> None:
        client = storage._ops_client
        client.head_object.return_value = {"VersionId": "v1"}
        client.put_object.return_value = {"VersionId": "v2"}
        client.delete_object.side_effect = [
            ClientError({"Error": {"Code": "InternalError"}}, "DeleteObject"),
            ClientError({"Error": {"Code": "SlowDown"}}, "DeleteObject"),
            {},
        ]
        with patch("app.adapters.storage.time.sleep"):
            storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        assert client.delete_object.call_count == 3
        client.delete_object.assert_called_with(
            Bucket="b", Key="a/p.jpg", VersionId="v1"
        )

    def test_delete_that_keeps_failing_is_logged_and_raised(
        self, storage: S3StorageAdapter, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = storage._ops_client
        client.head_object.return_value = {"VersionId": "v1"}
        client.put_object.return_value = {"VersionId": "v2"}
        client.delete_object.side_effect = ClientError(
            {"Error": {"Code": "InternalError"}}, "DeleteObject"
        )
        with patch("app.adapters.storage.time.sleep"), caplog.at_level("ERROR"):
            with pytest.raises(ClientError):
                storage.write_bytes("a/p.jpg", b"new", "image/jpeg")
        assert client.delete_object.call_count == 3
        assert any(
            r.message == "s3.old_version_delete_failed" and r.version_id == "v1"  # type: ignore[attr-defined]
            for r in caplog.records
        )


class TestPurgeOldVersions:
    @pytest.fixture
    def storage(self) -> S3StorageAdapter:
        with patch("app.adapters.storage.boto3.client", return_value=MagicMock()):
            return S3StorageAdapter(bucket="b", region="us-east-1")

    def test_deletes_only_non_current_versions_of_the_exact_key(
        self, storage: S3StorageAdapter
    ) -> None:
        client = storage._ops_client
        client.get_paginator.return_value.paginate.return_value = [
            {
                "Versions": [
                    {"Key": "a/p.jpg", "VersionId": "v2", "IsLatest": True},
                    {"Key": "a/p.jpg", "VersionId": "v1", "IsLatest": False},
                    {"Key": "a/p.jpg.bak", "VersionId": "x1", "IsLatest": False},
                ]
            },
            {"Versions": [{"Key": "a/p.jpg", "VersionId": "v0", "IsLatest": False}]},
        ]
        storage.purge_old_versions("a/p.jpg")
        client.get_paginator.assert_called_once_with("list_object_versions")
        assert client.delete_object.call_args_list == [
            call(Bucket="b", Key="a/p.jpg", VersionId="v1"),
            call(Bucket="b", Key="a/p.jpg", VersionId="v0"),
        ]

    def test_an_unversioned_bucket_deletes_nothing(
        self, storage: S3StorageAdapter
    ) -> None:
        client = storage._ops_client
        client.get_paginator.return_value.paginate.return_value = [
            {"Versions": [{"Key": "a/p.jpg", "VersionId": "null", "IsLatest": True}]}
        ]
        storage.purge_old_versions("a/p.jpg")
        client.delete_object.assert_not_called()

    def test_a_failed_delete_is_raised_so_the_caller_can_retry(
        self, storage: S3StorageAdapter
    ) -> None:
        client = storage._ops_client
        client.get_paginator.return_value.paginate.return_value = [
            {"Versions": [{"Key": "a/p.jpg", "VersionId": "v1", "IsLatest": False}]}
        ]
        client.delete_object.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied"}}, "DeleteObject"
        )
        with patch("app.adapters.storage.time.sleep"):
            with pytest.raises(ClientError):
                storage.purge_old_versions("a/p.jpg")


class TestLocalPurge:
    def test_local_storage_keeps_no_versions_so_purge_does_nothing(
        self, tmp_path: Path
    ) -> None:
        storage = LocalStorageAdapter(
            base_path=str(tmp_path), api_url="http://localhost", secret_key="k"
        )
        (tmp_path / "p.jpg").write_bytes(b"x")
        storage.purge_old_versions("p.jpg")
        assert (tmp_path / "p.jpg").read_bytes() == b"x"
