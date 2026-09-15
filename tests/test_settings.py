from app.settings import get_settings


def test_get_settings_reads_environment_changes(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "first-key")
    first = get_settings()

    monkeypatch.setenv("OPENAI_API_KEY", "second-key")
    second = get_settings()

    assert first.openai_api_key == "first-key"
    assert second.openai_api_key == "second-key"