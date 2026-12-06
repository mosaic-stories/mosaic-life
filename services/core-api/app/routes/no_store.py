"""Private, non-cacheable responses for anything that carries a media link.

story-attachments design D1 (owner decision, 2026-12-05): responses that carry
or redirect to a signed media URL are private and never stored, so a shared or
browser cache cannot replay a link after the reader's grant is withdrawn.
"""

from fastapi import Response

PRIVATE_NO_STORE = "private, no-store"


def private_no_store(response: Response) -> None:
    """Route dependency: mark the response ``Cache-Control: private, no-store``.

    FastAPI copies these headers onto responses built from a return value.
    Routes that return a ``Response`` themselves set the header directly.
    """
    response.headers["Cache-Control"] = PRIVATE_NO_STORE
