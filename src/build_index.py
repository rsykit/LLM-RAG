"""Embed customer reviews with OpenAI and save them in a FAISS index.

Run from the project root:
    python -m src.build_index              # all ~41k reviews (well under $1)
    python -m src.build_index --limit 2000 # small, cheap index for testing
"""
import argparse
import sqlite3

import pandas as pd
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document

from src import config

BATCH = 2000   # documents per embedding batch (just for progress output)


def load_documents(limit: int | None = None) -> list[Document]:
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    sql = "SELECT * FROM review_docs ORDER BY review_id, order_id"
    if limit:
        sql += f" LIMIT {int(limit)}"
    df = pd.read_sql(sql, con)
    con.close()

    docs = []
    for r in df.itertuples():
        # The title is often a useful summary ("Produto com defeito"), so keep it
        text = f"{r.title}. {r.message}" if isinstance(r.title, str) and r.title.strip() else r.message
        docs.append(Document(
            page_content=text.strip(),
            # Metadata is stored alongside each vector and used for filtering
            metadata={
                "review_id": r.review_id,
                "order_id": r.order_id,
                "score": int(r.review_score),
                "category": r.category,
                "customer_state": r.customer_state,
                "is_late": None if pd.isna(r.is_late) else int(r.is_late),
                "review_date": r.review_date,
            },
        ))
    return docs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only index the first N reviews")
    args = parser.parse_args()

    docs = load_documents(args.limit)
    print(f"Embedding {len(docs):,} reviews with {config.EMBED_MODEL}...")

    # Reviews are short (median 53 characters, max 208), so each review is
    # one chunk: splitting them would only cut sentences apart.
    embeddings = config.get_embeddings()
    db = None
    for start in range(0, len(docs), BATCH):
        batch = docs[start:start + BATCH]
        if db is None:
            db = FAISS.from_documents(batch, embeddings)
        else:
            db.add_documents(batch)
        print(f"  {min(start + BATCH, len(docs)):>6,} / {len(docs):,}")

    config.INDEX_DIR.parent.mkdir(parents=True, exist_ok=True)
    db.save_local(str(config.INDEX_DIR))
    print("Saved index to", config.INDEX_DIR.relative_to(config.ROOT))


if __name__ == "__main__":
    main()
