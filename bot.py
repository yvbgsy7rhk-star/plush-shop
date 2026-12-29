import os
import asyncio
import sqlite3
from contextlib import contextmanager

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    LabeledPrice,
    PreCheckoutQuery,
)

TOKEN = "9006275062:AAHjTxcdViDNybNhmAXEZJn0W7z_YxZ6eec"
ADMIN_ID = int(os.getenv("ADMIN_ID", "8411937402"))
REVIEWS_URL = "https://t.me/pruffplush"

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

DB_PATH = "shop.db"
db_lock = asyncio.Lock()


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            price INTEGER NOT NULL
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_id INTEGER,
            product_name TEXT NOT NULL,
            price INTEGER NOT NULL,
            charge_id TEXT UNIQUE NOT NULL
        )
        """)


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


class AddProduct(StatesGroup):
    name = State()
    description = State()
    price = State()


class Support(StatesGroup):
    message = State()


def is_admin(user_id: int | None) -> bool:
    return user_id == ADMIN_ID


def keyboard(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_keyboard(user_id: int | None) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🛍 Каталог", callback_data="catalog")],
        [InlineKeyboardButton(text="🎧 Поддержка", callback_data="support")],
        [InlineKeyboardButton(text="⭐ Отзывы", url=REVIEWS_URL)],
    ]
    if is_admin(user_id):
        rows.append([InlineKeyboardButton(text="⚙️ Админ-панель", callback_data="admin")])
    return keyboard(rows)


async def send_admin_panel(chat_id: int) -> None:
    await bot.send_message(
        chat_id,
        "⚙️ PLUSH SHOP — ADMIN",
        reply_markup=keyboard([
            [InlineKeyboardButton(text="📦 Товары", callback_data="admin_products")],
            [InlineKeyboardButton(text="➕ Добавить товар", callback_data="admin_add")],
            [InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")],
        ]),
    )


@dp.message(Command("start"))
async def start(message: Message):
    user_id = message.from_user.id if message.from_user else None
    await message.answer(
        "🛍 Добро пожаловать в PLUSH SHOP!\n\nВыбери нужный раздел:",
        reply_markup=main_keyboard(user_id),
    )


@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    async with db_lock:
        with get_conn() as conn:
            products = conn.execute(
                "SELECT id, name, description, price FROM products ORDER BY id DESC"
            ).fetchall()

    if not products:
        await call.message.answer("📦 Каталог пока пуст.")
    else:
        for pid, name, description, price in products:
            await call.message.answer(
                f"📦 {name}\n\n{description}\n\n⭐ Цена: {price} Stars",
                reply_markup=keyboard([
                    [InlineKeyboardButton(text="Купить ⭐", callback_data=f"buy_{pid}")]
                ]),
            )
    await call.answer()


@dp.callback_query(F.data.startswith("buy_"))
async def buy(call: CallbackQuery):
    try:
        pid = int(call.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await call.answer("Ошибка товара", show_alert=True)
        return

    async with db_lock:
        with get_conn() as conn:
            product = conn.execute(
                "SELECT name, description, price FROM products WHERE id=?",
                (pid,),
            ).fetchone()

    if not product:
        await call.answer("Товар не найден", show_alert=True)
        return

    name, description, price = product
    await bot.send_invoice(
        chat_id=call.from_user.id,
        title=name[:32],
        description=(description or "Покупка цифрового товара")[:255],
        payload=f"product_{pid}",
        currency="XTR",
        provider_token="",
        prices=[LabeledPrice(label=name[:32], amount=price)],
    )
    await call.answer()


@dp.pre_checkout_query()
async def checkout(query: PreCheckoutQuery):
    try:
        pid = int(query.invoice_payload.split("_", 1)[1])
        async with db_lock:
            with get_conn() as conn:
                product = conn.execute("SELECT id FROM products WHERE id=?", (pid,)).fetchone()
        if not product:
            await query.answer(ok=False, error_message="Товар больше не доступен.")
            return
        await query.answer(ok=True)
    except (ValueError, IndexError):
        await query.answer(ok=False, error_message="Ошибка заказа.")


@dp.message(F.successful_payment)
async def payment(message: Message):
    sp = message.successful_payment
    user_id = message.from_user.id if message.from_user else 0

    try:
        pid = int(sp.invoice_payload.split("_", 1)[1])
    except (ValueError, IndexError):
        pid = None

    async with db_lock:
        with get_conn() as conn:
            product = None
            if pid is not None:
                product = conn.execute(
                    "SELECT name, price FROM products WHERE id=?",
                    (pid,),
                ).fetchone()

            product_name = product[0] if product else f"Товар #{pid or 'unknown'}"
            price = product[1] if product else sp.total_amount

            try:
                conn.execute(
                    """
                    INSERT INTO orders (user_id, product_id, product_name, price, charge_id)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (user_id, pid, product_name, price, sp.telegram_payment_charge_id),
                )
            except sqlite3.IntegrityError:
                await message.answer("Этот платёж уже зарегистрирован.")
                return

    await message.answer(
        "✅ Оплата успешно получена!\n\n"
        f"Товар: {product_name}\n"
        "Администратор свяжется с тобой."
    )
    await bot.send_message(
        ADMIN_ID,
        "💰 НОВЫЙ ЗАКАЗ\n\n"
        f"Товар: {product_name}\n"
        f"Сумма: {price} Stars\n"
        f"Покупатель: {user_id}\n"
        f"Платёж: {sp.telegram_payment_charge_id}",
    )


@dp.callback_query(F.data == "support")
async def support_start(call: CallbackQuery, state: FSMContext):
    await state.set_state(Support.message)
    await call.message.answer("🎧 Напиши свой вопрос одним сообщением.")
    await call.answer()


@dp.message(Support.message)
async def support_message(message: Message, state: FSMContext):
    user = message.from_user
    await bot.send_message(
        ADMIN_ID,
        "🎧 НОВОЕ ОБРАЩЕНИЕ\n\n"
        f"Пользователь: {user.id if user else 'unknown'}\n"
        f"Username: @{user.username if user and user.username else 'нет'}\n\n"
        f"Сообщение:\n{message.text or 'Вложение или медиа'}",
    )
    await message.answer("✅ Сообщение отправлено в поддержку.")
    await state.clear()


@dp.message(Command("admin"))
async def admin_command(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    await send_admin_panel(message.chat.id)


@dp.callback_query(F.data == "admin")
async def admin_button(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    await send_admin_panel(call.message.chat.id)
    await call.answer()


@dp.callback_query(F.data == "admin_products")
async def admin_products(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    async with db_lock:
        with get_conn() as conn:
            products = conn.execute("SELECT id, name, price FROM products ORDER BY id DESC").fetchall()

    if not products:
        await call.message.answer("Каталог пуст.")
    else:
        for pid, name, price in products:
            await call.message.answer(
                f"#{pid} — {name}\n⭐ {price}",
                reply_markup=keyboard([
                    [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_{pid}")]
                ]),
            )
    await call.answer()


@dp.callback_query(F.data.startswith("delete_"))
async def delete_product(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    try:
        pid = int(call.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await call.answer("Ошибка", show_alert=True)
        return

    async with db_lock:
        with get_conn() as conn:
            conn.execute("DELETE FROM products WHERE id=?", (pid,))

    await call.message.answer("✅ Товар удалён.")
    await call.answer()


@dp.callback_query(F.data == "admin_add")
async def add_product_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    await state.set_state(AddProduct.name)
    await call.message.answer("Введите название нового товара:")
    await call.answer()


@dp.message(AddProduct.name)
async def add_name(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Отправьте название текстом.")
        return
    await state.update_data(name=message.text.strip())
    await state.set_state(AddProduct.description)
    await message.answer("Введите описание товара:")


@dp.message(AddProduct.description)
async def add_description(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Отправьте описание текстом.")
        return
    await state.update_data(description=message.text.strip())
    await state.set_state(AddProduct.price)
    await message.answer("Введите цену в Telegram Stars (целое число):")


@dp.message(AddProduct.price)
async def add_price(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    try:
        price = int((message.text or "").strip())
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("Введите положительное целое число.")
        return

    data = await state.get_data()
    async with db_lock:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO products (name, description, price) VALUES (?, ?, ?)",
                (data["name"], data["description"], price),
            )

    await state.clear()
    await message.answer("✅ Товар успешно добавлен в каталог!")


@dp.callback_query(F.data == "admin_stats")
async def admin_stats(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    async with db_lock:
        with get_conn() as conn:
            products = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            revenue = conn.execute("SELECT COALESCE(SUM(price), 0) FROM orders").fetchone()[0]

    await call.message.answer(
        "📊 СТАТИСТИКА PLUSH SHOP\n\n"
        f"📦 Товаров: {products}\n"
        f"🛒 Заказов: {orders}\n"
        f"⭐ Выручка: {revenue} Stars"
    )
    await call.answer()


@dp.message(Command("reply"))
async def admin_reply(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return

    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        await message.answer("Формат:\n/reply ID_пользователя текст")
        return

    try:
        user_id = int(parts[1])
    except ValueError:
        await message.answer("Неверный ID пользователя.")
        return

    try:
        await bot.send_message(user_id, "🎧 Ответ поддержки:\n\n" + parts[2])
        await message.answer("✅ Ответ отправлен.")
    except Exception:
        await message.answer("Не удалось отправить сообщение.")


async def main():
    init_db()
    print("PLUSH SHOP started")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
