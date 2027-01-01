"""One-time referral rewards, credited after mandatory membership is complete."""

from database import get_connection

_bot_username = None


def set_bot_info(username):
    global _bot_username
    _bot_username = (username or "").strip().lstrip("@") or None


def build_link(user_id):
    if not _bot_username:
        return None
    return f"https://ble.ir/{_bot_username}?start={int(user_id)}"


def init_referrals_db():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS referral_rewards (
                invited_user_id INTEGER PRIMARY KEY,
                inviter_id INTEGER NOT NULL,
                reward_amount INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'credited')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                credited_at TEXT
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_referral_rewards_inviter
            ON referral_rewards(inviter_id, status)
        """)


def record_start(invited_user_id, payload, was_started=False, private_chat=False):
    """Record only a first-time private /start deep-link; never overwrite attribution."""
    if was_started or not private_chat:
        return False
    try:
        inviter_id = int(payload)
        invited_user_id = int(invited_user_id)
    except (TypeError, ValueError):
        return False
    if inviter_id <= 0 or invited_user_id <= 0 or inviter_id == invited_user_id:
        return False

    with get_connection() as conn:
        inviter = conn.execute(
            "SELECT bot_started FROM users WHERE user_id = ?", (inviter_id,)
        ).fetchone()
        if not inviter or not inviter["bot_started"]:
            return False
        cursor = conn.execute("""
            INSERT OR IGNORE INTO referral_rewards
                (invited_user_id, inviter_id, status)
            VALUES (?, ?, 'pending')
        """, (invited_user_id, inviter_id))
    return cursor.rowcount == 1


def complete_pending_referral(invited_user_id, reward_amount):
    """Atomically credit one referral at most once after mandatory joins pass."""
    try:
        invited_user_id = int(invited_user_id)
        reward_amount = max(0, min(int(reward_amount), 1_000_000_000))
    except (TypeError, ValueError):
        return None

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""
            SELECT inviter_id FROM referral_rewards
            WHERE invited_user_id = ? AND status = 'pending'
        """, (invited_user_id,)).fetchone()
        if not row:
            return None

        inviter_id = int(row["inviter_id"])
        inviter_exists = conn.execute(
            "SELECT 1 FROM users WHERE user_id = ?", (inviter_id,)
        ).fetchone()
        if not inviter_exists:
            return None

        updated = conn.execute("""
            UPDATE referral_rewards
            SET status = 'credited', reward_amount = ?,
                credited_at = CURRENT_TIMESTAMP
            WHERE invited_user_id = ? AND status = 'pending'
        """, (reward_amount, invited_user_id))
        if updated.rowcount != 1:
            return None

        conn.execute(
            "UPDATE users SET coins = MAX(0, COALESCE(coins, 0)) + ? WHERE user_id = ?",
            (reward_amount, inviter_id)
        )
        count_row = conn.execute("""
            SELECT COUNT(*) AS total FROM referral_rewards
            WHERE inviter_id = ? AND status = 'credited'
        """, (inviter_id,)).fetchone()
        return {
            "inviter_id": inviter_id,
            "reward": reward_amount,
            "count": int(count_row["total"] or 0)
        }


def get_referral_count(inviter_id):
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total FROM referral_rewards
            WHERE inviter_id = ? AND status = 'credited'
        """, (int(inviter_id),)).fetchone()
    return int(row["total"] or 0)
