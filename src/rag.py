"""Retrieval-augmented generation over customer reviews.

Pipeline for one question:
  1. plan_search()     LLM turns the question into a Portuguese search query
                       plus optional metadata filters (category, state, score...)
  2. retrieve()        FAISS similarity or MMR search, with those filters
  3. generate_answer() LLM answers ONLY from the retrieved reviews (and SQL
                       results, if any), citing sources as [1], [2]...
"""
import json
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache

import pandas as pd
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document

from src import config

REFUSAL = "I don't have enough information to answer that."


@dataclass
class RAGConfig:
    """Retrieval settings. The evaluation compares different combinations."""
    k: int = 6                  # reviews passed to the LLM
    search_type: str = "mmr"    # "similarity" or "mmr" (diverse results)
    use_filters: bool = True    # apply metadata filters from plan_search
    translate: bool = True      # rewrite the query in Portuguese before searching
    grounded: bool = True       # strict "only from sources + cite" prompt


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def load_index() -> FAISS:
    if not config.INDEX_DIR.exists():
        raise FileNotFoundError("No FAISS index found. Run: python -m src.build_index")
    # allow_dangerous_deserialization: FAISS metadata is stored with pickle.
    # Safe here because we built this file ourselves; never load one you didn't.
    return FAISS.load_local(str(config.INDEX_DIR), config.get_embeddings(),
                            allow_dangerous_deserialization=True)


@lru_cache(maxsize=1)
def known_values() -> dict[str, set[str]]:
    """Valid categories and states, used to reject made-up filter values."""
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    cats = {r[0] for r in con.execute("SELECT DISTINCT category FROM review_docs")}
    states = {r[0] for r in con.execute("SELECT DISTINCT customer_state FROM review_docs")}
    con.close()
    cats.discard(None)
    states.discard(None)
    return {"category": cats, "customer_state": states}


# ---------------------------------------------------------------------------
# 1. Plan the search
# ---------------------------------------------------------------------------

PLAN_PROMPT = """You prepare a semantic search over Brazilian e-commerce customer reviews.
The reviews are written in Portuguese. Each review has metadata:
  score (1-5 stars), category (product category), customer_state (2-letter
  Brazilian state code), is_late (1 if the delivery was late, else 0).

Valid categories: {categories}
Valid states: {states}

Question: {question}
{sql_context}
Return ONLY a JSON object with these keys:
  "search_query": short Portuguese phrase describing the review content to look for
  "category": a valid category or null
  "customer_state": a valid state code or null
  "max_score": integer 1-5 to keep only reviews with score <= it, or null
  "min_score": integer 1-5 to keep only reviews with score >= it, or null
  "is_late": 0, 1 or null

Only set a filter when the question (or the database result) clearly asks for it.
Complaints / problems / unhappy -> max_score 2. Praise / happy -> min_score 4."""


def _parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        return json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        return {}


def plan_search(question: str, sql_context: str | None = None) -> dict:
    """Ask the LLM for a search query + filters; drop any invalid values."""
    vals = known_values()
    prompt = PLAN_PROMPT.format(
        categories=", ".join(sorted(vals["category"])),
        states=", ".join(sorted(vals["customer_state"])),
        question=question,
        sql_context=f"\nDatabase result for this question:\n{sql_context}\n" if sql_context else "",
    )
    raw = _parse_json(config.get_llm().invoke(prompt).content)

    plan = {"search_query": raw.get("search_query") or question}
    for key in ("category", "customer_state"):
        if raw.get(key) in vals[key]:
            plan[key] = raw[key]
    for key in ("max_score", "min_score"):
        if isinstance(raw.get(key), int) and 1 <= raw[key] <= 5:
            plan[key] = raw[key]
    if raw.get("is_late") in (0, 1):
        plan["is_late"] = raw["is_late"]
    return plan


def make_filter(plan: dict):
    """Turn a plan into a function FAISS calls on each document's metadata."""
    checks = []
    for key in ("category", "customer_state", "is_late"):
        if key in plan:
            checks.append(lambda md, k=key: md.get(k) == plan[k])
    if "max_score" in plan:
        checks.append(lambda md: md["score"] <= plan["max_score"])
    if "min_score" in plan:
        checks.append(lambda md: md["score"] >= plan["min_score"])
    if not checks:
        return None
    return lambda md: all(check(md) for check in checks)


# ---------------------------------------------------------------------------
# 2. Retrieve
# ---------------------------------------------------------------------------

def retrieve(question: str, cfg: RAGConfig = RAGConfig(),
             sql_context: str | None = None) -> tuple[list[Document], dict]:
    if cfg.translate or cfg.use_filters:
        plan = plan_search(question, sql_context)
    else:
        plan = {"search_query": question}

    query = plan["search_query"] if cfg.translate else question
    filt = make_filter(plan) if cfg.use_filters else None
    if not cfg.use_filters:
        plan = {"search_query": query}

    db = load_index()
    # FAISS fetches fetch_k candidates first, then applies the filter, so
    # fetch many more when filtering to still end up with k results
    fetch_k = 400 if filt else max(30, cfg.k * 5)

    def search(f):
        if cfg.search_type == "mmr":
            return db.max_marginal_relevance_search(query, k=cfg.k, fetch_k=fetch_k, filter=f)
        return db.similarity_search(query, k=cfg.k, fetch_k=fetch_k, filter=f)

    docs = search(filt)
    if filt and not docs:          # filters too strict -> search without them
        docs = search(None)
        plan["filters_dropped"] = True
    return docs, plan


# ---------------------------------------------------------------------------
# 3. Generate
# ---------------------------------------------------------------------------

GROUNDED_SYSTEM = f"""You are a business analyst for a Brazilian e-commerce marketplace.
Answer the question using ONLY the context below: database results and/or
customer reviews (reviews are in Portuguese; answer in English).

Rules:
- Every claim about reviews must cite its source number, e.g. [2] or [1][4].
- Quote numbers from the database result exactly; don't compute new ones
  unless it's simple arithmetic on those numbers.
- Reviews are a small sample: describe themes ("several reviews mention..."),
  never invent percentages from them.
- If the context doesn't answer the question, reply exactly:
  "{REFUSAL}"
"""

PLAIN_SYSTEM = "You are a helpful business analyst. Answer the question."


def format_sources(docs: list[Document]) -> str:
    lines = []
    for i, d in enumerate(docs, 1):
        md = d.metadata
        late = "late delivery" if md.get("is_late") == 1 else "on time"
        lines.append(f"[{i}] ({md['score']}★, {md.get('category')}, {md.get('customer_state')}, "
                     f"{late}) {d.page_content}")
    return "\n".join(lines)


def generate_answer(question: str, docs: list[Document] | None = None,
                    sql: str | None = None, table: pd.DataFrame | None = None,
                    grounded: bool = True) -> str:
    parts = []
    if table is not None:
        shown = table.head(30).to_string(index=False) if len(table) else "(no rows)"
        parts.append(f"Database result (SQL: {sql}):\n{shown}")
    if docs:
        parts.append("Customer reviews:\n" + format_sources(docs))
    context = "\n\n".join(parts) or "(no context found)"

    messages = [
        ("system", (GROUNDED_SYSTEM if grounded else PLAIN_SYSTEM) + "\n\nContext:\n" + context),
        ("human", question),
    ]
    return config.get_llm().invoke(messages).content.strip()


def answer(question: str, cfg: RAGConfig = RAGConfig()) -> tuple[str, list[Document]]:
    """Reviews-only question -> (answer, source documents)."""
    docs, _ = retrieve(question, cfg)
    return generate_answer(question, docs, grounded=cfg.grounded), docs
