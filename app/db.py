import os
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

CATALOG = [
    ("atta", "Wheat flour", "aata|atta|आटा|godhumai|கோதுமை", "kg", 4600, 25, 5),
    ("ghee", "Ghee", "ghee|घी|nei|நெய்", "kg", 75000, 8, 3),
    ("rice", "Rice", "rice|chawal|चावल|arisi", "kg", 6500, 35, 6),
    ("sugar", "Sugar", "sugar|cheeni|chini|चीनी", "kg", 4800, 70, 5),
    ("dal", "Toor dal", "dal|दाल|toor dal", "kg", 14500, 22, 4),
    ("salt", "Salt", "salt|namak|नमक", "kg", 2600, 10, 3),
    ("oil", "Sunflower oil", "oil|tel|तेल", "l", 14500, 9, 3),
    ("milk", "Milk", "milk|doodh|दूध|paal", "l", 6000, 5, 4),
    ("tea", "Tea", "tea|chai|चाय", "packet", 12000, 12, 3),
    ("maggi", "Maggi", "maggi|मैगी|noodles", "packet", 1500, 4, 5),
    ("biscuits", "Biscuits", "biscuits|biscuit|बिस्कुट", "packet", 2000, 18, 5),
    ("soap", "Soap", "soap|sabun|साबुन", "piece", 3500, 14, 4),
    ("eggs", "Eggs", "egg|eggs|anda|अंडा", "piece", 800, 36, 12),
    ("bread", "Bread", "bread|ब्रेड", "piece", 4500, 4, 5),
    ("poha", "Poha", "poha|पोहा", "kg", 7000, 11, 3),
]
BRANDED_ITEMS = [
    ("oreo", "Oreo Original", "oreo|oreos|oreo biscuit|oreo biscuits|oreo cookie|oreo cookies|orio|ओरियो|ओरिओ", "packet", 3000, 20, 5),
    ("parle-g", "Parle-G", "parle g|parle-g|parle ji|parle g biscuits|पारले जी", "packet", 1000, 30, 8),
    ("good-day", "Good Day", "good day|goodday|good day biscuits|गुड डे", "packet", 2000, 20, 5),
    ("lays", "Lay’s Classic", "lays|lay's|lay’s|lays chips|lay's chips|लेज", "packet", 2000, 24, 6),
    ("dairy-milk", "Dairy Milk", "dairy milk|cadbury dairy milk|डेयरी मिल्क", "piece", 4000, 15, 4),
    ("coca-cola", "Coca-Cola", "coca cola|coca-cola|cocacola|coke|कोका कोला|कोक", "piece", 4000, 16, 4),
]
# (customer, days ago, item, quantity in thousandths, unit price). Oldest first, so each
# named customer's latest order is the last one listed for them.
HISTORY = [
    ("walkin", 12, "dal", 2000, 14500), ("walkin", 11, "rice", 2000, 6500),
    ("walkin", 10, "oil", 1000, 14500), ("walkin", 9, "sugar", 1000, 4800),
    ("walkin", 5, "eggs", 6000, 800), ("walkin", 4, "tea", 1000, 12000),
    ("walkin", 3, "biscuits", 3000, 2000), ("sharma", 2, "atta", 2000, 4600),
    ("meena", 2, "rice", 1000, 6500), ("arun", 1, "ghee", 500, 75000),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
 id TEXT PRIMARY KEY, name TEXT, aliases TEXT, unit TEXT, price INTEGER CHECK(price>0),
 stock INTEGER CHECK(stock>=0), floor INTEGER, expiry TEXT
);
CREATE TABLE IF NOT EXISTS customers (id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT);
CREATE TABLE IF NOT EXISTS orders (
 id INTEGER PRIMARY KEY, customer TEXT REFERENCES customers, total INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS order_items (
 order_id INTEGER REFERENCES orders, item TEXT REFERENCES items, qty INTEGER, price INTEGER,
 PRIMARY KEY(order_id, item)
);
CREATE TABLE IF NOT EXISTS ledger (
 id INTEGER PRIMARY KEY, customer TEXT REFERENCES customers, amount INTEGER, note TEXT,
 created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, role TEXT, customer TEXT REFERENCES customers, pending TEXT,
 touched TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS turns (
 session TEXT REFERENCES sessions ON DELETE CASCADE, request TEXT, response TEXT NOT NULL,
 PRIMARY KEY(session, request)
);
CREATE TABLE IF NOT EXISTS alerts (item TEXT REFERENCES items, kind TEXT, detail TEXT, PRIMARY KEY(item, kind));
CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY, customer TEXT REFERENCES customers, vehicle TEXT, complaint TEXT,
 estimate INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS orders_customer ON orders(customer,id DESC);
CREATE INDEX IF NOT EXISTS orders_created ON orders(created);
CREATE INDEX IF NOT EXISTS ledger_customer ON ledger(customer);
"""

# Demo visitors each get a private copy of the shop, selected per request.
sandbox = ContextVar("munim_sandbox", default=None)


def base_path():
    return Path(os.getenv("MUNIM_DB", "data/munim.sqlite3"))


def sandbox_folder():
    return base_path().parent / "sandboxes"


def database_path():
    key = sandbox.get()
    return sandbox_folder() / f"{key}.sqlite3" if key else base_path()


@contextmanager
def connection(write=False):
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=8, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def initialize():
    with connection() as db:
        db.commit()
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
    with connection(write=True) as db:
        if "phone" not in {row["name"] for row in db.execute("PRAGMA table_info(customers)")}:
            db.execute("ALTER TABLE customers ADD COLUMN phone TEXT")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS customer_phone ON customers(phone) WHERE phone IS NOT NULL")
        seeded = db.execute("SELECT 1 FROM items LIMIT 1").fetchone()
        db.execute("INSERT OR IGNORE INTO customers(id,name) VALUES('walkin','Walk-in customer')")
        db.executemany(
            "INSERT OR IGNORE INTO items VALUES(?,?,?,?,?,?,?,NULL)",
            [(key, name, aliases, unit, price, stock * 1000, floor * 1000)
             for key, name, aliases, unit, price, stock, floor in (BRANDED_ITEMS if seeded else CATALOG + BRANDED_ITEMS)],
        )
        if seeded:
            return
        db.execute("UPDATE items SET expiry=date('now','+3 days') WHERE id IN ('milk','bread')")
        customers = [("sharma", "Sharma ji"), ("meena", "Meena"), ("arun", "Arun")]
        db.executemany("INSERT INTO customers(id,name) VALUES(?,?)", customers)
        db.execute("INSERT INTO ledger(customer,amount,note) VALUES('sharma',170000,'Opening udhaar')")
        for customer, days, item, qty, price in HISTORY:
            order = db.execute(
                "INSERT INTO orders(customer,total,created) VALUES(?,?,datetime('now',?))",
                (customer, qty * price // 1000, f"-{days} days"),
            ).lastrowid
            db.execute("INSERT INTO order_items VALUES(?,?,?,?)", (order, item, qty, price))


def catalog(db):
    return {row["id"]: dict(row) for row in db.execute("SELECT * FROM items ORDER BY name")}
