"""Task routing and explicit model overrides for the Claude upgrade."""

import runpy
from pathlib import Path

import pytest

from app.schemas.preferences import UserPreferences


@pytest.mark.parametrize("override", [None, "custom-model"])
def test_task_models_default_to_55_and_allow_overrides(
    monkeypatch: pytest.MonkeyPatch, override: str | None
) -> None:
    expected = {
        "default_chat_model_id": "claude-sonnet-5-5",
        "evolution_summarization_model_id": "claude-sonnet-5-5",
        "entity_extraction_model_id": "claude-sonnet-5-5",
        "intent_analysis_model_id": "claude-haiku-5-5",
        "change_summary_model_id": "claude-haiku-5-5",
    }
    monkeypatch.setenv("ENV", "dev")
    for field in expected:
        if override:
            monkeypatch.setenv(field.upper(), override)
        else:
            monkeypatch.delenv(field.upper(), raising=False)
    # Load separately because these defaults are evaluated at module import.
    namespace = runpy.run_path(
        str(Path(__file__).parents[1] / "app/config/settings.py")
    )
    settings = namespace["Settings"]()
    for field, model in expected.items():
        assert getattr(settings, field) == (override or model)
    assert UserPreferences().default_model == "claude-sonnet-5-5"
