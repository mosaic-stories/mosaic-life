"""Build throwaway photo inputs and sessions using the real login helper."""

import asyncio
import json
import os
from pathlib import Path
import re
from shutil import copyfile

from fastapi import Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.router import _build_and_set_session
from app.config import get_settings
from app.database import get_async_session_factory
from app.models.user import User
from tests.test_media_access import _legacy, _member, _story, _user
from vision import LETTER, PAGES, page


async def session(db: AsyncSession, user: User) -> dict[str, str]:
    request = Request({"type": "http", "headers": [], "scheme": "http", "path": "/"})
    response = RedirectResponse("/")
    await _build_and_set_session(request, db, user, get_settings(), response)
    name, value = response.headers["set-cookie"].split(";", 1)[0].split("=", 1)
    return {"name": name, "value": value, "id": str(user.id)}


async def seed() -> None:
    settings = get_settings()
    if settings.env != "test" or not re.fullmatch(
        r"postgresql\+asyncpg://postgres:[0-9a-f]{64}@127\.0\.0\.1:\d+/capture_app",
        settings.db_url or "",
    ):
        raise RuntimeError("Refusing to seed outside the local capture test project")
    folder = Path(os.environ["CAPTURE_DIR"])
    copyfile(LETTER, folder / LETTER.name)
    for i in range(len(PAGES)):
        page(i).save(folder / f"page-{i + 1}.png")
    for viewport in ("desktop", "phone"):
        async with get_async_session_factory()() as db:
            observer = await _user(db, "observer")
            author = await _user(db, "writer")
            legacy = await _legacy(db, "Ruth Ellis", observer)
            await _member(db, legacy, author, "advocate")
            control = await _story(db, author=observer, legacy=legacy)
            scene = {
                "legacyId": str(legacy.id),
                "controlId": str(control.id),
                "author": await session(db, author),
                "observer": await session(db, observer),
            }
            (folder / f"{viewport}.json").write_text(json.dumps(scene))


if __name__ == "__main__":
    asyncio.run(seed())
