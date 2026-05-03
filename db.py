import sqlite3
from config import DB_PATH


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS products (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                url          TEXT NOT NULL,
                name         TEXT,
                target_pct   REAL,
                base_price   REAL,
                current_price REAL,
                currency     TEXT DEFAULT '₹',
                alerted      INTEGER DEFAULT 0,
                added_at     TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS price_history (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                price      REAL,
                checked_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
            );
        """)
        # Migrate old target_price column to target_pct if needed
        cols = [r[1] for r in conn.execute("PRAGMA table_info(products)")]
        if "target_price" in cols and "target_pct" not in cols:
            conn.execute("ALTER TABLE products RENAME COLUMN target_price TO target_pct")
        if "base_price" not in cols:
            conn.execute("ALTER TABLE products ADD COLUMN base_price REAL")


def add_product(url, name, target_pct=None):
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO products (url, name, target_pct) VALUES (?, ?, ?)",
            (url, name, target_pct),
        )
        return cur.lastrowid


def get_all_products():
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM products ORDER BY added_at DESC")]


def get_product(product_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        return dict(row) if row else None


def update_product_price(product_id, price, currency="₹"):
    with get_conn() as conn:
        # Set base_price only on first check
        conn.execute("""
            UPDATE products SET
                current_price = ?,
                currency = ?,
                base_price = CASE WHEN base_price IS NULL THEN ? ELSE base_price END
            WHERE id = ?
        """, (price, currency, price, product_id))


def update_product_name(product_id, name):
    with get_conn() as conn:
        conn.execute("UPDATE products SET name = ? WHERE id = ?", (name, product_id))


def update_product_fields(product_id, fields: dict):
    allowed = {"url", "name", "target_pct"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    clauses = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [product_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE products SET {clauses} WHERE id = ?", values)


def set_alerted(product_id, value: bool):
    with get_conn() as conn:
        conn.execute("UPDATE products SET alerted = ? WHERE id = ?", (int(value), product_id))


def delete_product(product_id):
    with get_conn() as conn:
        conn.execute("DELETE FROM products WHERE id = ?", (product_id,))


def add_price_history(product_id, price):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO price_history (product_id, price) VALUES (?, ?)",
            (product_id, price),
        )


def get_price_history(product_id, limit=30):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT price, checked_at FROM price_history WHERE product_id = ? ORDER BY checked_at DESC LIMIT ?",
            (product_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
