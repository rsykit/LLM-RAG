"""Natural language -> read-only SQLite query -> result table.

Safety:
  * the database is opened read-only (mode=ro), so writes fail at the source
  * only a single SELECT/WITH statement is accepted
  * long-running queries are aborted
If the database rejects a query, the error is sent back to the LLM once
so it can fix its own mistake.
"""
import re
import sqlite3
from dataclasses import dataclass

import pandas as pd

from src import config

# Tables/views the LLM may use, most useful first
TABLES = [
    "kpi_monthly", "kpi_category", "kpi_state", "kpi_delivery_vs_review", "kpi_seller",
    "order_facts", "review_docs",
    "orders", "order_items", "order_payments", "order_reviews",
    "products", "customers", "sellers",
]

NOTES = """Notes:
- Prefer the kpi_* views, then order_facts, then raw tables.
- order_facts has one row per order: revenue (total paid), month ('YYYY-MM'),
  category (English, from the most expensive item), customer_state,
  delivery_days, days_late (negative = early), is_late (1/0), review_score.
- Revenue/KPIs should only count order_status = 'delivered' unless asked otherwise.
- Dates are TEXT 'YYYY-MM-DD HH:MM:SS'; use strftime()/date()/julianday().
- Categories are lowercase English with underscores, e.g. 'health_beauty', 'bed_bath_table'.
- States are 2-letter codes, e.g. 'SP' (Sao Paulo), 'RJ' (Rio de Janeiro).
- Data covers Sep 2016 to Oct 2018. Currency is Brazilian real (BRL).
- review_docs: reviews WITH a text comment (message is Portuguese)."""

PROMPT = """You write SQLite queries for an e-commerce analytics database.

Schema:
{schema}

{notes}

Question: {question}
{error}
Write ONE SQLite SELECT query that answers the question. Return a small,
readable result (aggregate, ORDER BY, LIMIT 20 or less) with clear column
aliases. Return only the SQL, no explanation."""

FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum)\b", re.I)
# (REPLACE isn't listed: it's also a harmless string function, and
#  REPLACE INTO would fail anyway because the connection is read-only)
MAX_STEPS = 50_000_000   # SQLite VM steps before a query is aborted (a few seconds)


@dataclass
class SQLResult:
    sql: str
    table: pd.DataFrame | None = None
    error: str | None = None


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    steps = {"n": 0}

    def guard():                 # called every 10k VM steps; non-zero aborts
        steps["n"] += 10_000
        return steps["n"] > MAX_STEPS
    con.set_progress_handler(guard, 10_000)
    return con


_schema_cache: str | None = None


def schema() -> str:
    """Compact schema: one line per table, 'name(col type, ...)'."""
    global _schema_cache
    if _schema_cache is None:
        con = connect()
        lines = []
        for t in TABLES:
            cols = con.execute(f"SELECT name, type FROM pragma_table_info('{t}')").fetchall()
            lines.append(f"{t}(" + ", ".join(f"{c} {ty or ''}".strip() for c, ty in cols) + ")")
        con.close()
        _schema_cache = "\n".join(lines)
    return _schema_cache


def clean_sql(text: str) -> str:
    text = re.sub(r"```(?:sql)?", "", text, flags=re.I).strip()
    return text.rstrip(";").strip()


def validate(sql: str) -> None:
    if not re.match(r"^\s*(select|with)\b", sql, re.I):
        raise ValueError("Only SELECT queries are allowed.")
    if ";" in sql:
        raise ValueError("Only one statement is allowed.")
    if FORBIDDEN.search(sql):
        raise ValueError("Query contains a forbidden keyword.")


def run(sql: str) -> pd.DataFrame:
    validate(sql)
    con = connect()
    try:
        return pd.read_sql(sql, con).head(200)
    finally:
        con.close()


def ask_sql(question: str, retries: int = 1) -> SQLResult:
    llm = config.get_llm()
    error_note = ""
    sql = ""
    for _ in range(retries + 1):
        prompt = PROMPT.format(schema=schema(), notes=NOTES, question=question, error=error_note)
        sql = clean_sql(llm.invoke(prompt).content)
        try:
            return SQLResult(sql=sql, table=run(sql))
        except Exception as e:     # bad SQL, forbidden statement or timeout
            error_note = (f"\nYour previous query failed.\nQuery: {sql}\n"
                          f"Error: {e}\nFix the query.\n")
            last_error = str(e)
    return SQLResult(sql=sql, error=last_error)
