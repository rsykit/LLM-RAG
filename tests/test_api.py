"""API tests. They don't call OpenAI: the pipeline is replaced with a fake.

Run:  python -m pytest -q
"""
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

import api.main as main
from src.router import Answer


def fake_answer(question, cfg):
    return Answer(
        question=question, route="both", answer="Office furniture scores lowest [1].",
        sql="SELECT category, avg_review_score FROM kpi_category LIMIT 1",
        table=pd.DataFrame({"category": ["office_furniture"], "avg_review_score": [3.65],
                            "missing": [float("nan")]}),
        sources=[Document(page_content="Produto veio quebrado", metadata={
            "score": 1, "category": "office_furniture", "customer_state": "SP",
            "is_late": 1, "review_date": "2018-01-02", "review_id": "x", "order_id": "y"})],
        search_plan={"search_query": "moveis quebrados", "category": "office_furniture"},
    )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "answer", fake_answer)
    main._hits.clear()
    main._daily.update(day="", count=0)
    return TestClient(main.app)


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["database"] is True


def test_ask_returns_answer_table_and_sources(client):
    r = client.post("/api/ask", json={"question": "Which category is worst, and why?"})
    assert r.status_code == 200
    body = r.json()
    assert body["route"] == "both"
    assert body["table"]["columns"] == ["category", "avg_review_score", "missing"]
    assert body["table"]["rows"][0] == ["office_furniture", 3.65, None]   # NaN -> null
    assert body["sources"][0]["score"] == 1 and body["sources"][0]["id"] == 1


def test_settings_are_validated(client):
    r = client.post("/api/ask", json={"question": "hello?", "settings": {"k": 50}})
    assert r.status_code == 422
    r = client.post("/api/ask", json={"question": "x" * 501})
    assert r.status_code == 422


def test_rate_limit_per_ip(client, monkeypatch):
    monkeypatch.setattr(main, "PER_IP_LIMIT", 2)
    headers = {"x-forwarded-for": "1.2.3.4"}
    codes = [client.post("/api/ask", json={"question": "abc?"}, headers=headers).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]
    other = client.post("/api/ask", json={"question": "abc?"}, headers={"x-forwarded-for": "5.6.7.8"})
    assert other.status_code == 200


def test_pipeline_errors_become_502(client, monkeypatch):
    def boom(q, cfg):
        raise RuntimeError("OpenAI down")
    monkeypatch.setattr(main, "answer", boom)
    assert client.post("/api/ask", json={"question": "abc?"}).status_code == 502


def test_kpis(client):
    names = client.get("/api/kpis").json()
    assert "kpi_monthly" in names
    table = client.get("/api/kpis/kpi_delivery_vs_review").json()
    assert "avg_review_score" in table["columns"] and len(table["rows"]) == 5


def test_kpi_name_is_whitelisted(client):
    assert client.get("/api/kpis/orders").status_code == 404
    assert client.get("/api/kpis/kpi_monthly;DROP TABLE orders").status_code == 404
