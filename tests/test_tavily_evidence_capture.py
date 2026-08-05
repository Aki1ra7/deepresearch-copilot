"""Tavily 工具在任务中返回证据写入状态。"""

from app.evidence.capture import EvidenceCaptureReport
from app.evidence.models import EvidenceSourceType
from app.tools import tavily_tool


class FakeTavilyClient:
    def search(self, **kwargs):
        return {
            "query": kwargs["query"],
            "results": [
                {
                    "title": "公开来源",
                    "url": "https://example.com/robotics",
                    "content": "公开内容",
                }
            ],
        }


def test_search_response_contains_evidence_capture_metadata(monkeypatch) -> None:
    evidence_id = "6832598b-b9e3-4e9f-ae8d-b16735b77a75"
    monkeypatch.setattr(tavily_tool, "get_tavily_client", FakeTavilyClient)
    monkeypatch.setattr(
        tavily_tool,
        "capture_web_search_evidence",
        lambda **kwargs: EvidenceCaptureReport(
            source_type=EvidenceSourceType.WEB,
            evidence_ids=(evidence_id,),
        ),
    )

    result = tavily_tool.internet_search.invoke(
        {"query": "机器人行业", "max_results": 1}
    )

    assert result["results"][0]["url"] == "https://example.com/robotics"
    assert result["evidence_capture"]["status"] == "recorded"
    assert result["evidence_capture"]["evidence_ids"] == [evidence_id]

