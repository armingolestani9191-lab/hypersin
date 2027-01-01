import os
import sqlite3

from config import DB_PATH


def get_connection():
    # مسیر کامل دیتابیس
    db_path = os.path.abspath(DB_PATH)
    db_dir = os.path.dirname(db_path)

    # ایجاد پوشه در صورت نبودن آن
    os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(
        db_path,
        timeout=30,
        isolation_level="DEFERRED"
    )

    conn.row_factory = sqlite3.Row

    # فعال‌سازی کلیدهای خارجی
    conn.execute("PRAGMA foreign_keys = ON")

    # انتظار برای آزاد شدن قفل دیتابیس
    conn.execute("PRAGMA busy_timeout = 30000")

    return conn


def init_db():
    with get_connection() as conn:
        # حالت مناسب برای دسترسی هم‌زمان به دیتابیس
        conn.execute("PRAGMA journal_mode = WAL")

        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                coins INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                bot_started INTEGER NOT NULL DEFAULT 0,
                coin_debt INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                order_type TEXT NOT NULL DEFAULT 'views',
                target_count INTEGER NOT NULL,
                counted_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                channel_message_id INTEGER,
                info_message_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (user_id)
                    REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS order_clicks (
                order_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                clicked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                PRIMARY KEY (order_id, user_id),

                FOREIGN KEY (order_id)
                    REFERENCES orders(id),

                FOREIGN KEY (user_id)
                    REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                reporter_id INTEGER NOT NULL,
                reason TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (order_id)
                    REFERENCES orders(id),

                FOREIGN KEY (reporter_id)
                    REFERENCES users(user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_orders_user
                ON orders(user_id);

            CREATE INDEX IF NOT EXISTS idx_orders_status
                ON orders(status);

            CREATE INDEX IF NOT EXISTS idx_reports_status
                ON reports(status);

            CREATE INDEX IF NOT EXISTS idx_order_clicks_user
                ON order_clicks(user_id);

            CREATE INDEX IF NOT EXISTS idx_reports_order
                ON reports(order_id);

            -- جدول کانال‌های همکار
            CREATE TABLE IF NOT EXISTS partner_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL UNIQUE,
                username TEXT,
                title TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                approved_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_partner_channels_owner
                ON partner_channels(owner_id);

            CREATE INDEX IF NOT EXISTS idx_partner_channels_status
                ON partner_channels(status);

            -- ثبت درآمد و اقدامات معتبر هر کانال
            CREATE TABLE IF NOT EXISTS partner_earnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER NOT NULL,
                order_type TEXT NOT NULL,
                order_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                UNIQUE(
                    channel_id,
                    order_type,
                    order_id,
                    user_id
                ),

                FOREIGN KEY (channel_id)
                    REFERENCES partner_channels(id)
            );

            CREATE INDEX IF NOT EXISTS idx_partner_earnings_channel
                ON partner_earnings(channel_id);
        """)

        # سازگاری با دیتابیس‌های قدیمی
        user_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        if "bot_started" not in user_columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN bot_started INTEGER NOT NULL DEFAULT 0"
            )
            user_columns.add("bot_started")

        if "coin_debt" not in user_columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN coin_debt INTEGER NOT NULL DEFAULT 0"
            )

        # Convert any legacy negative wallet balances into hidden debt.
        conn.execute(
            """
            UPDATE users
            SET coin_debt = COALESCE(coin_debt, 0) + ABS(coins),
                coins = 0
            WHERE coins < 0
            """
        )


def add_earned_coins(conn, user_id, amount):
    """
    Add earned coins while silently paying any outstanding coin debt first.
    The caller owns the transaction so wallet and feature records stay atomic.
    """
    amount = max(0, int(amount or 0))

    conn.execute(
        "INSERT OR IGNORE INTO users (user_id) VALUES (?)",
        (user_id,)
    )

    row = conn.execute(
        "SELECT coins, coin_debt FROM users WHERE user_id = ?",
        (user_id,)
    ).fetchone()

    raw_balance = int(row["coins"] or 0)
    balance = max(0, raw_balance)
    debt = max(0, int(row["coin_debt"] or 0)) + max(0, -raw_balance)

    debt_paid = min(amount, debt)
    credited = amount - debt_paid
    remaining_debt = debt - debt_paid
    new_balance = balance + credited

    conn.execute(
        """
        UPDATE users
        SET coins = ?,
            coin_debt = ?
        WHERE user_id = ?
        """,
        (new_balance, remaining_debt, user_id)
    )

    return {
        "earned": amount,
        "debt_paid": debt_paid,
        "credited": credited,
        "coin_debt": remaining_debt,
        "balance": new_balance,
    }


if __name__ == "__main__":
    init_db()
    print("Database initialized successfully!")
    print("Database path:", os.path.abspath(DB_PATH))
