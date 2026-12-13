"""Multipart adapter boundaries."""

from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException

from app.adapters.storage import LocalStorageAdapter, S3StorageAdapter, UploadPart
from app.routes.media import upload_local_file


def test_s3_clients() -> None:
    signer, ops = Mock(), Mock()
    with patch("app.adapters.storage.boto3.client", side_effect=[signer, ops]):
        store = S3StorageAdapter("bucket", "us-east-1")
    ops.create_multipart_upload.return_value = {"UploadId": "u"}
    assert store.create_multipart("key", "audio/webm") == "u"
    signer.generate_presigned_url.return_value = "signed"
    assert store.sign_part("key", "u", 1) == "signed"
    signer.generate_presigned_url.assert_called_once_with(
        "upload_part",
        Params=dict(Bucket="bucket", Key="key", UploadId="u", PartNumber=1),
        ExpiresIn=store.upload_expiry,
    )
    pages = ops.get_paginator.return_value
    pages.paginate.return_value = [
        {"Parts": [dict(PartNumber=1, Size=2, ETag="tag")]},
        {},
    ]
    parts = store.list_parts("key", "u")
    assert parts == [UploadPart(1, 2, "tag")]
    store.complete_multipart("key", "u", parts)
    ops.complete_multipart_upload.assert_called_once_with(
        Bucket="bucket",
        Key="key",
        UploadId="u",
        MultipartUpload={"Parts": [dict(PartNumber=1, ETag="tag")]},
    )
    ops.abort_multipart_upload.side_effect = ClientError(
        {"Error": {"Code": "NoSuchUpload"}}, "AbortMultipartUpload"
    )
    store.abort_multipart("key", "u")
    ops.abort_multipart_upload.assert_called_once()


def test_local(tmp_path: Path) -> None:
    store = LocalStorageAdapter(str(tmp_path), "")
    key = f"users/{uuid4()}/{uuid4()}.mp3"
    uid = store.create_multipart(key, "audio/mpeg")
    assert "signature=" in store.sign_part(key, uid, 1)
    store.write_part(uid, 2, b"second")
    tag = store.write_part(uid, 1, b"first")
    parts = store.list_parts(key, uid)
    assert parts[0] == UploadPart(1, 5, tag)
    store.complete_multipart(key, uid, parts[::-1])
    assert (tmp_path / key).read_bytes() == b"firstsecond"
    assert not (tmp_path / ".uploads" / uid).exists()
    store.create_multipart(key, "audio/mpeg")
    store.abort_multipart(key, uid)
    assert not (tmp_path / ".uploads" / uid).exists()
    with pytest.raises(ValueError):
        store.write_part("../../escape", 1, b"bad")
    (tmp_path / ".uploads" / uid).symlink_to(tmp_path.parent)
    with pytest.raises(ValueError):
        store.write_part(uid, 1, b"bad")


@pytest.mark.asyncio
async def test_part_requires_auth() -> None:
    with patch("app.routes.media.require_auth", side_effect=HTTPException(401)):
        with pytest.raises(HTTPException) as error:
            await upload_local_file(f".uploads/{uuid4()}/1", Mock())
        assert error.value.status_code == 401
