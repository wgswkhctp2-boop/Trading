"""Stage 6 + safety boundaries: the HTTP pipeline and what the API must not expose."""

import ast
import pathlib

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.settings import Settings
from app.main import app

client = TestClient(app)
APP_DIR = pathlib.Path(__file__).resolve().parents[1] / "app"


@pytest.mark.parametrize("symbol", ["SPX", "eurusd", "BTCUSD", "NVDA"])
def test_pipeline_run_returns_decision_and_verdict(symbol):
    response = client.post("/api/trading/pipeline/run", json={"symbol": symbol})
    assert response.status_code == 200
    body = response.json()
    assert body["symbol"] == symbol.upper()
    assert body["dataLabel"] == "SIMULATED" and body["mode"] == "DEMO"
    assert all(s["dataLabel"] == "SIMULATED" for s in body["signals"])
    assert body["decision"]["action"] in {"ENTER_LONG", "ENTER_SHORT", "HOLD"}
    assert "approved" in body["verdict"] and body["verdict"]["finalSizePercent"] <= 0.5
    assert body["critic"] is None  # AGENTS_ENABLED defaults to false
    if body["verdict"]["approved"]:
        assert body["execution"]["sink"] == "demo"
        assert body["execution"]["dataLabel"] == "SIMULATED"
    else:
        assert body["execution"] is None


def test_pipeline_is_repeatable():
    a = client.post("/api/trading/pipeline/run", json={"symbol": "SPX"}).json()
    b = client.post("/api/trading/pipeline/run", json={"symbol": "SPX"}).json()
    assert a == b


def test_unknown_symbol_404():
    assert client.post("/api/trading/pipeline/run", json={"symbol": "NOPE"}).status_code == 404


def test_old_endpoints_still_work():
    for path in ("/api/trading/dashboard", "/api/trading/agents", "/api/trading/signals"):
        assert client.get(path).status_code == 200


def test_no_debate_or_order_route():
    paths = list(app.openapi()["paths"])
    assert "/api/trading/pipeline/run" in paths
    assert not any("debate" in p for p in paths)
    assert not any(word in p for p in paths for word in ("order", "execute", "submit"))


def test_runtime_code_never_imports_research():
    runtime = [p for p in APP_DIR.rglob("*.py") if "research" not in p.parts]
    for path in runtime:
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            assert not any(n.startswith("app.research") for n in names), path


def test_debate_offline_cannot_be_disabled(monkeypatch):
    monkeypatch.setenv("DEBATE_OFFLINE", "false")
    with pytest.raises(ValidationError):
        Settings()


def test_agents_disabled_by_default(monkeypatch):
    monkeypatch.delenv("AGENTS_ENABLED", raising=False)
    assert Settings(_env_file=None).agents_enabled is False


def test_system_status_reports_critic_off():
    body = client.get("/api/trading/system").json()
    critic = next(i for i in body["integrations"] if i["name"] == "LLM Critic")
    assert critic["status"] == "NOT_CONFIGURED"
