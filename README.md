# LLM-Powered Analytics & RAG Dashboard

Ask business questions in plain English and get grounded, source-cited answers drawn from both **structured data** (SQL tables) and **unstructured text** (customer reviews).

**Stack:** Python · SQL (SQLite) · LangChain · OpenAI API · FAISS · FastAPI (REST) · React + TypeScript · Docker · AWS Lambda · Tableau

> 🌐 **Live app:** _[AWS link coming soon]_
> 📊 **Live Tableau dashboard:** _[link coming soon]_
> 🎥 **Demo:** _[GIF / screenshot coming soon]_

---

## What it does

| You ask | The system | You get |
|---|---|---|
| "What was revenue in 2017?" | Writes and runs a read-only SQL query | The number, plus the SQL it ran |
| "What do customers complain about most?" | Searches ~41k reviews semantically with FAISS | A summary citing the reviews it used |
| "Which category has the worst reviews, and why?" | Runs SQL to find the category, then searches only that category's reviews | Data plus supporting quotes |

A **query router** (one LLM classification call) decides which path each question takes.

## Key finding

Late deliveries are the strongest driver of bad reviews (`kpi_delivery_vs_review`):

| Delivery | Orders | Avg review score | Share of 1–2★ reviews |
|---|---|---|---|
| On time or early | 89,443 | **4.29** | 9% |
| 1–3 days late | 1,852 | 3.29 | 32% |
| 4–7 days late | 1,748 | 2.11 | 68% |
| 8–14 days late | 1,446 | **1.67** | 80% |
| 15+ days late | 1,335 | 1.73 | 78% |

## Architecture

```
          Olist CSVs (orders, payments, products, reviews, ...)
                 │
        ┌────────┴──────────┐
        ▼                   ▼
  SQLite warehouse     review_docs (review text + category,
  order_facts +        state, score, late flag)
  KPI views            → embed → FAISS index
        │                   │
        ▼                   ▼
   Text-to-SQL          Search planner (Portuguese query + filters)
   (read-only,          → MMR retrieval
    self-correcting)        │
        └─────────┬─────────┘
                  ▼
     Query Router (LLM): sql | docs | both
                  ▼
     Grounded answer with citations
                  ▼
     FastAPI REST API  ←→  React web app (chat + KPI charts)
     (Docker image on AWS Lambda, public HTTPS Function URL)

  KPI views → CSV export → Tableau dashboard
```

## Project structure

```
LLM-RAG/
├── api/
│   └── main.py             # FastAPI REST API (also serves the React build)
├── frontend/               # React + TypeScript (Vite): chat and Insights pages
├── deploy/aws/
│   ├── deploy.sh           # Build, push and deploy to AWS Lambda
│   └── destroy.sh          # Delete everything deploy.sh created
├── tests/test_api.py       # API tests (no OpenAI calls)
├── Dockerfile              # One image: React build + API, runs locally or on Lambda
├── app.py                  # Streamlit app (quick internal UI)
├── src/
│   ├── config.py           # Paths and model names
│   ├── download_data.py    # Download the Kaggle dataset into data/raw/
│   ├── load_db.py          # CSVs → SQLite, then run sql/kpis.sql
│   ├── export_tableau.py   # KPI views → CSV for Tableau
│   ├── build_index.py      # Embed reviews and build the FAISS index
│   ├── rag.py              # Search planning, retrieval, grounded answers
│   ├── text_to_sql.py      # Natural language → read-only SQL
│   └── router.py           # Route questions to SQL / RAG / both
├── sql/
│   └── kpis.sql            # order_facts, review_docs and KPI views
├── eval/
│   ├── questions.json      # 30 labeled evaluation questions
│   ├── run_eval.py         # Evaluation across retrieval configurations
│   └── results.md          # Latest evaluation results
└── data/                   # Not tracked in git (see Setup)
```

## Setup

**Requirements:** Python 3.11+, an OpenAI API key, and Node.js 20+ for the React app.

```bash
git clone <your-repo-url>
cd LLM-RAG
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file in the project root:

```
OPENAI_API_KEY=sk-...
# Optional:
# OPENAI_CHAT_MODEL=gpt-4o-mini
# OPENAI_EMBED_MODEL=text-embedding-3-small
# TABLEAU_URL=https://public.tableau.com/...
```

### Build the data

The dataset isn't included in this repo because of its size and license. These commands download the [Olist Brazilian E-Commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) and build everything from it. Run them from the project root:

```bash
python -m src.download_data    # → data/raw/*.csv (9 files)
python -m src.load_db          # → data/olist.db with KPI views
python -m src.export_tableau   # → data/tableau/*.csv
python -m src.build_index      # → index/faiss_reviews (~41k reviews, < $1)
```

Use `python -m src.build_index --limit 2000` for a small, cheap index while experimenting.

## Usage

### Web app (React + REST API)

Two terminals during development:

```bash
uvicorn api.main:app --reload --port 8000     # API, docs at http://localhost:8000/docs
cd frontend && npm install && npm run dev      # React app at http://localhost:5173
```

Or build the React app once and let FastAPI serve everything on one port:

```bash
cd frontend && npm run build && cd ..
uvicorn api.main:app --port 8000               # http://localhost:8000
```

### Streamlit (quick internal UI)

```bash
streamlit run app.py
```

Example questions:

- What was the monthly revenue trend in 2017?
- What do customers complain about most?
- Which category with at least 100 orders has the lowest review score, and what do customers say about it?
- What is the company's refund policy? _(not in the data, so the app should say it doesn't know)_

Each answer shows how it was produced: the route taken, the SQL query and result table, and the reviews it cited with their star rating, category and state. The sidebar has toggles for each retrieval setting, so you can compare them live.

## How it works

### 1. SQL analytics layer
Raw CSVs are loaded into SQLite. [`sql/kpis.sql`](sql/kpis.sql) builds:

| Object | Grain | Used for |
|---|---|---|
| `order_facts` (table) | one row per order | revenue, category, state, delivery days, lateness, review score |
| `kpi_monthly` | month | orders, revenue, AOV, on-time rate |
| `kpi_category` | product category | revenue, items sold, review score, low-review rate, late rate |
| `kpi_state` | customer state | orders, revenue, delivery days, late rate, review score |
| `kpi_delivery_vs_review` | delivery bucket | review score by days late |
| `kpi_seller` | seller (30+ orders) | revenue, review score, late rate |
| `review_docs` (table) | review with text | source text and metadata for the RAG index |

The same views feed both the Tableau dashboard and the text-to-SQL engine, so the dashboard and the chatbot report the same numbers.

### 2. Semantic search (RAG)
Each review becomes one LangChain `Document` (reviews are short: median 53 characters, so there's nothing to chunk). It carries metadata: star score, product category, customer state and a late-delivery flag. Reviews are embedded with `text-embedding-3-small` and stored in a local FAISS index.

Before searching, a **search planner** LLM call:
- rewrites the question as a **Portuguese** search query, since the reviews are in Portuguese, and
- picks **metadata filters** from the question (e.g. "complaints" → score ≤ 2, "in RJ" → state = RJ). Values that don't exist in the data are discarded.

Retrieval uses **MMR** (maximal marginal relevance) so results are relevant but not near-duplicates. If filters remove every result, it searches again without them.

### 3. Text-to-SQL
The LLM gets a compact schema plus notes on the data (date formats, category naming, which views to prefer) and writes one SQLite query. Safety:
- The database connection is opened **read-only** (`mode=ro`).
- Only a single `SELECT`/`WITH` statement is accepted.
- Long-running queries are aborted.

If the database rejects a query, the error is sent back to the LLM once so it can fix its own mistake.

### 4. Query router
A few-shot LLM call labels each question `sql`, `docs` or `both`. RAG can't reliably do arithmetic and SQL can't read opinions, so sending each question to the right engine is the first defense against hallucination. For `both`, the SQL result is passed to the search planner, so the review search focuses on what the data found (e.g. only reviews from the worst category).

### 5. Prompt design for grounding
The answer prompt tells the model to:
- answer **only** from the database result and retrieved reviews,
- cite reviews inline (`[1]`, `[2]`),
- quote database numbers exactly rather than estimating,
- describe review themes without inventing percentages from a small sample,
- reply "I don't have enough information to answer that." when the context doesn't cover the question.

## REST API

| Method | Endpoint | Returns |
|---|---|---|
| `POST` | `/api/ask` | `{question, settings}` → route, answer, SQL, result table, cited reviews, search plan |
| `GET` | `/api/kpis` | Names of the KPI views |
| `GET` | `/api/kpis/{name}` | Rows of one KPI view (whitelisted names only) |
| `GET` | `/api/examples` | Suggested questions |
| `GET` | `/api/health` | Status, used by AWS to check the app is ready |

Interactive docs (generated by FastAPI) are at `/docs`. Example:

```bash
curl -X POST localhost:8000/api/ask -H 'Content-Type: application/json' \
  -d '{"question": "What do unhappy customers in RJ complain about?"}'
```

Because a public URL spends your OpenAI credit, `/api/ask` limits questions per IP per hour (`RATE_LIMIT_PER_HOUR`, default 20) and per day overall (`DAILY_QUESTION_LIMIT`, default 300). Limits are kept in memory per server instance, so on AWS they're approximate; the Lambda concurrency cap and an OpenAI budget are the hard limits.

Tests (no OpenAI calls): `python -m pytest -q`

## Deploy to AWS

```
  Your Mac ──docker push──▶ ECR (image)
                               │
  Browser ──HTTPS──▶ Lambda Function URL ──▶ Lambda (container, arm64, 2 GB)
                                                │  FastAPI + React build
                                                │  SQLite + FAISS inside the image
                                                └──▶ SSM Parameter Store (OpenAI key)
```

**Why Lambda:** it scales to zero, so an idle portfolio app costs nothing beyond about $0.10/month of image storage. ECS Fargate needs a load balancer (~$16/month), and App Runner keeps an instance running. The trade-off is a cold start of about 10–20 seconds on the first request after a quiet period. The [Lambda Web Adapter](https://github.com/awslabs/aws-lambda-web-adapter) lets the same FastAPI container run locally and on Lambda unchanged.

**One-time setup:**
1. An AWS account. Set a billing alarm in the Billing console.
2. Install the tools: `brew install awscli` and [Docker Desktop](https://www.docker.com/products/docker-desktop/).
3. Create an IAM user with access keys (not the root account) and run `aws configure`.
4. Set a monthly budget on your OpenAI account.

**Test the image locally**, with the file system read-only like on Lambda:

```bash
docker build -t llm-rag .
docker run --rm -p 8080:8080 --read-only --tmpfs /tmp --env-file .env llm-rag
# open http://localhost:8080
```

**Deploy** (asks for your OpenAI key once and stores it encrypted in SSM; re-run to update):

```bash
bash deploy/aws/deploy.sh                     # region defaults to us-east-1 (AWS_REGION to change)
```

**Remove everything:** `bash deploy/aws/destroy.sh`

## Evaluation

[`eval/questions.json`](eval/questions.json) has 30 labeled questions: 10 SQL questions with known answers, 10 review questions, 5 that need both, and 5 that can't be answered from the data.

```bash
python -m eval.run_eval              # full run (~500 small LLM calls, well under $1)
python -m eval.run_eval --limit 5    # quick check
```

| Metric | What it measures |
|---|---|
| Router accuracy | Was the question sent to the correct engine? |
| SQL accuracy | Does the query result contain the known correct answer? |
| Precision@k | Share of retrieved reviews that are relevant (LLM judge) |
| Faithfulness | Share of answers whose claims are all supported by the context (LLM judge) |
| Answered | Share of answerable questions that got an answer (catches over-refusing) |
| Correct refusals | Share of unanswerable questions where the model declined instead of guessing |

Each configuration adds one improvement to the previous one: baseline → MMR with k=6 → Portuguese query and metadata filters → grounded prompt.

### Results

Model `gpt-4o-mini`, embeddings `text-embedding-3-small`, 30 questions. **Router accuracy: 100%.**

| Configuration | SQL accuracy | Precision@6 | Faithfulness | Answered | Correct refusals |
|---|---|---|---|---|---|
| 1. Baseline (similarity search, plain prompt) | 93% | 86% | 100% | 92% | 80% |
| 2. + MMR (diverse results) | 93% | 77% | 100% | 92% | 80% |
| 3. + Portuguese query + metadata filters | 93% | 81% | 100% | 96% | 80% |
| 4. + Grounded prompt (cite / refuse) | 93% | 81% | 100% | 88% | 100% |

What I learned:
- **SQL accuracy rose from 73% to 93%** through error analysis: telling the model that `month` is `'YYYY-MM'` text (it was calling `strftime()` on it and getting NULL), limiting SQL on mixed questions to the numeric part instead of pulling review text through `GROUP_CONCAT`, showing two sample rows of each KPI view (it was re-aggregating views that are already aggregated), and explaining `delivery_days` vs. `days_late`.
- **The grounded prompt raised correct refusals from 80% to 100%**, consistently across runs. Without it, the model described "customer opinions" about a mobile app checkout that doesn't exist in the data.
- **MMR lowered precision** (86% → 77%). Reviews are short and often repetitive, so plain similarity search already returns relevant results; MMR trades some relevance for variety. Filters recovered part of the drop.
- **Stricter grounding costs some coverage:** the answer rate fell to 88%. Those cases were partial answers that gave the number but declined the opinion part.
- With 30 questions, one question moves a metric by 4–7 points, and results vary slightly between runs even at temperature 0 (SQL accuracy was 87–93% across the last runs). Faithfulness is scored by an LLM judge. Treat these as directional.

## Tableau dashboard

Built in Tableau Public from the CSVs in `data/tableau/`:

- **KPI tiles:** revenue, orders, average order value, on-time delivery % (`kpi_monthly`)
- **Trends:** monthly revenue and order volume (`kpi_monthly`)
- **Delivery vs. reviews:** review score by days late (`kpi_delivery_vs_review`)
- **Categories:** revenue vs. average review score (`kpi_category`)
- **Geography:** late-delivery rate by state (`kpi_state`)

<img width="1512" height="860" alt="Screenshot 2026-12-08 at 10 38 57 PM" src="https://github.com/user-attachments/assets/7def9d72-392a-421e-ba97-1f6bdf90a817" />

## Limitations & next steps

- Text-to-SQL can still produce wrong but valid queries; showing the SQL lets users verify it.
- Reviews are in Portuguese; answer quality depends on the model's translation.
- The LLM judges in the evaluation are themselves models and can be wrong; spot-check `eval/results_detail.json`.
- `langchain-community` (which provides the FAISS integration) is being sunset by LangChain; a future version could use FAISS directly.
- Possible extensions: a reranker (e.g. a cross-encoder), hybrid keyword + vector search, conversation memory, and long-form documents such as policies and reports.

## Data source

[Olist Brazilian E-Commerce Public Dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) (CC BY-NC-SA 4.0).
