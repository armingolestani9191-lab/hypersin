
"""Daily wheel and daily gift rewards for BaleExchangeBot."""

import random
from datetime import datetime
from zoneinfo import ZoneInfo

from database import get_connection, add_earned_coins
from features.admin_panel import get_reward_setting


IRAN_TZ = ZoneInfo("Asia/Tehran")

REWARDS = {
    "چرخونه روزانه": ("wheel", "چرخونه روزانه"),
    "🎰 چرخونه روزانه": ("wheel", "چرخونه روزانه"),
    "سکه روزانه": ("gift", "سکه روزانه"),
    "🎁 سکه روزانه": ("gift", "سکه روزانه"),
    "🪙 سکه روزانه": ("gift", "سکه روزانه"),
    "🎁 هدیه روزانه": ("gift", "سکه روزانه"),
}


def iran_today():
    """Return today's date according to Iran's timezone."""
    return datetime.now(IRAN_TZ).date().isoformat()


def init_daily_rewards_db():
    """Create the daily reward claims table."""
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_reward_claims (
                user_id INTEGER NOT NULL,
                reward_type TEXT NOT NULL,
                claim_date TEXT NOT NULL,
                amount INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, reward_type, claim_date)
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_daily_reward_claims_date
            ON daily_reward_claims(claim_date)
        """)


def handle_message(text, user_id, chat_id, send_message):
    """Handle daily wheel and gift buttons."""

    reward = REWARDS.get(text)

    if reward is None:
        return False

    reward_type, title = reward
    minimum = get_reward_setting(f"{reward_type}_min", 1 if reward_type == "wheel" else 10)
    maximum = get_reward_setting(f"{reward_type}_max", 50 if reward_type == "wheel" else 25)
    reward_date = iran_today()

    with get_connection() as conn:
        # Lock the database for this transaction to prevent
        # multiple rewards from rapid repeated button presses.
        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute(
            """
            SELECT amount
            FROM daily_reward_claims
            WHERE user_id = ?
              AND reward_type = ?
              AND claim_date = ?
            """,
            (user_id, reward_type, reward_date)
        ).fetchone()

        if existing:
            previous_amount = existing["amount"]
            conn.commit()

            send_message(
                chat_id,
                f"⛔ {title} رو امروز قبلاً دریافت کردی.\n\n"
                f"🪙 مقدار جایزه‌ای که امروز گرفتی: {previous_amount} سکه\n"
                "❌ هر کاربر از این جایزه فقط یک‌بار در روز می‌تونه استفاده کنه.\n"
                "⏰ بعد از ساعت ۰۰:۰۰ به وقت ایران دوباره فعال می‌شه."
            )
            return True

        amount = random.randint(minimum, maximum)

        # Credit the full reward directly; there is no debt withholding.
        add_earned_coins(conn, user_id, amount)

        # Record the claim in the same transaction as the balance update.
        conn.execute(
            """
            INSERT INTO daily_reward_claims
                (user_id, reward_type, claim_date, amount)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, reward_type, reward_date, amount)
        )

        balance_row = conn.execute(
            "SELECT coins FROM users WHERE user_id = ?",
            (user_id,)
        ).fetchone()

        balance = balance_row["coins"] if balance_row else 0
        conn.commit()

    send_message(
        chat_id,
        f"🎉 تبریک! {title} رو بردی!\n\n"
        f"🪙 جایزه: {amount} سکه\n"
        f"🪙 موجودی جدید سکه‌هات: {balance} سکه\n\n"
        "⏰ هر روز ساعت ۰۰:۰۰ به وقت ایران "
        "دوباره فعال می‌شه."
    )

    return True
