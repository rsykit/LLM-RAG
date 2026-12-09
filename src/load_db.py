"""Load the raw Olist CSVs into SQLite and create the KPI views.

Run from the project root:  python -m src.load_db
"""
import sqlite3

import pandas as pd

from src.config import DB_PATH, KPI_SQL, RAW_DIR

# Zip-code coordinates: 1M rows, about half the database, not used here
SKIP = {"geolocation"}


def table_name(csv_name: str) -> str:
    # olist_order_reviews_dataset.csv -> order_reviews
    return csv_name.replace("olist_", "").replace("_dataset.csv", "").replace(".csv", "")


def main():
    con = sqlite3.connect(DB_PATH)
    con.execute("DROP TABLE IF EXISTS geolocation")

    for csv in sorted(RAW_DIR.glob("*.csv")):
        name = table_name(csv.name)
        if name in SKIP:
            continue
        df = pd.read_csv(csv)
        df.to_sql(name, con, if_exists="replace", index=False)
        print(f"loaded {name:<36} {len(df):>7,} rows")

    # Indexes on join keys make the KPI views fast
    con.executescript("""
        CREATE INDEX IF NOT EXISTS ix_orders_id      ON orders(order_id);
        CREATE INDEX IF NOT EXISTS ix_items_order    ON order_items(order_id);
        CREATE INDEX IF NOT EXISTS ix_payments_order ON order_payments(order_id);
        CREATE INDEX IF NOT EXISTS ix_reviews_order  ON order_reviews(order_id);
        CREATE INDEX IF NOT EXISTS ix_products_id    ON products(product_id);
        CREATE INDEX IF NOT EXISTS ix_customers_id   ON customers(customer_id);
        CREATE INDEX IF NOT EXISTS ix_sellers_id     ON sellers(seller_id);
    """)

    con.executescript(KPI_SQL.read_text())
    views = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='view' ORDER BY name")]
    print("views:", ", ".join(views))

    con.commit()
    con.execute("VACUUM")   # reclaim the space freed by dropping geolocation
    con.close()


if __name__ == "__main__":
    main()
