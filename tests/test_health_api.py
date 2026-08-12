"""无需外部密钥的 API 健康检查和配置失败测试。"""

import pytest
from fastapi.testclient import TestClient

from app.agent.llm import get_model
from app.api import server
from app.observability import InMemoryPerformanceRepository, InMemoryTraceRepository


class OfflineTaskRepository:
    def initialize(self) -> int:
        return 0


class OfflineEvidenceRepository:
    def initialize(self) -> None:
        return None


class OfflineResearchRepository:
    def initialize(self) -> None:
        return None


class OfflineQualityRepository:
    def initialize(self) -> None:
        return None


@pytest.fixture(autouse=True)
def use_offline_task_repository(monkeypatch) -> None:
    monkeypatch.setattr(server, "task_repository", OfflineTaskRepository())
    monkeypatch.setattr(server, "evidence_repository", OfflineEvidenceRepository())
    monkeypatch.setattr(server, "research_repository", OfflineResearchRepository())
    monkeypatch.setattr(server, "quality_repository", OfflineQualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )


def test_health_reports_unconfigured_llm(monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    get_model.cache_clear()

    with TestClient(server.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["llm"]["provider"] == "deepseek"
    assert payload["llm"]["configured"] is False
    assert payload["evidence_store"] == {"configured": True, "backend": "mysql"}
    assert payload["research_store"] == {"configured": True, "backend": "mysql"}
    assert payload["quality_store"] == {"configured": True, "backend": "mysql"}
    assert payload["trace_store"] == {
        "configured": True,
        "backend": "mysql",
        "format": "opentelemetry",
    }
    assert payload["performance_store"] == {
        "configured": True,
        "backend": "mysql",
        "prometheus_endpoint": "/metrics",
    }


def test_task_rejects_request_when_api_key_is_missing(monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    get_model.cache_clear()

    with TestClient(server.app) as client:
        response = client.post("/api/task", json={"query": "测试任务"})

    assert response.status_code == 503
    payload = response.json()
    assert payload["error"]["code"] == "CONFIGURATION_REQUIRED"
    assert "DEEPSEEK_API_KEY" not in payload["detail"]
    assert payload["error"]["retryable"] is False
