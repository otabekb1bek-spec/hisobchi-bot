import logging
import os
import re
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID_RAW = os.getenv("ADMIN_ID", "").strip()
ADMIN_ID = int(ADMIN_ID_RAW) if ADMIN_ID_RAW.isdigit() else 0
DB_PATH = Path(__file__).with_name("hisobchi.db")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Conversation states
ADD_NAME, ADD_PHONE, ADD_ITEM, ADD_AMOUNT, ADD_PAID, ADD_DUE, ADD_NOTE = range(7)
PAY_AMOUNT = 10
SEARCH_TEXT = 11
EDIT_FIELD, EDIT_VALUE = 12, 13

CATEGORY_LABELS = {
    "lent": "💸 Mendan qarzlar",
    "borrowed": "📥 Men kimdan qarzman",
    "sales": "🛒 Savdo qarzlari",
}

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["💸 Mendan qarzlar", "📥 Men kimdan qarzman"],
        ["🛒 Savdo qarzlari"],
        ["📊 Umumiy hisobot", "🔍 Qidirish"],
    ],
    resize_keyboard=True,
)


def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with db_connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS debts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL CHECK(category IN ('lent', 'borrowed', 'sales')),
                person TEXT NOT NULL,
                phone TEXT DEFAULT '',
                item TEXT DEFAULT '',
                amount INTEGER NOT NULL CHECK(amount >= 0),
                paid INTEGER NOT NULL DEFAULT 0 CHECK(paid >= 0),
                created_date TEXT NOT NULL,
                due_date TEXT DEFAULT '',
                note TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'closed'))
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_debts_category ON debts(category)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_debts_person ON debts(person)")


def is_admin(update: Update) -> bool:
    user = update.effective_user
    return bool(user and ADMIN_ID and user.id == ADMIN_ID)


async def deny(update: Update) -> None:
    if update.callback_query:
        await update.callback_query.answer("Bu bot shaxsiy foydalanish uchun.", show_alert=True)
    elif update.effective_message:
        await update.effective_message.reply_text("⛔ Bu bot shaxsiy foydalanish uchun.")


def money(value: int) -> str:
    return f"{value:,}".replace(",", " ") + " so‘m"


def parse_money(text: str) -> int | None:
    digits = re.sub(r"[^0-9]", "", text)
    if not digits:
        return None
    return int(digits)


def normalize_date(text: str) -> str | None:
    text = text.strip()
    if text in {"-", "yo'q", "yo‘q", "yoq"}:
        return ""
    for fmt in ("%d.%m.%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return None


def category_from_text(text: str) -> str | None:
    mapping = {
        "💸 Mendan qarzlar": "lent",
        "📥 Men kimdan qarzman": "borrowed",
        "🛒 Savdo qarzlari": "sales",
    }
    return mapping.get(text)


def category_menu(category: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("➕ Yangi qarz qo‘shish", callback_data=f"add:{category}")],
            [InlineKeyboardButton("📋 Faol qarzlar", callback_data=f"list:{category}:0")],
            [InlineKeyboardButton("✅ Yopilganlar", callback_data=f"closed:{category}:0")],
            [InlineKeyboardButton("📊 Bo‘lim hisoboti", callback_data=f"report:{category}")],
        ]
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    await update.message.reply_text(
        "📊 *HISOBCHI*\n\nKerakli bo‘limni tanlang:",
        reply_markup=MAIN_KEYBOARD,
        parse_mode="Markdown",
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.effective_message.reply_text("Amal bekor qilindi.", reply_markup=MAIN_KEYBOARD)
    return ConversationHandler.END


async def show_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    category = category_from_text(update.message.text)
    if not category:
        return
    await update.message.reply_text(
        f"*{CATEGORY_LABELS[category]}*\nAmalni tanlang:",
        reply_markup=category_menu(category),
        parse_mode="Markdown",
    )


async def add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_admin(update):
        await deny(update)
        return ConversationHandler.END
    query = update.callback_query
    await query.answer()
    category = query.data.split(":")[1]
    context.user_data.clear()
    context.user_data["category"] = category
    await query.message.reply_text("👤 Ism yoki tashkilot nomini kiriting:\n\nBekor qilish: /cancel")
    return ADD_NAME


async def add_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["person"] = update.message.text.strip()
    await update.message.reply_text("📞 Telefon raqamini kiriting. Bo‘lmasa `-` yuboring:", parse_mode="Markdown")
    return ADD_PHONE


async def add_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    context.user_data["phone"] = "" if text == "-" else text
    if context.user_data["category"] == "sales":
        await update.message.reply_text("📦 Mahsulot nomini kiriting. Bo‘lmasa `-` yuboring:", parse_mode="Markdown")
        return ADD_ITEM
    context.user_data["item"] = ""
    await update.message.reply_text("💵 Umumiy qarz miqdorini kiriting. Masalan: `1 250 000`", parse_mode="Markdown")
    return ADD_AMOUNT


async def add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    context.user_data["item"] = "" if text == "-" else text
    await update.message.reply_text("💵 Umumiy qarz miqdorini kiriting. Masalan: `1 250 000`", parse_mode="Markdown")
    return ADD_AMOUNT


async def add_amount(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    amount = parse_money(update.message.text)
    if amount is None or amount <= 0:
        await update.message.reply_text("❌ Summani raqam bilan kiriting. Masalan: `1250000`", parse_mode="Markdown")
        return ADD_AMOUNT
    context.user_data["amount"] = amount
    await update.message.reply_text("💰 Hozirgacha to‘langan summa. To‘lanmagan bo‘lsa `0`:", parse_mode="Markdown")
    return ADD_PAID


async def add_paid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    paid = parse_money(update.message.text)
    if paid is None or paid < 0:
        await update.message.reply_text("❌ To‘langan summani raqam bilan kiriting:")
        return ADD_PAID
    if paid > context.user_data["amount"]:
        await update.message.reply_text("❌ To‘langan summa umumiy qarzdan katta bo‘lishi mumkin emas.")
        return ADD_PAID
    context.user_data["paid"] = paid
    await update.message.reply_text("📅 Qaytarish/to‘lash muddati (`31.12.2026`). Bo‘lmasa `-`:", parse_mode="Markdown")
    return ADD_DUE


async def add_due(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    due = normalize_date(update.message.text)
    if due is None:
        await update.message.reply_text("❌ Sana formati noto‘g‘ri. Masalan: `31.12.2026` yoki `-`", parse_mode="Markdown")
        return ADD_DUE
    context.user_data["due_date"] = due
    await update.message.reply_text("📝 Izoh kiriting. Bo‘lmasa `-`:", parse_mode="Markdown")
    return ADD_NOTE


async def add_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    note = update.message.text.strip()
    data = context.user_data
    paid = data["paid"]
    amount = data["amount"]
    status = "closed" if paid >= amount else "active"
    with db_connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO debts(category, person, phone, item, amount, paid, created_date, due_date, note, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["category"], data["person"], data["phone"], data["item"], amount,
                paid, datetime.now().strftime("%d.%m.%Y"), data["due_date"],
                "" if note == "-" else note, status,
            ),
        )
        debt_id = cursor.lastrowid
    remaining = amount - paid
    await update.message.reply_text(
        f"✅ Saqlandi!\n\nID: #{debt_id}\n👤 {data['person']}\n💵 Jami: {money(amount)}\n"
        f"💰 To‘langan: {money(paid)}\n🔴 Qoldiq: {money(remaining)}",
        reply_markup=MAIN_KEYBOARD,
    )
    context.user_data.clear()
    return ConversationHandler.END


def debt_text(row: sqlite3.Row) -> str:
    remaining = row["amount"] - row["paid"]
    lines = [
        f"*#{row['id']} — {row['person']}*",
        f"📁 {CATEGORY_LABELS[row['category']]}",
        f"💵 Jami: {money(row['amount'])}",
        f"💰 To‘langan: {money(row['paid'])}",
        f"🔴 Qoldiq: {money(remaining)}",
        f"📅 Kiritilgan: {row['created_date']}",
    ]
    if row["phone"]:
        lines.append(f"📞 {row['phone']}")
    if row["item"]:
        lines.append(f"📦 {row['item']}")
    if row["due_date"]:
        lines.append(f"⏰ Muddat: {row['due_date']}")
    if row["note"]:
        lines.append(f"📝 {row['note']}")
    lines.append("✅ Yopilgan" if row["status"] == "closed" else "🟡 Faol")
    return "\n".join(lines)


def debt_buttons(debt_id: int, status: str) -> InlineKeyboardMarkup:
    buttons = []
    if status == "active":
        buttons.append([InlineKeyboardButton("💰 To‘lov kiritish", callback_data=f"pay:{debt_id}")])
    buttons.extend([
        [InlineKeyboardButton("✏️ Tahrirlash", callback_data=f"edit:{debt_id}")],
        [InlineKeyboardButton("🗑 O‘chirish", callback_data=f"deleteask:{debt_id}")],
    ])
    return InlineKeyboardMarkup(buttons)


async def list_debts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    query = update.callback_query
    await query.answer()
    action, category, page_raw = query.data.split(":")
    status = "active" if action == "list" else "closed"
    page = int(page_raw)
    per_page = 5
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT * FROM debts WHERE category=? AND status=? ORDER BY id DESC LIMIT ? OFFSET ?",
            (category, status, per_page, page * per_page),
        ).fetchall()
        total = conn.execute(
            "SELECT COUNT(*) FROM debts WHERE category=? AND status=?", (category, status)
        ).fetchone()[0]
    if not rows:
        await query.message.reply_text("Hozircha yozuv yo‘q.")
        return
    title = "Faol qarzlar" if status == "active" else "Yopilgan qarzlar"
    await query.message.reply_text(f"*{CATEGORY_LABELS[category]} — {title}*", parse_mode="Markdown")
    for row in rows:
        await query.message.reply_text(debt_text(row), reply_markup=debt_buttons(row["id"], row["status"]), parse_mode="Markdown")
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Oldingi", callback_data=f"{action}:{category}:{page-1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("Keyingi ➡️", callback_data=f"{action}:{category}:{page+1}"))
    if nav:
        await query.message.reply_text(f"Sahifa {page + 1}", reply_markup=InlineKeyboardMarkup([nav]))


async def pay_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_admin(update):
        await deny(update)
        return ConversationHandler.END
    query = update.callback_query
    await query.answer()
    debt_id = int(query.data.split(":")[1])
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM debts WHERE id=?", (debt_id,)).fetchone()
    if not row:
        await query.message.reply_text("Yozuv topilmadi.")
        return ConversationHandler.END
    context.user_data.clear()
    context.user_data["pay_id"] = debt_id
    context.user_data["remaining"] = row["amount"] - row["paid"]
    await query.message.reply_text(
        f"{row['person']}ning qoldig‘i: {money(context.user_data['remaining'])}\n\nTo‘lov summasini kiriting:"
    )
    return PAY_AMOUNT


async def pay_amount(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    payment = parse_money(update.message.text)
    remaining = context.user_data.get("remaining", 0)
    if payment is None or payment <= 0 or payment > remaining:
        await update.message.reply_text(f"❌ 1 dan {money(remaining)}gacha summa kiriting.")
        return PAY_AMOUNT
    debt_id = context.user_data["pay_id"]
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM debts WHERE id=?", (debt_id,)).fetchone()
        new_paid = row["paid"] + payment
        status = "closed" if new_paid >= row["amount"] else "active"
        conn.execute("UPDATE debts SET paid=?, status=? WHERE id=?", (new_paid, status, debt_id))
        updated = conn.execute("SELECT * FROM debts WHERE id=?", (debt_id,)).fetchone()
    await update.message.reply_text("✅ To‘lov kiritildi.\n\n" + debt_text(updated), reply_markup=MAIN_KEYBOARD, parse_mode="Markdown")
    context.user_data.clear()
    return ConversationHandler.END


async def delete_ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    query = update.callback_query
    await query.answer()
    debt_id = int(query.data.split(":")[1])
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("Ha, o‘chirish", callback_data=f"delete:{debt_id}"),
        InlineKeyboardButton("Yo‘q", callback_data="noop"),
    ]])
    await query.message.reply_text(f"⚠️ #{debt_id} yozuvini butunlay o‘chirasizmi?", reply_markup=kb)


async def delete_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    query = update.callback_query
    await query.answer()
    debt_id = int(query.data.split(":")[1])
    with db_connect() as conn:
        conn.execute("DELETE FROM debts WHERE id=?", (debt_id,))
    await query.edit_message_text(f"🗑 #{debt_id} yozuvi o‘chirildi.")


async def noop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer("Bekor qilindi")
    await update.callback_query.edit_message_text("O‘chirish bekor qilindi.")


async def report_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    query = update.callback_query
    await query.answer()
    category = query.data.split(":")[1]
    with db_connect() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) count_all,
                   COALESCE(SUM(amount),0) total,
                   COALESCE(SUM(paid),0) paid,
                   COALESCE(SUM(amount-paid),0) remaining,
                   SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) active_count
            FROM debts WHERE category=?
            """, (category,)
        ).fetchone()
    await query.message.reply_text(
        f"*{CATEGORY_LABELS[category]} — HISOBOT*\n\n"
        f"🧾 Jami yozuv: {row['count_all']}\n"
        f"🟡 Faol yozuv: {row['active_count'] or 0}\n"
        f"💵 Umumiy summa: {money(row['total'])}\n"
        f"✅ To‘langan: {money(row['paid'])}\n"
        f"🔴 Qoldiq: {money(row['remaining'])}",
        parse_mode="Markdown",
    )


async def overall_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    with db_connect() as conn:
        rows = conn.execute(
            """
            SELECT category, COUNT(*) count_all,
                   COALESCE(SUM(amount),0) total,
                   COALESCE(SUM(paid),0) paid,
                   COALESCE(SUM(amount-paid),0) remaining
            FROM debts GROUP BY category
            """
        ).fetchall()
    data = {r["category"]: r for r in rows}
    lines = ["📊 *UMUMIY HISOBOT*", ""]
    for category in ("lent", "borrowed", "sales"):
        row = data.get(category)
        remaining = row["remaining"] if row else 0
        count = row["count_all"] if row else 0
        lines.extend([f"*{CATEGORY_LABELS[category]}*", f"🧾 {count} ta | 🔴 {money(remaining)}", ""])
    lent = data.get("lent")["remaining"] if data.get("lent") else 0
    borrowed = data.get("borrowed")["remaining"] if data.get("borrowed") else 0
    sales = data.get("sales")["remaining"] if data.get("sales") else 0
    lines.append(f"📌 Siz olishingiz kerak: *{money(lent + sales)}*")
    lines.append(f"📌 Siz berishingiz kerak: *{money(borrowed)}*")
    lines.append(f"⚖️ Farq: *{money(lent + sales - borrowed)}*")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def search_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_admin(update):
        await deny(update)
        return ConversationHandler.END
    context.user_data.clear()
    await update.message.reply_text("🔍 Ism, telefon yoki mahsulot nomini kiriting:\n\nBekor qilish: /cancel")
    return SEARCH_TEXT


async def search_result(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    term = update.message.text.strip()
    like = f"%{term}%"
    with db_connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM debts
            WHERE person LIKE ? OR phone LIKE ? OR item LIKE ? OR note LIKE ?
            ORDER BY status ASC, id DESC LIMIT 20
            """, (like, like, like, like)
        ).fetchall()
    if not rows:
        await update.message.reply_text("Hech narsa topilmadi.", reply_markup=MAIN_KEYBOARD)
    else:
        await update.message.reply_text(f"🔍 “{term}” bo‘yicha {len(rows)} ta natija:")
        for row in rows:
            await update.message.reply_text(debt_text(row), reply_markup=debt_buttons(row["id"], row["status"]), parse_mode="Markdown")
    return ConversationHandler.END


async def edit_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_admin(update):
        await deny(update)
        return ConversationHandler.END
    query = update.callback_query
    await query.answer()
    debt_id = int(query.data.split(":")[1])
    context.user_data.clear()
    context.user_data["edit_id"] = debt_id
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Ism", callback_data="field:person"), InlineKeyboardButton("📞 Telefon", callback_data="field:phone")],
        [InlineKeyboardButton("📦 Mahsulot", callback_data="field:item"), InlineKeyboardButton("💵 Jami summa", callback_data="field:amount")],
        [InlineKeyboardButton("⏰ Muddat", callback_data="field:due_date"), InlineKeyboardButton("📝 Izoh", callback_data="field:note")],
    ])
    await query.message.reply_text("Qaysi maydonni o‘zgartirasiz?", reply_markup=kb)
    return EDIT_FIELD


async def edit_field(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    field = query.data.split(":")[1]
    context.user_data["edit_field"] = field
    labels = {
        "person": "yangi ismni", "phone": "yangi telefonni", "item": "yangi mahsulotni",
        "amount": "yangi umumiy summani", "due_date": "yangi muddatni (31.12.2026 yoki -)",
        "note": "yangi izohni",
    }
    await query.message.reply_text(f"{labels[field].capitalize()} kiriting:")
    return EDIT_VALUE


async def edit_value(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    debt_id = context.user_data["edit_id"]
    field = context.user_data["edit_field"]
    value = update.message.text.strip()
    allowed = {"person", "phone", "item", "amount", "due_date", "note"}
    if field not in allowed:
        await update.message.reply_text("Noto‘g‘ri maydon.")
        return ConversationHandler.END
    if field == "amount":
        amount = parse_money(value)
        if not amount or amount <= 0:
            await update.message.reply_text("❌ Summani raqam bilan kiriting.")
            return EDIT_VALUE
        with db_connect() as conn:
            row = conn.execute("SELECT paid FROM debts WHERE id=?", (debt_id,)).fetchone()
            if row and amount < row["paid"]:
                await update.message.reply_text(f"❌ Jami summa to‘langan {money(row['paid'])}dan kam bo‘la olmaydi.")
                return EDIT_VALUE
        value = amount
    elif field == "due_date":
        parsed = normalize_date(value)
        if parsed is None:
            await update.message.reply_text("❌ Sana formati noto‘g‘ri.")
            return EDIT_VALUE
        value = parsed
    elif value == "-":
        value = ""
    with db_connect() as conn:
        conn.execute(f"UPDATE debts SET {field}=? WHERE id=?", (value, debt_id))
        if field == "amount":
            conn.execute(
                "UPDATE debts SET status=CASE WHEN paid>=amount THEN 'closed' ELSE 'active' END WHERE id=?",
                (debt_id,),
            )
        row = conn.execute("SELECT * FROM debts WHERE id=?", (debt_id,)).fetchone()
    await update.message.reply_text("✅ O‘zgartirildi.\n\n" + debt_text(row), reply_markup=MAIN_KEYBOARD, parse_mode="Markdown")
    context.user_data.clear()
    return ConversationHandler.END


async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        await deny(update)
        return
    await update.message.reply_text("Pastdagi menyudan foydalaning yoki /start bosing.", reply_markup=MAIN_KEYBOARD)



class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Hisobchi bot ishlayapti")

    def log_message(self, format, *args):
        return


def start_health_server() -> None:
    port = int(os.getenv("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logger.info("Health server %s-portda ishga tushdi", port)


def main() -> None:
    if not BOT_TOKEN or not ADMIN_ID:
        raise RuntimeError(".env faylida BOT_TOKEN va ADMIN_ID ni to‘g‘ri kiriting.")
    init_db()
    start_health_server()
    app = Application.builder().token(BOT_TOKEN).build()

    add_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(add_start, pattern=r"^add:(lent|borrowed|sales)$")],
        states={
            ADD_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_name)],
            ADD_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_phone)],
            ADD_ITEM: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_item)],
            ADD_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_amount)],
            ADD_PAID: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_paid)],
            ADD_DUE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_due)],
            ADD_NOTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_note)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )
    pay_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(pay_start, pattern=r"^pay:\d+$")],
        states={PAY_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, pay_amount)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )
    search_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex(r"^🔍 Qidirish$"), search_start)],
        states={SEARCH_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, search_result)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )
    edit_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(edit_start, pattern=r"^edit:\d+$")],
        states={
            EDIT_FIELD: [CallbackQueryHandler(edit_field, pattern=r"^field:(person|phone|item|amount|due_date|note)$")],
            EDIT_VALUE: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_value)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(add_conv)
    app.add_handler(pay_conv)
    app.add_handler(search_conv)
    app.add_handler(edit_conv)
    app.add_handler(MessageHandler(filters.Regex(r"^(💸 Mendan qarzlar|📥 Men kimdan qarzman|🛒 Savdo qarzlari)$"), show_category))
    app.add_handler(MessageHandler(filters.Regex(r"^📊 Umumiy hisobot$"), overall_report))
    app.add_handler(CallbackQueryHandler(list_debts, pattern=r"^(list|closed):(lent|borrowed|sales):\d+$"))
    app.add_handler(CallbackQueryHandler(report_category, pattern=r"^report:(lent|borrowed|sales)$"))
    app.add_handler(CallbackQueryHandler(delete_ask, pattern=r"^deleteask:\d+$"))
    app.add_handler(CallbackQueryHandler(delete_confirm, pattern=r"^delete:\d+$"))
    app.add_handler(CallbackQueryHandler(noop, pattern=r"^noop$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown))

    logger.info("Hisobchi bot ishga tushdi")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
