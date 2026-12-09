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
- kpi_* views are ALREADY aggregated (one row per month / category / state /
  delivery bucket / seller). Select and filter their columns directly, e.g.
  SELECT category, avg_review_score FROM kpi_category WHERE orders >= 100
  ORDER BY avg_review_score LIMIT 1. Don't GROUP BY or COUNT() them again.
- order_facts has one row per order: revenue (total paid), month ('YYYY-MM'),
  category (English, from the most expensive item), customer_state,
  delivery_days, days_late (negative = early), is_late (1/0), review_score.
- Two different 'days' columns: delivery_days = days from purchase to
  delivery (speed); days_late = days after the ESTIMATED date (lateness,
  <= 0 means on time). For lateness use days_late or is_late. Review score by
  how late the delivery was is precomputed in kpi_delivery_vs_review.
- Revenue/KPIs should only count order_status = 'delivered' unless asked otherwise.
- Timestamps (e.g. purchased_at, order_purchase_timestamp) are TEXT
  'YYYY-MM-DD HH:MM:SS'; use strftime()/date()/julianday() on them.
- The month columns (order_facts.month, kpi_monthly.month) are TEXT 'YYYY-MM',
  NOT dates: strftime() returns NULL on them. Filter a year with
  month LIKE '2017-%' or substr(month, 1, 4) = '2017'.
- Categories are lowercase English with underscores, e.g. 'health_beauty', 'bed_bath_table'.
- States are 2-letter codes, e.g. 'SP' (Sao Paulo), 'RJ' (Rio de Janeiro).
- Data covers Sep 2016 to Oct 2018. Currency is Brazilian real (BRL).
- review_docs: only reviews WITH a text comment (message is Portuguese). For
  review score statistics use order_reviews (all reviews) or order_facts.
- Never return review text or GROUP_CONCAT comments: review text is
  searched separately. Return numbers, names and rankings only."""

PROMPT = """You write SQLite queries for an e-commerce analytics database.

Schema:
{schema}

{notes}

Question: {question}
{hint}{error}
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
    """Compact schema: one line per table, 'name(col type, ...)', plus two
    sample rows for each kpi_* view so the model sees what they contain."""
    global _schema_cache
    if _schema_cache is None:
        con = connect()
        lines = []
        for t in TABLES:
            cols = con.execute(f"SELECT name, type FROM pragma_table_info('{t}')").fetchall()
            lines.append(f"{t}(" + ", ".join(f"{c} {ty or ''}".strip() for c, ty in cols) + ")")
            if t.startswith("kpi_"):
                for row in con.execute(f"SELECT * FROM {t} LIMIT 2"):
                    lines.append("  e.g. " + ", ".join(f"{c[0]}={v}" for c, v in zip(cols, row)))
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


def is_empty(df: pd.DataFrame) -> bool:
    """No rows, or every value NULL (e.g. SUM over zero matching rows)."""
    return len(df) == 0 or bool(df.isna().all().all())


def ask_sql(question: str, retries: int = 1, hint: str = "") -> SQLResult:
    """hint: extra instruction, e.g. which part of a mixed question to answer."""
    llm = config.get_llm()
    error_note = ""
    result = SQLResult(sql="")
    for attempt in range(retries + 1):
        prompt = PROMPT.format(schema=schema(), notes=NOTES, question=question,
                               hint=f"{hint}\n" if hint else "", error=error_note)
        sql = clean_sql(llm.invoke(prompt).content)
        try:
            table = run(sql)
        except Exception as e:     # bad SQL, forbidden statement or timeout
            result = SQLResult(sql=sql, error=str(e))
            error_note = (f"\nYour previous query failed.\nQuery: {sql}\n"
                          f"Error: {e}\nFix the query.\n")
            continue
        result = SQLResult(sql=sql, table=table)
        if not is_empty(table):
            return result
        # Empty is often a wrong filter (e.g. a date format mistake), but it
        # can also be the true answer (no data for 2020): retry once, and if
        # it's still empty, return it so the answer step says there's no data
        error_note = (f"\nYour previous query returned no data (no rows or only NULLs).\n"
                      f"Query: {sql}\nCheck the filters and column formats in the notes. "
                      "If the data truly has nothing for this question, return the same query.\n")
    return result
