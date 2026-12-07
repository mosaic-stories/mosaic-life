"""Shared fixtures for job framework tests."""

from collections.abc import Iterator

import pytest

from app.jobs import registry


@pytest.fixture(autouse=True)
def isolated_registry() -> Iterator[None]:
    """Each test registers kinds and checks into a registry it leaves as found."""
    state = registry.snapshot()
    try:
        yield
    finally:
        registry.restore(state)
