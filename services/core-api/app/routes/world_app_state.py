"""Experimental World API routes: documents a registered app keeps per legacy.

Namespace ``/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state``. A document
is ``shared`` (every member reads; role ``advocate`` and above writes) or ``me``
(private to the caller). GET returns the version as a strong ETag; PUT honors
``If-Match: "<version>"`` and ``If-None-Match: *``.

Refusals: unknown app or missing document 404; ``admirer`` writing shared 403;
failed precondition 412; value over 64 KiB 413; a new key when the owner already
holds 100 documents for the app and legacy 409 (the request is valid but
conflicts with the stored state, and the client cannot fix it by editing the
body); malformed precondition headers 400; bad key 422.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..schemas.app_state import (
    AppStateDocument,
    AppStateList,
    AppStateMeta,
    AppStateWrite,
    StateScope,
)
from ..services import app_state as state_service
from ..services.knowledge_read import KnowledgeAccess
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state",
    tags=["world-app-state", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

_EXPERIMENTAL = {"x-experimental": True}

APP_NOT_FOUND = "App not registered"
STATE_NOT_FOUND = "No document under this key"
SHARED_FORBIDDEN = "Your role does not allow writing shared state"
PRECONDITION_FAILED = "The document's version does not match"
TOO_LARGE = f"A document may be at most {state_service.MAX_VALUE_BYTES} bytes"
LIMIT_REACHED = (
    f"An app may hold at most {state_service.MAX_DOCUMENTS} documents "
    "per legacy and owner"
)

AppId = Annotated[str, Path(min_length=1, max_length=64)]
Key = Annotated[
    str, Path(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]

_READ_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Not a member"},
    404: {"description": "App not registered, or no document under the key"},
}
_WRITE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_READ_RESPONSES,
    201: {"description": "Document created", "model": AppStateMeta},
    400: {"description": "Malformed If-Match or If-None-Match"},
    403: {"description": "Not a member, or a role below advocate writing shared"},
    409: {"description": "The app already holds 100 documents for this owner"},
    412: {"description": "If-Match or If-None-Match precondition failed"},
    413: {"description": "Value larger than 64 KiB"},
}
_SHARED_DELETE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_READ_RESPONSES,
    403: {"description": "Not a member, or a role below advocate"},
}


def _etag(version: int) -> str:
    return f'"{version}"'


def _parse_if_match(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip().removeprefix("W/").strip('"'))
    except ValueError:
        raise HTTPException(
            status_code=400, detail='If-Match must be a version, e.g. "3"'
        ) from None


def _meta(doc: state_service.StateDocument) -> AppStateMeta:
    return AppStateMeta(
        scope=doc.scope, key=doc.key, version=doc.version, updated_at=doc.updated_at
    )


async def _read(
    db: AsyncSession,
    access: KnowledgeAccess,
    app_id: str,
    scope: StateScope,
    key: str,
    response: Response,
) -> AppStateDocument:
    try:
        doc = await state_service.read_state(db, access, app_id, scope, key)
    except state_service.AppNotRegistered:
        raise HTTPException(status_code=404, detail=APP_NOT_FOUND) from None
    except state_service.StateNotFound:
        raise HTTPException(status_code=404, detail=STATE_NOT_FOUND) from None
    response.headers["ETag"] = _etag(doc.version)
    return AppStateDocument(**_meta(doc).model_dump(), value=doc.value)


async def _write(
    db: AsyncSession,
    access: KnowledgeAccess,
    app_id: str,
    scope: StateScope,
    key: str,
    body: AppStateWrite,
    response: Response,
    if_match: str | None,
    if_none_match: str | None,
) -> AppStateMeta:
    expected = _parse_if_match(if_match)
    create_only = False
    if if_none_match is not None:
        if if_none_match.strip() != "*" or expected is not None:
            raise HTTPException(
                status_code=400,
                detail="If-None-Match supports only *, and not with If-Match",
            )
        create_only = True
    try:
        doc = await state_service.write_state(
            db,
            access,
            app_id,
            scope,
            key,
            body.value,
            if_match=expected,
            create_only=create_only,
        )
    except state_service.AppNotRegistered:
        raise HTTPException(status_code=404, detail=APP_NOT_FOUND) from None
    except state_service.SharedWriteForbidden:
        raise HTTPException(status_code=403, detail=SHARED_FORBIDDEN) from None
    except state_service.VersionConflict:
        raise HTTPException(status_code=412, detail=PRECONDITION_FAILED) from None
    except state_service.ValueTooLarge:
        raise HTTPException(status_code=413, detail=TOO_LARGE) from None
    except state_service.DocumentLimitReached:
        raise HTTPException(status_code=409, detail=LIMIT_REACHED) from None
    response.status_code = 201 if doc.created else 200
    response.headers["ETag"] = _etag(doc.version)
    return _meta(doc)


async def _delete(
    db: AsyncSession,
    access: KnowledgeAccess,
    app_id: str,
    scope: StateScope,
    key: str,
) -> Response:
    try:
        await state_service.remove_state(db, access, app_id, scope, key)
    except state_service.AppNotRegistered:
        raise HTTPException(status_code=404, detail=APP_NOT_FOUND) from None
    except state_service.SharedWriteForbidden:
        raise HTTPException(status_code=403, detail=SHARED_FORBIDDEN) from None
    except state_service.StateNotFound:
        raise HTTPException(status_code=404, detail=STATE_NOT_FOUND) from None
    return Response(status_code=204)


@router.get(
    "/",
    operation_id="listAppState",
    response_model=AppStateList,
    responses=_READ_RESPONSES,
    summary="List an app's documents for a legacy (experimental)",
    description=(
        "**Experimental.** Every shared document and the caller's own private "
        "documents, each with scope, key, version and time. No values."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def list_app_state(
    app_id: AppId,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> AppStateList:
    try:
        items = await state_service.list_state(db, access, app_id)
    except state_service.AppNotRegistered:
        raise HTTPException(status_code=404, detail=APP_NOT_FOUND) from None
    return AppStateList(
        items=[
            AppStateMeta(
                scope=i.scope, key=i.key, version=i.version, updated_at=i.updated_at
            )
            for i in items
        ]
    )


@router.get(
    "/shared/{key}",
    operation_id="getSharedState",
    response_model=AppStateDocument,
    responses=_READ_RESPONSES,
    summary="Read a shared document (experimental)",
    description="**Experimental.** Returns the document; its version is the ETag.",
    openapi_extra=_EXPERIMENTAL,
)
async def get_shared_state(
    app_id: AppId,
    key: Key,
    response: Response,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> AppStateDocument:
    return await _read(db, access, app_id, "shared", key, response)


@router.put(
    "/shared/{key}",
    operation_id="putSharedState",
    response_model=AppStateMeta,
    responses=_WRITE_RESPONSES,
    summary="Create or replace a shared document (experimental)",
    description=(
        '**Experimental.** Requires role `advocate` or above. `If-Match: "<version>"` '
        "refuses a stale write (412); `If-None-Match: *` creates only (412 when the "
        "key exists). 201 on create, 200 on replace; the new version is the ETag."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def put_shared_state(
    app_id: AppId,
    key: Key,
    body: AppStateWrite,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    if_none_match: Annotated[str | None, Header()] = None,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> AppStateMeta:
    return await _write(
        db, access, app_id, "shared", key, body, response, if_match, if_none_match
    )


@router.delete(
    "/shared/{key}",
    operation_id="deleteSharedState",
    status_code=204,
    responses=_SHARED_DELETE_RESPONSES,
    summary="Remove a shared document (experimental)",
    description="**Experimental.** Requires role `advocate` or above.",
    openapi_extra=_EXPERIMENTAL,
)
async def delete_shared_state(
    app_id: AppId,
    key: Key,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> Response:
    return await _delete(db, access, app_id, "shared", key)


@router.get(
    "/me/{key}",
    operation_id="getMyState",
    response_model=AppStateDocument,
    responses=_READ_RESPONSES,
    summary="Read the caller's private document (experimental)",
    description="**Experimental.** Returns the document; its version is the ETag.",
    openapi_extra=_EXPERIMENTAL,
)
async def get_my_state(
    app_id: AppId,
    key: Key,
    response: Response,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> AppStateDocument:
    return await _read(db, access, app_id, "me", key, response)


@router.put(
    "/me/{key}",
    operation_id="putMyState",
    response_model=AppStateMeta,
    responses=_WRITE_RESPONSES,
    summary="Create or replace the caller's private document (experimental)",
    description=(
        "**Experimental.** Any member may write their own private documents. "
        "Preconditions work as on the shared route."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def put_my_state(
    app_id: AppId,
    key: Key,
    body: AppStateWrite,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    if_none_match: Annotated[str | None, Header()] = None,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> AppStateMeta:
    return await _write(
        db, access, app_id, "me", key, body, response, if_match, if_none_match
    )


@router.delete(
    "/me/{key}",
    operation_id="deleteMyState",
    status_code=204,
    responses=_READ_RESPONSES,
    summary="Remove the caller's private document (experimental)",
    description="**Experimental.**",
    openapi_extra=_EXPERIMENTAL,
)
async def delete_my_state(
    app_id: AppId,
    key: Key,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> Response:
    return await _delete(db, access, app_id, "me", key)
