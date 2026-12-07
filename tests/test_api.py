import pytest
from fastapi.testclient import TestClient

from app.main import app, get_agent


class FakeAgent:
    def __init__(self, answer="all pods are healthy", fail=False):
        self.answer = answer
        self.fail = fail
        self.questions = []

    def ask(self, question):
        self.questions.append(question)
        if self.fail:
            raise RuntimeError("upstream exploded with secret details")
        return self.answer


@pytest.fixture
def agent():
    fake = FakeAgent()
    app.dependency_overrides[get_agent] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_readyz_needs_api_key(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert client.get("/readyz").status_code == 503
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert client.get("/readyz").status_code == 200


def test_ask_returns_answer(client, agent):
    response = client.post("/ask", json={"question": "Are my pods healthy?"})
    assert response.status_code == 200
    assert response.json() == {"answer": "all pods are healthy"}
    assert agent.questions == ["Are my pods healthy?"]


def test_ask_validates_input(client, agent):
    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 2001}).status_code == 422


def test_ask_hides_internal_errors(client, agent):
    agent.fail = True
    response = client.post("/ask", json={"question": "hi"})
    assert response.status_code == 502
    assert "secret" not in response.text


def test_token_required_when_configured(client, agent, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("AGENT_API_TOKEN", "s3cret")
    get_settings.cache_clear()
    assert client.post("/ask", json={"question": "hi"}).status_code == 401
    ok = client.post("/ask", json={"question": "hi"}, headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200
