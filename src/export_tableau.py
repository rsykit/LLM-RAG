"""Export every kpi_* view to CSV for Tableau Public (which can't read SQLite).

Run from the project root:  python -m src.export_tableau
"""
import sqlite3

import pandas as pd

from src.config import DB_PATH, TABLEAU_DIR


def main():
    TABLEAU_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)

    views = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='view' AND name LIKE 'kpi_%' ORDER BY name")]
    for view in views:
        df = pd.read_sql(f"SELECT * FROM {view}", con)
        out = TABLEAU_DIR / f"{view}.csv"
        df.to_csv(out, index=False)
        print(f"{view:<24} {len(df):>5} rows -> {out.relative_to(DB_PATH.parent.parent)}")

    # Order-level table so Tableau can filter/drill down by month, state, category
    df = pd.read_sql("SELECT * FROM order_facts WHERE order_status = 'delivered'", con)
    df.to_csv(TABLEAU_DIR / "order_facts.csv", index=False)
    print(f"{'order_facts':<24} {len(df):>5} rows -> data/tableau/order_facts.csv")
    con.close()


if __name__ == "__main__":
    main()
