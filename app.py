"""Streamlit chat interface.  Run:  streamlit run app.py"""
import os

import streamlit as st

from src import config
from src.rag import RAGConfig
from src.router import Answer, answer

TABLEAU_URL = os.getenv("TABLEAU_URL", "")   # set in .env once published

EXAMPLES = [
    "What was the monthly revenue trend in 2017?",
    "Which 5 states have the highest late-delivery rate?",
    "What do customers complain about most?",
    "Which category with at least 100 orders has the lowest average review score, and what do customers say about it?",
    "Does late delivery hurt review scores, and what do late customers say?",
    "What is the company's refund policy?",
]
ROUTE_LABELS = {"sql": "🗄️ SQL", "docs": "📝 Reviews (RAG)", "both": "🗄️ SQL + 📝 Reviews"}

st.set_page_config(page_title="Olist Analytics Assistant", page_icon="📊", layout="wide")

# --- Sidebar -----------------------------------------------------------------
with st.sidebar:
    st.header("📊 Olist Analytics Assistant")
    st.caption("Ask about ~96k e-commerce orders and ~41k customer reviews. "
               "Each question is routed to SQL, review search, or both.")
    if TABLEAU_URL:
        st.link_button("Open Tableau dashboard", TABLEAU_URL)

    st.subheader("Try asking")
    for q in EXAMPLES:
        if st.button(q, width="stretch"):
            st.session_state.pending = q

    with st.expander("Retrieval settings"):
        k = st.slider("Reviews retrieved (k)", 2, 12, 6)
        mmr = st.toggle("MMR (diverse results)", True)
        filters = st.toggle("Metadata filters", True)
        translate = st.toggle("Translate query to Portuguese", True)
        grounded = st.toggle("Grounded prompt (cite / refuse)", True)
    cfg = RAGConfig(k=k, search_type="mmr" if mmr else "similarity",
                    use_filters=filters, translate=translate, grounded=grounded)

    if st.button("Clear chat"):
        st.session_state.messages = []


# --- Setup checks --------------------------------------------------------------
problems = []
if not os.getenv("OPENAI_API_KEY", "").startswith("sk-") or os.getenv("OPENAI_API_KEY") == "sk-...":
    problems.append("Add your OpenAI key to `.env` as `OPENAI_API_KEY=sk-...`")
if not config.DB_PATH.exists():
    problems.append("Build the database: `python -m src.load_db`")
if not config.INDEX_DIR.exists():
    problems.append("Build the review index: `python -m src.build_index`")
if problems:
    st.error("Setup needed:\n\n" + "\n".join(f"- {p}" for p in problems))
    st.stop()


# --- Rendering -----------------------------------------------------------------
def show(res: Answer):
    st.caption(f"Answered via {ROUTE_LABELS.get(res.route, res.route)}")
    st.markdown(res.answer)

    if res.sql:
        with st.expander("SQL query and result"):
            st.code(res.sql, language="sql")
            if res.table is not None:
                st.dataframe(res.table, width="stretch", hide_index=True)
            if res.sql_error:
                st.error(res.sql_error)

    if res.sources:
        with st.expander(f"Sources ({len(res.sources)} reviews)"):
            if res.search_plan:
                st.caption("Search plan: " + ", ".join(f"{k}={v}" for k, v in res.search_plan.items()))
            for i, d in enumerate(res.sources, 1):
                md = d.metadata
                late = " · late delivery" if md.get("is_late") == 1 else ""
                st.markdown(f"**[{i}]** {'★' * md['score']}{'☆' * (5 - md['score'])} · "
                            f"`{md.get('category')}` · {md.get('customer_state')}{late}  \n"
                            f"{d.page_content}")


# --- Chat ----------------------------------------------------------------------
st.title("Ask your data")
st.session_state.setdefault("messages", [])

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        if msg["role"] == "user":
            st.markdown(msg["content"])
        else:
            show(msg["content"])

question = st.chat_input("Ask a question about orders, revenue, deliveries or reviews...")
question = question or st.session_state.pop("pending", None)

if question:
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            try:
                res = answer(question, cfg)
            except Exception as e:
                st.error(f"Something went wrong: {e}")
                st.stop()
        show(res)
    st.session_state.messages.append({"role": "assistant", "content": res})
