"""REST API for the analytics assistant.

Local:   uvicorn api.main:app --reload --port 8000   (docs at /docs)
Docker:  the same app runs on AWS Lambda through the Lambda Web Adapter.

If frontend/dist exists (the built React app), it is served at "/", so one
server hosts both the API and the website.
"""
import json
import os
import sqlite3
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import config


# ---------------------------------------------------------------------------
# Secrets: on AWS, read the OpenAI key from SSM Parameter Store
# ---------------------------------------------------------------------------

def load_openai_key() -> None:
    param = os.getenv("OPENAI_KEY_PARAM")          # e.g. /llm-rag/openai-api-key
    if os.getenv("OPENAI_API_KEY") or not param:
        return
    import boto3                                   # only needed in the cloud
    value = boto3.client("ssm").get_parameter(Name=param, WithDecryption=True)
    os.environ["OPENAI_API_KEY"] = value["Parameter"]["Value"]


load_openai_key()

from src.rag import RAGConfig            # noqa: E402  (after the key is loaded)
from src.router import answer            # noqa: E402

app = FastAPI(title="Olist Analytics Assistant API", version="1.0")


# ---------------------------------------------------------------------------
# Abuse protection: a public URL spends your OpenAI credit
# ---------------------------------------------------------------------------

PER_IP_LIMIT = int(os.getenv("RATE_LIMIT_PER_HOUR", "20"))
DAILY_LIMIT = int(os.getenv("DAILY_QUESTION_LIMIT", "300"))
_hits: dict[str, deque] = defaultdict(deque)
_daily = {"day": "", "count": 0}
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    # Behind Lambda Function URLs / proxies, the real IP is the first entry
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(ip: str) -> None:
    """In-memory limits. Each server instance counts separately, so on AWS
    also cap Lambda concurrency and set an OpenAI budget."""
    now = time.time()
    today = time.strftime("%Y-%m-%d")
    with _lock:
        if _daily["day"] != today:
            _daily.update(day=today, count=0)
        if _daily["count"] >= DAILY_LIMIT:
            raise HTTPException(429, "Daily question limit reached. Please try again tomorrow.")
        hits = _hits[ip]
        while hits and now - hits[0] > 3600:
            hits.popleft()
        if len(hits) >= PER_IP_LIMIT:
            raise HTTPException(429, f"Limit of {PER_IP_LIMIT} questions per hour reached.")
        hits.append(now)
        _daily["count"] += 1


# ---------------------------------------------------------------------------
# Request / response models (these also generate the /docs page)
# ---------------------------------------------------------------------------

class Settings(BaseModel):
    k: int = Field(6, ge=2, le=12, description="Reviews to retrieve")
    search_type: Literal["mmr", "similarity"] = "mmr"
    use_filters: bool = True
    translate: bool = True
    grounded: bool = True


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=500)
    settings: Settings = Settings()


class Source(BaseModel):
    id: int
    text: str
    score: int
    category: str | None
    customer_state: str | None
    is_late: int | None
    review_date: str | None


class Table(BaseModel):
    columns: list[str]
    rows: list[list]


class AskResponse(BaseModel):
    route: str
    answer: str
    sql: str | None = None
    sql_error: str | None = None
    table: Table | None = None
    sources: list[Source] = []
    search_plan: dict | None = None
    seconds: float


def to_table(df) -> Table:
    # to_json handles NaN -> null and numpy types
    data = json.loads(df.to_json(orient="split", index=False))
    return Table(columns=data["columns"], rows=data["data"])


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

EXAMPLES = [
    "What was the monthly revenue trend in 2017?",
    "Which 5 states have the highest late-delivery rate?",
    "What do customers complain about most?",
    "Which category with at least 100 orders has the lowest average review score, and what do customers say about it?",
    "Does late delivery hurt review scores, and what do late customers say?",
    "What is the company's refund policy?",
]


@app.get("/api/health")
def health():
    return {"status": "ok", "database": config.DB_PATH.exists(), "index": config.INDEX_DIR.exists()}


@app.get("/api/examples")
def examples() -> list[str]:
    return EXAMPLES


@app.post("/api/ask", response_model=AskResponse)
def ask(body: AskRequest, request: Request):
    check_rate_limit(client_ip(request))
    start = time.time()
    s = body.settings
    try:
        res = answer(body.question.strip(), RAGConfig(
            k=s.k, search_type=s.search_type, use_filters=s.use_filters,
            translate=s.translate, grounded=s.grounded))
    except Exception as e:      # e.g. OpenAI outage or quota
        raise HTTPException(502, f"The assistant failed to answer: {type(e).__name__}") from e

    return AskResponse(
        route=res.route,
        answer=res.answer,
        sql=res.sql,
        sql_error=res.sql_error,
        table=to_table(res.table) if res.table is not None else None,
        sources=[Source(id=i, text=d.page_content, **{
            k: d.metadata.get(k) for k in ("score", "category", "customer_state", "is_late", "review_date")})
            for i, d in enumerate(res.sources, 1)],
        search_plan=res.search_plan,
        seconds=round(time.time() - start, 2),
    )


def kpi_views() -> list[str]:
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    names = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='view' AND name LIKE 'kpi_%' ORDER BY name")]
    con.close()
    return names


@app.get("/api/kpis")
def list_kpis() -> list[str]:
    return kpi_views()


@app.get("/api/kpis/{name}", response_model=Table)
def get_kpi(name: str):
    if name not in kpi_views():       # whitelist: never put user input in SQL
        raise HTTPException(404, f"Unknown KPI view: {name}")
    import pandas as pd
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    try:
        return to_table(pd.read_sql(f"SELECT * FROM {name}", con))
    finally:
        con.close()


# ---------------------------------------------------------------------------
# React app (built files), with fallback to index.html for client-side routes
# ---------------------------------------------------------------------------

DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        file = (DIST / path).resolve()
        if path and file.is_file() and DIST in file.parents:
            return FileResponse(file)
        return FileResponse(DIST / "index.html")
