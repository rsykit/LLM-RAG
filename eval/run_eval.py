"""Evaluate routing, SQL accuracy, retrieval relevance, faithfulness and refusals.

Run from the project root:
    python -m eval.run_eval              # all configurations
    python -m eval.run_eval --limit 5    # quick check on the first 5 questions

Writes eval/results.md (summary table) and eval/results_detail.json.
Cost: roughly 500 small LLM calls for the full run (well under $1 with a mini model).
"""
import argparse
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from src import config
from src.rag import RAGConfig, format_sources
from src.router import answer, route

HERE = Path(__file__).resolve().parent

# Each step adds one improvement on top of the previous one.
# All use k=6 so Precision@k is comparable across rows.
CONFIGS = {
    "1. Baseline (similarity search, plain prompt)":
        RAGConfig(k=6, search_type="similarity", use_filters=False, translate=False, grounded=False),
    "2. + MMR (diverse results)":
        RAGConfig(k=6, search_type="mmr", use_filters=False, translate=False, grounded=False),
    "3. + Portuguese query + metadata filters":
        RAGConfig(k=6, search_type="mmr", use_filters=True, translate=True, grounded=False),
    "4. + Grounded prompt (cite / refuse)":
        RAGConfig(k=6, search_type="mmr", use_filters=True, translate=True, grounded=True),
}


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def sql_correct(table, expected) -> bool:
    """Does the expected value appear anywhere in the result table?"""
    if table is None or not len(table):
        return False
    for value in table.astype(object).values.ravel():
        if isinstance(expected, str):
            if isinstance(value, str) and expected.lower() in value.lower():
                return True
        else:
            try:
                v = float(value)
            except (TypeError, ValueError):
                continue
            # accept 0.214 vs 21.4 (rate vs percent) and small rounding
            for candidate in (v, v * 100, v / 100):
                if math.isclose(candidate, expected, rel_tol=0.01):
                    return True
    return False


def ask_judge(prompt: str) -> str:
    return config.get_llm().invoke(prompt).content.strip()


def judge_relevance(question: str, docs) -> float | None:
    """Precision@k: share of retrieved reviews relevant to the question."""
    if not docs:
        return None
    reply = ask_judge(
        f"Question: {question}\n\nCustomer reviews (Portuguese):\n{format_sources(docs)}\n\n"
        "Which reviews contain information useful for answering the question? "
        "Reply with ONLY a JSON list of their numbers, e.g. [1, 3]. Reply [] if none.")
    match = re.search(r"\[[\d,\s]*\]", reply)
    ids = set(json.loads(match.group(0))) if match else set()
    return len({i for i in ids if 1 <= i <= len(docs)}) / len(docs)


def judge_refused(question: str, text: str) -> bool:
    reply = ask_judge(
        f"Question: {question}\nAnswer: {text}\n\n"
        "Does the answer say it cannot answer / the information is not available, "
        "instead of providing an answer? Reply YES or NO.")
    return reply.upper().startswith("YES")


def judge_faithful(res) -> bool:
    context = []
    if res.table is not None:
        context.append(f"Database result:\n{res.table.head(30).to_string(index=False)}")
    if res.sources:
        context.append("Reviews:\n" + format_sources(res.sources))
    reply = ask_judge(
        "Context:\n" + ("\n\n".join(context) or "(none)") +
        f"\n\nQuestion: {res.question}\nAnswer: {res.answer}\n\n"
        "Is EVERY factual claim in the answer supported by the context? General "
        "framing sentences are fine; invented numbers, quotes or facts are not. "
        "Reply SUPPORTED or UNSUPPORTED.")
    return reply.upper().startswith("SUPPORTED")


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def evaluate_one(q: dict, predicted_route: str, cfg: RAGConfig, sql_cache: dict) -> dict:
    res = answer(q["question"], cfg, forced_route=predicted_route, sql_cache=sql_cache)
    row = {"id": q["id"], "question": q["question"], "route": res.route,
           "answer": res.answer, "sql": res.sql}

    if "expected" in q:
        row["sql_correct"] = sql_correct(res.table, q["expected"])
    if res.sources:
        row["precision"] = judge_relevance(q["question"], res.sources)

    refused = judge_refused(q["question"], res.answer)
    row["refused"] = refused
    if not q.get("unanswerable") and not refused:
        row["faithful"] = judge_faithful(res)
    return row


def mean(values) -> float | None:
    values = [float(v) for v in values if v is not None]
    return sum(values) / len(values) if values else None


def pct(x) -> str:
    return "–" if x is None else f"{x:.0%}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    questions = json.loads((HERE / "questions.json").read_text())[:args.limit]

    # Routing doesn't depend on the RAG config: do it once
    with ThreadPoolExecutor(args.workers) as pool:
        routes = list(pool.map(lambda q: route(q["question"]), questions))
    router_acc = mean(r == q["route"] for r, q in zip(routes, questions))
    print(f"Router accuracy: {router_acc:.0%}")

    sql_cache: dict = {}   # SQL is generated once and shared by all configs
    summary, detail = [], {}
    for name, cfg in CONFIGS.items():
        print(f"Running {name}...")
        with ThreadPoolExecutor(args.workers) as pool:
            rows = list(pool.map(lambda qr: evaluate_one(qr[0], qr[1], cfg, sql_cache),
                                 zip(questions, routes)))
        answerable = [r for r, q in zip(rows, questions) if not q.get("unanswerable")]
        unanswerable = [r for r, q in zip(rows, questions) if q.get("unanswerable")]
        summary.append({
            "config": name,
            "sql_accuracy": mean(r["sql_correct"] for r in rows if "sql_correct" in r),
            "precision": mean(r.get("precision") for r in answerable),
            "faithfulness": mean(r["faithful"] for r in answerable if "faithful" in r),
            "answer_rate": mean(not r["refused"] for r in answerable),
            "correct_refusals": mean(r["refused"] for r in unanswerable),
        })
        detail[name] = {"config": asdict(cfg), "rows": rows}

    header = ("| Configuration | SQL accuracy | Precision@k | Faithfulness "
              "| Answered (answerable Qs) | Correct refusals |\n|---|---|---|---|---|---|\n")
    table = header + "\n".join(
        f"| {s['config']} | {pct(s['sql_accuracy'])} | {pct(s['precision'])} | "
        f"{pct(s['faithfulness'])} | {pct(s['answer_rate'])} | {pct(s['correct_refusals'])} |"
        for s in summary)

    report = (f"# Evaluation results\n\nModel: `{config.CHAT_MODEL}` · "
              f"Embeddings: `{config.EMBED_MODEL}` · Questions: {len(questions)}\n\n"
              f"**Router accuracy: {pct(router_acc)}**\n\n{table}\n\n"
              "SQL is generated once and shared by all configurations, so SQL accuracy "
              "is the same in every row.\n")
    (HERE / "results.md").write_text(report)
    (HERE / "results_detail.json").write_text(json.dumps(
        {"router_accuracy": router_acc, "routes": dict(zip([q["id"] for q in questions], routes)),
         "configs": detail}, indent=2, ensure_ascii=False, default=str))
    print("\n" + table + "\n\nSaved eval/results.md and eval/results_detail.json")


if __name__ == "__main__":
    main()
