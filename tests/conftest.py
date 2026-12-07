import pytest

from app.config import get_settings


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    """Give every test a known, fresh configuration."""
    monkeypatch.setenv("ALLOWED_NAMESPACES", "default,devops-agent")
    monkeypatch.setenv("MAX_LOG_LINES", "100")
    monkeypatch.delenv("AGENT_API_TOKEN", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
