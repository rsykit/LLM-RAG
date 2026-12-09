"""Query router: send each question to SQL, RAG, or both, then answer it.

  sql   numbers, totals, trends, rankings        -> text-to-SQL
  docs  opinions, reasons, themes from reviews   -> RAG over reviews
  both  a number AND the why behind it           -> SQL first, then RAG
        focused by the SQL result (e.g. filtered to the worst category)
"""
from dataclasses import dataclass, field

import pandas as pd
from langchain_core.documents import Document

from src import config
from src.rag import RAGConfig, generate_answer, retrieve
from src.text_to_sql import ask_sql

ROUTES = ("sql", "docs", "both")

ROUTER_PROMPT = """Classify the user's question about a Brazilian e-commerce marketplace.

Data available:
- database tables: orders, revenue, payments, delivery times, product
  categories, customer states, sellers, review star scores
- customer review TEXT (what customers wrote)

Labels:
- sql:  needs numbers, counts, totals, averages, trends or rankings from the tables
- docs: needs opinions, reasons, themes or quotes from review text
- both: needs a number/ranking AND an explanation from review text

Examples:
Q: What was total revenue in 2017? -> sql
Q: Which 5 states have the highest late-delivery rate? -> sql
Q: What do customers complain about most? -> docs
Q: How do customers describe damaged products? -> docs
Q: Which category has the lowest review score, and why? -> both
Q: Does late delivery hurt review scores, and what do late customers say? -> both
Q: What is the company's refund policy? -> docs

Q: {question}
Answer with only the label."""


@dataclass
class Answer:
    question: str
    route: str
    answer: str
    sql: str | None = None
    table: pd.DataFrame | None = None
    sql_error: str | None = None
    sources: list[Document] = field(default_factory=list)
    search_plan: dict | None = None


def route(question: str) -> str:
    label = config.get_llm().invoke(ROUTER_PROMPT.format(question=question)).content
    label = label.strip().strip(".'\"`").lower()
    return label if label in ROUTES else "docs"   # safe fallback


def answer(question: str, cfg: RAGConfig = RAGConfig(), forced_route: str | None = None,
           sql_cache: dict | None = None) -> Answer:
    """Full pipeline. sql_cache lets the evaluation reuse SQL results across configs."""
    kind = forced_route or route(question)
    result = Answer(question=question, route=kind, answer="")

    if kind in ("sql", "both"):
        if sql_cache is not None and question in sql_cache:
            sql_res = sql_cache[question]
        else:
            hint = ("This question also asks about customer opinions; another system "
                    "searches the review text. Answer ONLY the numeric/ranking part."
                    if kind == "both" else "")
            sql_res = ask_sql(question, hint=hint)
            if sql_cache is not None:
                sql_cache[question] = sql_res
        result.sql, result.table, result.sql_error = sql_res.sql, sql_res.table, sql_res.error

    if kind in ("docs", "both"):
        sql_context = None
        if result.table is not None and len(result.table):
            sql_context = result.table.head(10).to_string(index=False)
        result.sources, result.search_plan = retrieve(question, cfg, sql_context)

    if kind == "sql" and result.table is None:
        result.answer = f"I couldn't run a database query for that question ({result.sql_error})."
        return result

    result.answer = generate_answer(question, result.sources, sql=result.sql,
                                    table=result.table, grounded=cfg.grounded)
    return result
