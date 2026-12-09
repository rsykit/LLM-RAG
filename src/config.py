"""Shared paths and model settings.

Paths are built from this file's location, so scripts work no matter
which folder you run them from.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

RAW_DIR = ROOT / "data" / "raw"
DB_PATH = ROOT / "data" / "olist.db"
TABLEAU_DIR = ROOT / "data" / "tableau"
INDEX_DIR = ROOT / "index" / "faiss_reviews"
KPI_SQL = ROOT / "sql" / "kpis.sql"

# Override in .env if you want different models
CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")
EMBED_MODEL = os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-small")


def get_llm():
    """Chat model used for routing, SQL writing, answering and judging."""
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(model=CHAT_MODEL, temperature=0)


def get_embeddings():
    from langchain_openai import OpenAIEmbeddings
    return OpenAIEmbeddings(model=EMBED_MODEL)
