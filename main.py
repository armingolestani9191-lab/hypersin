
import time
import threading
import requests

from config import BOT_TOKEN, ADMIN_ID, ORDER_CHANNEL
from database import init_db, get_connection
from features import (
    views,
    members,
    guaranteed_members,
    daily_rewards,
    referrals,
    force_join,
    admin_panel,
    admin_channel_stats,
    backup,
    partner_channels,
    partner_publisher,
)

from miniapp.api import run_server


API_URL = f"https://tapi.bale.ai/bot{BOT_TOKEN}/"
_thread_local = threading.local()
GUARANTEED_CHECK_INTERVAL = 20


# ==========================================
# API
# ==========================================

def api(method, data=None):
    """ارسال درخواست به API بله."""
    try:
        session = getattr(_thread_local, "session", None)

        if session is None:
            session = requests.Session()
            _thread_local.session = session

        response = session.post(
            API_URL + method,
            json=data or {},
            timeout=35
        )

        if not response.ok:
            print(
                f"API HTTP Error ({method}):",
                response.status_code,
                response.text
            )
            return {
                "ok": False,
                "http_status": response.status_code,
                "description": response.text
            }

        try:
            result = response.json()
        except ValueError:
            return {
                "ok": False,
                "description": "Invalid JSON response"
            }

        if not result.get("ok", False):
            print(f"API Error ({method}):", result)

        return result

    except requests.RequestException as error:
        print(f"Connection Error ({method}):", error)
        return {"ok": False, "description": str(error)}


def send_message(chat_id, text, keyboard=None, parse_mode=None):
    data = {
        "chat_id": chat_id,
        "text": text
    }

    if keyboard:
        data["reply_markup"] = keyboard

    if parse_mode:
        data["parse_mode"] = parse_mode

    return api("sendMessage", data)


def copy_message(to_chat_id, from_chat_id, message_id):
    """کپی پیام با حفظ متن و رسانه."""
    return api("copyMessage", {
        "chat_id": to_chat_id,
        "from_chat_id": from_chat_id,
        "message_id": message_id
    })


def answer_callback(callback_id, text=None, show_alert=False):
    data = {"callback_query_id": callback_id}

    if text:
        data["text"] = text

    if show_alert:
        data["show_alert"] = True

    return api("answerCallbackQuery", data)


# ==========================================
# منوی اصلی
# ==========================================

def main_menu(user_id=None):
    keyboard = [
        [{"text": "🪙 کسب سکه"}],
        [{"text": "👁️ سفارش سین"}, {"text": "👥 سفارش ممبر معمولی"}],
        [{"text": "🛡️ سفارش ممبر تضمینی"}, {"text": "💰 سکه های من"}],
        [{"text": "🎁 سکه روزانه"}, {"text": "🎰 چرخونه روزانه"}],
        [{"text": "👫 دعوت دوستان"}]
    ]

    # ==========================================
    # افزودن کانال
    # ==========================================

    if admin_panel.is_add_channel_visible():
        keyboard.append([
            {"text": "📢 افزودن کانال"}
        ])

    keyboard.append([{"text": "📖 راهنما"}])

    if user_id and admin_panel.is_admin(user_id):
        keyboard.append([{"text": admin_panel.BTN_PANEL}])

    return {
        "keyboard": keyboard,
        "resize_keyboard": True
    }


# ==========================================
# ثبت کاربر
# ==========================================

def register_user(user, private_chat=False):
    user_id = user.get("id")

    if not user_id:
        return

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO users (
                user_id, username, first_name, bot_started
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                bot_started = MAX(users.bot_started, excluded.bot_started)
        """, (
            user_id,
            user.get("username"),
            user.get("first_name"),
            1 if private_chat else 0
        ))


def user_has_started(user_id):
    if not user_id:
        return False

    with get_connection() as conn:
        row = conn.execute(
            "SELECT bot_started FROM users WHERE user_id = ?",
            (user_id,)
        ).fetchone()

    return bool(row and row["bot_started"])


def complete_referral_for_user(user_id, chat_id):
    result = referrals.complete_pending_referral(
        user_id,
        admin_panel.get_reward_setting("referral", 20)
    )
    if not result:
        return

    send_message(
        result["inviter_id"],
        "🎉 تبریک! دوستت با لینک اختصاصی تو وارد ربات شد و عضویت اجباری رو کامل کرد.\n"
        f"🪙 {result['reward']} سکه به حسابت اضافه شد!"
    )
    send_message(
        chat_id,
        "🎁 دعوتت با موفقیت ثبت شد!\n"
        f"👥 تعداد دعوت‌های تأییدشده تو: {result['count']} نفر"
    )


# ==========================================
# دادن سکه توسط ادمین
# ==========================================

def admin_give_coins(text, admin_id, chat_id, send_message_func):
    try:
        if int(admin_id) != int(ADMIN_ID):
            return False
    except (TypeError, ValueError):
        return False

    import re

    match = re.fullmatch(
        r"(\d+)\s+(@?[A-Za-z0-9_]{1,64}|\d+)",
        text.strip()
    )

    if not match:
        return False

    amount = int(match.group(1))
    target = match.group(2)

    if amount <= 0 or amount > 1_000_000_000:
        send_message_func(
            chat_id,
            "❌ تعداد سکه باید بین ۱ تا یک میلیارد باشد."
        )
        return True

    with get_connection() as conn:
        if target.isdigit():
            target_id = int(target)

            if target_id <= 0:
                send_message_func(
                    chat_id,
                    "❌ آیدی عددی نامعتبر است."
                )
                return True

            conn.execute("""
                INSERT INTO users (user_id, coins)
                VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    coins = users.coins + excluded.coins
            """, (target_id, amount))

        else:
            username = target.lstrip("@")

            row = conn.execute("""
                SELECT user_id
                FROM users
                WHERE LOWER(REPLACE(username, '@', '')) = LOWER(?)
                LIMIT 1
            """, (username,)).fetchone()

            if not row:
                send_message_func(
                    chat_id,
                    "❌ این یوزرنیم در دیتابیس پیدا نشد؛ "
                    "از آیدی عددی استفاده کن."
                )
                return True

            target_id = row["user_id"]

            conn.execute(
                "UPDATE users SET coins = coins + ? WHERE user_id = ?",
                (amount, target_id)
            )

        balance = conn.execute(
            "SELECT coins FROM users WHERE user_id = ?",
            (target_id,)
        ).fetchone()["coins"]

    send_message_func(
        chat_id,
        "✅ سکه‌ها اضافه شدند.\n\n"
        f"👤 آیدی کاربر: {target_id}\n"
        f"🪙 سکه اضافه‌شده: {amount}\n"
        f"💰 موجودی جدید: {balance}"
    )

    return True


# ==========================================
# پاک کردن state ها
# ==========================================

def clear_all_states(user_id):
    """پاک‌سازی یکپارچه مراحل نیمه‌تمام کاربر."""
    views.clear_state(user_id)
    members.clear_state(user_id)
    guaranteed_members.clear_state(user_id)
    partner_channels.clear_state(user_id)
    admin_panel.clear_state(user_id)


# ==========================================
# دریافت پیام
# ==========================================

def handle_message(message):
    user = message.get("from", {})
    chat = message.get("chat", {})
    text = (message.get("text") or "").strip()

    user_id = user.get("id")
    chat_id = chat.get("id")

    if not user_id or not chat_id:
        return

    # ==========================================
    # بکاپ دیتابیس
    # ==========================================

    if backup.handle_message(message, send_message):
        return

    is_private_chat = (
        chat.get("type") == "private"
        or chat_id == user_id
    )
    was_started = user_has_started(user_id)
    register_user(user, private_chat=is_private_chat)

    start_payload = ""
    if text.startswith("/start "):
        start_payload = text.split(maxsplit=1)[1].strip()
    referrals.record_start(
        user_id,
        start_payload,
        was_started=was_started,
        private_chat=is_private_chat
    )

    # دستورات سراسری باید قبل از پردازش stateها بررسی شوند؛
    # در غیر این صورت /start یا لغو ممکن است به‌عنوان ورودی مرحله تفسیر شود.
    if text == "/start" or text.startswith("/start ") or text == "شروع":
        clear_all_states(user_id)
        send_message(
            chat_id,
            "سلام، خوش اومدی! 👋\n\n"
            "از منوی اصلی می‌تونی خدمات ربات، کیف پول و پاداش‌های روزانه رو ببینی.\n"
            "برای شروع، یکی از گزینه‌های منوی پایین رو انتخاب کن.",
            main_menu(user_id)
        )
        if is_private_chat and not admin_panel.is_banned(user_id) and (
            admin_panel.is_admin(user_id)
            or force_join.check_access(user_id, chat_id, api, send_message)
        ):
            complete_referral_for_user(user_id, chat_id)
        return

    if text in (
        "/cancel",
        "لغو",
        "لغو سفارش",
        "کنسل",
        "❌ لغو عملیات"
    ):
        clear_all_states(user_id)
        send_message(
            chat_id,
            "✅ مرحله فعلی لغو شد.\n\n"
            "هر زمان خواستی می‌تونی از منوی اصلی دوباره شروع کنی.",
            main_menu(user_id)
        )
        return

    # ==========================================
    # آمار کانال‌های ادمین
    # ==========================================

    if admin_channel_stats.handle_message(
        message,
        api,
        send_message
    ):
        return

    # ==========================================
    # پنل ادمین
    # ==========================================

    if admin_panel.handle_message(
        message,
        api,
        send_message,
        copy_message
    ):
        return

    # ==========================================
    # بررسی بن
    # ==========================================

    if admin_panel.is_banned(user_id):
        send_message(
            chat_id,
            "🚫 شما از استفاده از ربات بن شده‌اید.\n"
            "در صورت اشتباه بودن این تصمیم، با پشتیبانی تماس بگیرید."
        )
        return

    # ==========================================
    # دستورات ادمین جوین اجباری
    # ==========================================

    if force_join.handle_admin_command(
        text,
        user_id,
        chat_id,
        ADMIN_ID,
        api,
        send_message
    ):
        return

    # ==========================================
    # دادن سکه توسط ادمین
    # ==========================================

    if admin_give_coins(
        text,
        user_id,
        chat_id,
        send_message
    ):
        return

    # ==========================================
    # جوین اجباری
    # ==========================================

    if not admin_panel.is_admin(user_id):
        if not force_join.check_access(
            user_id,
            chat_id,
            api,
            send_message
        ):
            return

    if chat.get("type") == "private":
        complete_referral_for_user(user_id, chat_id)

    # ==========================================
    # کسب سکه
    # ==========================================

    if text in ("کسب سکه", "🪙 کسب سکه"):
        send_message(
            chat_id,
            "🔗 **برو توی کانال و روی دکمه های 《دیدم،عضو شدم》 بزن!** 💰\n\n"
            f"{ORDER_CHANNEL}",
            parse_mode="Markdown"
        )
        return

    # ==========================================
    # ممبر معمولی
    # ==========================================

    if text in ("سفارش ممبر معمولی", "👥 سفارش ممبر معمولی", "👥 ممبر معمولی"):
        clear_all_states(user_id)
        members.start_order(
            user_id,
            chat_id,
            send_message
        )
        return

    # ==========================================
    # ممبر تضمینی
    # ==========================================

    if text in ("سفارش ممبر تضمینی", "🛡️ سفارش ممبر تضمینی", "🛡️ ممبر تضمینی"):
        clear_all_states(user_id)
        guaranteed_members.start_order(
            user_id,
            chat_id,
            send_message
        )
        return

    # ==========================================
    # سفارش سین
    # ==========================================

    if text in ("سفارش سین", "👁️ سفارش سین", "🛒 سفارش سین"):
        clear_all_states(user_id)
        views.start_order(
            user_id,
            chat_id,
            send_message
        )
        return

    # ==========================================
    # دعوت دوستان
    # ==========================================

    if text in ("دعوت دوستان", "👫 دعوت دوستان"):
        link = referrals.build_link(user_id)
        if not link:
            send_message(chat_id, "❌ لینک اختصاصی ربات در دسترس نیست. کمی بعد دوباره تلاش کن.")
            return
        reward = admin_panel.get_reward_setting("referral", 20)
        send_message(
            chat_id,
            "🔥 **سینوبات**\n\n"
            "👁️ سین بزن | 👥 عضو بگیر\n\n"
            "🎁 همه‌چی رایگان!\n\n"
            "🔗 لینک برای شروع همه چی رایگان👇\n\n"
            f"{link}",
            parse_mode="Markdown"
        )
        count = referrals.get_referral_count(user_id)
        send_message(
            chat_id,
            f"🎁با هر دعوت ({reward} سکه) سکه هدیه بگیر!\n"
            "بنر بالا رو برا هرکس که دوست داری بفرست تا سکه رایگان بگیری🎊\n\n"
            f"👥 تعداد دعوت‌های تو: {count} نفر"
        )
        return

    # ==========================================
    # هدیه روزانه
    # ==========================================

    if daily_rewards.handle_message(
        text,
        user_id,
        chat_id,
        send_message
    ):
        clear_all_states(user_id)
        return

    # ==========================================
    # مدیریت سفارش سین
    # ==========================================

    if views.handle_message(
        message,
        api,
        send_message
    ):
        return

    # ==========================================
    # مدیریت ممبر معمولی
    # ==========================================

    if members.handle_message(
        message,
        api,
        send_message
    ):
        return

    # ==========================================
    # مدیریت ممبر تضمینی
    # ==========================================

    if guaranteed_members.handle_message(
        message,
        api,
        send_message
    ):
        return

    # ==========================================
    # کیف پول
    # ==========================================

    if text in ("سکه های من", "🪙 سکه های من", "💰 سکه های من", "💰 کیف پول"):
        with get_connection() as conn:
            row = conn.execute(
                "SELECT coins FROM users WHERE user_id = ?",
                (user_id,)
            ).fetchone()

        coins = row["coins"] if row else 0

        send_message(
            chat_id,
            f"🪙 سکه‌های تو: {coins} سکه"
        )
        return

    # ==========================================
    # راهنما
    # ==========================================

    if text in ("راهنما", "📖 راهنما"):
        send_message(
            chat_id,
            "📖 **راهنمای ربات تبلیغات**\n"
            "سلام، خوش اومدی! 👋❤️\n"
            "با این ربات می‌تونی **سکه رایگان جمع کنی، تبلیغات بگیری و کانالت رو رشد بدی!** 🪙🚀\n\n"
            "🪙 **چطور سکه جمع کنم؟**\n"
            f"👁️ **۱. سفارش سین:** زیر پست‌های سفارش، روی دکمه «👁️ دیدم» بزن. با زدن دکمه «👁️ دیدم» برای هر سفارش، {admin_panel.get_reward_setting('view', 1)} سکه می‌گیری. هر سفارش رو فقط یک‌بار می‌تونی انجام بدی و روی سفارش خودت هم نمی‌تونی پاداش بگیری.\n\n"
            f"👥 **۲. ممبر معمولی:** سفارش‌های ممبر رو انجام بده و به‌ازای هر عضوی که ثبتش تأیید بشه، {admin_panel.get_reward_setting('member', 3)} سکه جایزه بگیر.\n\n"
            f"🛡️ **۳. ممبر تضمینی:** وارد کانال سفارش شو و روی دکمه «عضو شدم» بزن تا عضویتت بررسی بشه. برای اولین عضوی که در هر سفارش ثبت بشه {admin_panel.get_reward_setting('guaranteed_first', 25)} سکه و برای اعضای بعدی {admin_panel.get_reward_setting('guaranteed_next', 3)} سکه می‌گیری. ⚠️ باید حداقل ۴۸ ساعت عضو کانال بمونی؛ خروج زودتر از موعد باعث جریمه می‌شه.\n\n"
            f"🎰 **۴. چرخونه روزانه:** هر روز یک‌بار بچرخون و بین {admin_panel.get_reward_setting('wheel_min', 1)} تا {admin_panel.get_reward_setting('wheel_max', 50)} سکه ببر!\n\n"
            f"🎁 **۵. هدیه روزانه:** هر روز یک هدیه بین {admin_panel.get_reward_setting('gift_min', 10)} تا {admin_panel.get_reward_setting('gift_max', 25)} سکه بگیر!\n\n"
            "🪙 **سکه های من:** موجودی سکه‌هات رو از این قسمت ببین. جوایز روزانه هر روز ساعت ۰۰:۰۰ به وقت ایران دوباره فعال می‌شن.\n\n"
            "📢 **چطور تبلیغ ثبت کنم؟**\n"
            "از بخش «🛒 سفارش سین» پست کانالت رو فوروارد کن، تعداد سین موردنظرت رو وارد کن و سفارشت رو ثبت کن. هر سین ۱ سکه هزینه داره.\n\n"
            "با جمع‌کردن سکه و ثبت سفارش می‌تونی بدون پرداخت پول، از امکانات ربات استفاده کنی و برای رشد کانالت تلاش کنی. 🚀\n\n"
            "🔥 **همین حالا از منوی پایین شروع کن، سکه جمع کن و تبلیغ کانالت رو ثبت کن!** ❤️"
        )


    # ==========================================
    # کانال‌های همکار
    # ==========================================

    if partner_channels.handle_message(
        message,
        api,
        send_message
    ):
        return


# ==========================================
# Callback
# ==========================================

def handle_callback(callback):
    data = callback.get("data", "")
    callback_id = callback.get("id")
    user_id = callback.get("from", {}).get("id")

    # ==========================================
    # آمار کانال‌های ادمین
    # ==========================================

    if admin_channel_stats.handle_callback(
        callback,
        api,
        send_message,
        answer_callback
    ):
        return

    # ==========================================
    # گزارش سفارش
    # ==========================================

    if data.startswith("report:"):
        views.handle_callback_query(
            callback,
            api,
            send_message
        )
        return

    # ==========================================
    # گزارش + بن
    # ==========================================

    if data.startswith("reportban:"):
        if not user_id or not admin_panel.is_admin(user_id):
            if callback_id:
                answer_callback(
                    callback_id,
                    "⛔ این دکمه فقط برای ادمین است.",
                    show_alert=True
                )
            return

        try:
            _, target_id, order_id = data.split(":", 2)
            target_id = int(target_id)
            int(order_id)
        except (ValueError, TypeError):
            if callback_id:
                answer_callback(
                    callback_id,
                    "❌ اطلاعات دکمه نامعتبر است.",
                    show_alert=True
                )
            return

        ok, message_text = admin_panel.ban_user(
            target_id,
            user_id
        )

        if callback_id:
            answer_callback(
                callback_id,
                ("✅ " if ok else "⚠️ ") + message_text,
                show_alert=True
            )

        return

    # ==========================================
    # گزارش بررسی شد
    # ==========================================

    if data.startswith("reportdone:"):
        if not user_id or not admin_panel.is_admin(user_id):
            if callback_id:
                answer_callback(
                    callback_id,
                    "⛔ این دکمه فقط برای ادمین است.",
                    show_alert=True
                )
            return

        try:
            _, raw_order_id = data.split(":", 1)
            order_id = int(raw_order_id)
        except (ValueError, TypeError):
            if callback_id:
                answer_callback(
                    callback_id,
                    "❌ شناسه گزارش معتبر نیست.",
                    show_alert=True
                )
            return

        reviewed_count = views.mark_reports_reviewed(order_id)

        if callback_id:
            answer_callback(
                callback_id,
                (
                    "✅ گزارش به‌عنوان بررسی‌شده ثبت شد."
                    if reviewed_count
                    else "ℹ️ این گزارش قبلاً بررسی شده یا وجود ندارد."
                )
            )

        return

    # ==========================================
    # پنل ادمین
    # ==========================================

    if admin_panel.handle_callback(
        callback,
        api,
        send_message,
        answer_callback
    ):
        callback_chat = callback.get("message", {}).get("chat", {})
        if (
            data == admin_panel.JOIN_CHECK
            and user_id
            and callback_chat.get("type") == "private"
            and callback_chat.get("id")
            and not admin_panel.is_banned(user_id)
            and not admin_panel.missing_join_channels(api, user_id)
        ):
            complete_referral_for_user(user_id, callback_chat["id"])
        return

    # ==========================================
    # بررسی عضویت جوین اجباری
    # ==========================================

    if force_join.handle_callback(
        callback,
        api,
        send_message,
        answer_callback
    ):
        callback_chat = callback.get("message", {}).get("chat", {})
        if (
            user_id
            and callback_chat.get("type") == "private"
            and callback_chat.get("id")
            and not admin_panel.is_banned(user_id)
            and not force_join.missing_channels(api, user_id)
        ):
            complete_referral_for_user(user_id, callback_chat.get("id"))
        return

    # پاداش فقط به کاربری داده می‌شود که گفت‌وگوی خصوصی ربات را شروع کرده باشد.
    # این بررسی باید قبل از رسیدن callback به منطق ثبت پاداش انجام شود.
    reward_callback = (
        data.startswith("seen:")
        or data.startswith("member_claim:")
        or data.startswith("guaranteed_member_claim:")
    )
    if reward_callback and user_id and not user_has_started(user_id):
        if callback_id:
            answer_callback(
                callback_id,
                "برای دریافت پاداش، اول وارد ربات شو و دکمه «شروع» رو بزن؛ بعد دوباره همین دکمه رو بزن.",
                show_alert=True
            )
        return

    message = callback.get("message", {})
    chat = message.get("chat", {})
    chat_id = chat.get("id")
    chat_type = chat.get("type")

    if not user_id or not chat_id:
        return

    # ==========================================
    # بررسی بن
    # ==========================================

    if admin_panel.is_banned(user_id):
        if callback_id:
            answer_callback(
                callback_id,
                "🚫 شما بن شده‌اید.",
                show_alert=True
            )
        return

    # ==========================================
    # بررسی جوین اجباری
    # ==========================================

    if not admin_panel.is_admin(user_id):

        if chat_type == "channel":
            missing = force_join.missing_channels(
                api,
                user_id
            )

            if missing:
                if callback_id:
                    answer_callback(
                        callback_id,
                        "برای استفاده از این دکمه، ابتدا عضویت اجباری را داخل ربات تکمیل کن.",
                        show_alert=True
                    )
                return

        else:
            if not force_join.check_access(
                user_id,
                chat_id,
                api,
                send_message
            ):
                if callback_id:
                    answer_callback(
                        callback_id,
                        "ابتدا عضو کانال‌های اجباری شو.",
                        show_alert=True
                    )
                return

    # ==========================================
    # ممبر تضمینی
    # ==========================================

    if data.startswith("guaranteed_member_"):
        guaranteed_members.handle_callback_query(
            callback,
            api,
            send_message
        )
        return

    # ==========================================
    # ممبر معمولی
    # ==========================================

    if data.startswith("member_"):
        members.handle_callback_query(
            callback,
            api,
            send_message
        )
        return

    # ==========================================
    # سفارش سین
    # ==========================================

    views.handle_callback_query(
        callback,
        api,
        send_message
    )


# ==========================================
# مانیتور ممبر تضمینی
# ==========================================

def guaranteed_membership_monitor():
    print(
        "Guaranteed membership monitor started. "
        f"Interval: {GUARANTEED_CHECK_INTERVAL}s"
    )

    while True:
        started_at = time.monotonic()

        try:
            guaranteed_members.check_guaranteed_memberships(
                api,
                send_message
            )

        except Exception as error:
            print(
                "Guaranteed membership monitoring error:",
                repr(error)
            )

        elapsed = time.monotonic() - started_at

        time.sleep(
            max(
                1,
                GUARANTEED_CHECK_INTERVAL - elapsed
            )
        )


def start_guaranteed_membership_monitor():
    worker = threading.Thread(
        target=guaranteed_membership_monitor,
        name="guaranteed-membership-monitor",
        daemon=True
    )

    worker.start()


# ==========================================
# MINI APP SERVER
# اجرای سرور مینی اپ در Thread جداگانه
# ==========================================

def start_miniapp_server():

    def server_worker():
        try:
            run_server()

        except Exception as error:
            print(
                "Mini App server error:",
                repr(error)
            )

    worker = threading.Thread(
        target=server_worker,
        name="miniapp-api-server",
        daemon=True
    )

    worker.start()

    print("Mini App server thread started.")


# ==========================================
# اصلاح لینک‌های قدیمی
# ==========================================

def refresh_old_bot_links():
    """
    به‌روزرسانی لینک دکمه‌های قدیمی پس از شناسایی یوزرنیم فعلی.
    """

    modules = (
        ("views", views),
        ("members", members),
        ("guaranteed_members", guaranteed_members),
    )

    for module_name, module in modules:

        refresh_function = getattr(
            module,
            "refresh_bot_links",
            None
        )

        if not callable(refresh_function):
            continue

        try:
            refresh_function(api)

        except Exception as error:
            print(
                f"Refreshing old bot links failed ({module_name}):",
                repr(error)
            )


# ==========================================
# اجرای ربات
# ==========================================

def main():

    if not BOT_TOKEN:
        print(
            "ERROR: توکن ربات در config.py تنظیم نشده."
        )
        return

    # ==========================================
    # دیتابیس
    # ==========================================

    init_db()

    # ==========================================
    # جداول امکانات
    # ==========================================

    partner_channels.init_tables()
    partner_publisher.init_tables()

    views.init_views_db()
    members.init_members_db()
    guaranteed_members.init_guaranteed_db()
    daily_rewards.init_daily_rewards_db()
    referrals.init_referrals_db()
    force_join.init_force_join_db()
    admin_panel.init_admin_panel_db()

    print("Database initialized.")

    # ==========================================
    # اتصال به بله
    # ==========================================

    result = api("getMe")

    if not result or not result.get("ok"):
        print(
            "اتصال به API بله ناموفق بود."
        )
        print(
            "پاسخ:",
            result
        )
        return

    bot = result.get("result", {})

    bot_id = bot.get("id")
    bot_username = bot.get("username")
    referrals.set_bot_info(bot_username)

    # ==========================================
    # اطلاعات ربات برای سفارش‌ها
    # ==========================================

    views.set_bot_info(
        bot_id,
        bot_username
    )

    members.set_bot_info(
        bot_id,
        bot_username
    )

    guaranteed_members.set_bot_info(
        bot_id,
        bot_username
    )

    print(
        "Bot connected:",
        bot_username or bot_id
    )

    # ==========================================
    # اصلاح لینک‌های قدیمی
    # ==========================================

    refresh_old_bot_links()

    # ==========================================
    # اجرای Mini App
    # ==========================================

    start_miniapp_server()

    # ==========================================
    # مانیتور ممبر تضمینی
    # ==========================================

    start_guaranteed_membership_monitor()

    offset = None

    print("Bot is running...")

    # ==========================================
    # حلقه اصلی
    # ==========================================

    while True:

        try:

            params = {
                "timeout": 25
            }

            if offset is not None:
                params["offset"] = offset

            result = api(
                "getUpdates",
                params
            )

            if not result or not result.get("ok"):
                time.sleep(3)
                continue

            for update in result.get(
                "result",
                []
            ):

                offset = update["update_id"] + 1

                try:

                    if update.get("message"):

                        handle_message(
                            update["message"]
                        )

                    elif update.get(
                        "callback_query"
                    ):

                        handle_callback(
                            update["callback_query"]
                        )

                except Exception as error:

                    print(
                        "Update processing error:",
                        repr(error)
                    )

        except KeyboardInterrupt:

            print(
                "Bot stopped."
            )

            break

        except Exception as error:

            print(
                "Main loop error:",
                repr(error)
            )

            time.sleep(2)


# ==========================================
# شروع
# ==========================================

if __name__ == "__main__":
    main()
