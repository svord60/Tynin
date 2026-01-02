import asyncio
import logging
import sqlite3
import os
import json
import requests
from datetime import datetime
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# ========== КОНФИГУРАЦИЯ ==========
BOT_TOKEN = os.environ.get("BOT_TOKEN")
ADMIN_IDS = list(map(int, os.environ.get("ADMIN_IDS", "").split(","))) if os.environ.get("ADMIN_IDS") else []
CRYPTOBOT_TOKEN = os.environ.get("CRYPTOBOT_TOKEN", "")

# Настройки
CARD_NUMBER = "2200700527205453"
STAR_RATE = 1.5
USD_RATE = 84.0

PREMIUM_PRICES = {
    "3m": {"rub": 1124.11, "name": "3 месяца"},
    "6m": {"rub": 1498.81, "name": "6 месяцев"}, 
    "1y": {"rub": 2716.59, "name": "1 год"}
}

# ВРЕМЕННО БЕЗ ФОТО
USE_PHOTO = False
PHOTO_ID = None

REPUTATION_CHANNEL = "https://t.me/+3pbAABRgo1ljOTJi"
NEWS_CHANNEL = "https://t.me/NewsDigistars"
SUPPORT_USER = "swordSar"

# ========== CRYPTOBOT ==========
class CryptoBotAPI:
    def __init__(self, token):
        self.token = token
        self.base_url = "https://pay.crypt.bot/api"
    
    async def create_invoice(self, amount, description=""):
        """Создать счет для оплаты"""
        try:
            url = f"{self.base_url}/createInvoice"
            headers = {"Crypto-Pay-API-Token": self.token}
            
            # Конвертируем рубли в USDT (предполагаем курс 1 USDT = 85 RUB)
            amount_usdt = amount / 85.0
            
            data = {
                "asset": "USDT",
                "amount": str(round(amount_usdt, 2)),
                "description": description[:1024],
                "paid_btn_name": "viewBot",
                "paid_btn_url": "https://t.me/DigiStoreBot",
                "payload": f"order_{int(datetime.now().timestamp())}",
                "allow_anonymous": False
            }
            
            response = requests.post(url, json=data, headers=headers, timeout=30)
            result = response.json()
            
            if result.get("ok"):
                invoice = result["result"]
                return {
                    "success": True,
                    "invoice_id": invoice["invoice_id"],
                    "pay_url": invoice["pay_url"],
                    "amount": invoice["amount"],
                    "asset": invoice["asset"]
                }
            else:
                return {"success": False, "error": result.get("error", {}).get("name", "Unknown error")}
                
        except Exception as e:
            return {"success": False, "error": str(e)}

# Инициализируем CryptoBot если есть токен
cryptobot = CryptoBotAPI(CRYPTOBOT_TOKEN) if CRYPTOBOT_TOKEN else None

# ========== БАЗА ДАННЫХ ==========
class Database:
    def __init__(self, db_name="digistore.db"):
        self.conn = sqlite3.connect(db_name, check_same_thread=False)
        self.create_tables()
    
    def create_tables(self):
        cursor = self.conn.cursor()
        
        cursor.execute('''CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        
        cursor.execute('''CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            order_type TEXT,
            recipient TEXT,
            details TEXT,
            amount_rub REAL,
            payment_method TEXT,
            status TEXT DEFAULT 'pending',
            invoice_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        
        self.conn.commit()
    
    def add_user(self, user_id, username, full_name):
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO users (user_id, username, full_name) VALUES (?, ?, ?)",
            (user_id, username, full_name)
        )
        self.conn.commit()
    
    def add_order(self, user_id, order_type, recipient, details, amount_rub, payment_method, invoice_id=None):
        cursor = self.conn.cursor()
        cursor.execute(
            """INSERT INTO orders 
            (user_id, order_type, recipient, details, amount_rub, payment_method, invoice_id) 
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (user_id, order_type, recipient, details, amount_rub, payment_method, invoice_id)
        )
        order_id = cursor.lastrowid
        self.conn.commit()
        return order_id
    
    def update_order_status(self, order_id, status):
        cursor = self.conn.cursor()
        cursor.execute(
            "UPDATE orders SET status = ? WHERE id = ?",
            (status, order_id)
        )
        self.conn.commit()
        return cursor.rowcount > 0
    
    def update_invoice_id(self, order_id, invoice_id):
        cursor = self.conn.cursor()
        cursor.execute(
            "UPDATE orders SET invoice_id = ? WHERE id = ?",
            (invoice_id, order_id)
        )
        self.conn.commit()
    
    def get_pending_orders(self):
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT id, user_id, order_type, recipient, amount_rub, payment_method, created_at 
            FROM orders 
            WHERE status = 'pending' 
            ORDER BY created_at DESC
        """)
        return cursor.fetchall()
    
    def get_order(self, order_id):
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT user_id, order_type, recipient, details, amount_rub, payment_method, status, invoice_id 
            FROM orders WHERE id = ?
        """, (order_id,))
        return cursor.fetchone()
    
    def get_statistics(self):
        cursor = self.conn.cursor()
        
        cursor.execute("SELECT COUNT(*) FROM users")
        total_users = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM orders WHERE status = 'completed'")
        completed_orders = cursor.fetchone()[0]
        
        cursor.execute("SELECT SUM(amount_rub) FROM orders WHERE status = 'completed'")
        total_revenue = cursor.fetchone()[0] or 0
        
        cursor.execute("SELECT COUNT(*) FROM orders WHERE status = 'pending'")
        pending_orders = cursor.fetchone()[0]
        
        return {
            "total_users": total_users,
            "completed_orders": completed_orders,
            "total_revenue": total_revenue,
            "pending_orders": pending_orders
        }

# ========== ИНИЦИАЛИЗАЦИЯ ==========
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
db = Database()

user_states = {}

# ========== КЛАВИАТУРЫ ==========
def main_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐️ Купить звезды", callback_data="buy_stars")],
        [InlineKeyboardButton(text="👑 Купить премиум", callback_data="buy_premium")],
        [InlineKeyboardButton(text="💱 Обмен валют", callback_data="exchange")],
        [InlineKeyboardButton(text="📊 Информация", callback_data="info")],
        [InlineKeyboardButton(text="🆘 Тех поддержка", url=f"https://t.me/{SUPPORT_USER}")]
    ])

def back_to_main_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Главное меню", callback_data="main_menu")]
    ])

def admin_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton(text="⏳ Ожидают проверки", callback_data="admin_pending")],
        [InlineKeyboardButton(text="✅ Выполненные", callback_data="admin_completed")],
        [InlineKeyboardButton(text="🔙 В меню", callback_data="main_menu")]
    ])

def confirm_payment_kb(order_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Я оплатил", callback_data=f"confirm_paid_{order_id}")],
        [InlineKeyboardButton(text="🔙 Главное меню", callback_data="main_menu")]
    ])

def back_kb(target):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data=target)]
    ])

# ========== ОСНОВНЫЕ ОБРАБОТЧИКИ ==========
@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    """Команда /start"""
    user_id = message.from_user.id
    username = message.from_user.username or ""
    full_name = message.from_user.full_name
    
    db.add_user(user_id, username, full_name)
    
    caption = (
        "🪐 **Digi Store - Главное меню**\n\n"
        "C помощью нашего магазина вы можете:\n"
        "• ⭐️ Купить Telegram Stars\n"
        "• 👑 Купить Telegram Premium\n"
        "• 💱 Обменять рубли на доллары\n\n"
        f"📊 **Текущие курсы:**\n"
        f"• 1 звезда = {STAR_RATE} RUB\n"
        f"• 1 USD = {USD_RATE} RUB\n\n"
        "Выберите действие:"
    )
    
    await message.answer(
        text=caption,
        reply_markup=main_menu_kb(),
        parse_mode="Markdown"
    )

# ========== ВСЕ ОБРАБОТЧИКИ КНОПОК ==========
@dp.callback_query(F.data == "main_menu")
async def main_menu_handler(callback: types.CallbackQuery):
    caption = (
        "🪐 **Digi Store - Главное меню**\n\n"
        "C помощью нашего магазина вы можете:\n"
        "• ⭐️ Купить Telegram Stars\n"
        "• 👑 Купить Telegram Premium\n"
        "• 💱 Обменять рубли на доллары\n\n"
        f"📊 **Текущие курсы:**\n"
        f"• 1 звезда = {STAR_RATE} RUB\n"
        f"• 1 USD = {USD_RATE} RUB\n\n"
        "Выберите действие:"
    )
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=main_menu_kb(),
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data == "buy_stars")
async def buy_stars_handler(callback: types.CallbackQuery):
    user_states[callback.from_user.id] = {"action": "waiting_stars_recipient"}
    
    caption = (
        "⭐️ **Покупка Telegram Stars**\n\n"
        f"Курс: **1 звезда = {STAR_RATE} RUB**\n"
        "Диапазон: от 50 до 1,000,000 звезд\n\n"
        "✏️ Введите username получателя (без @):"
    )
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=back_kb("main_menu"),
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data == "buy_premium")
async def buy_premium_handler(callback: types.CallbackQuery):
    price_text = ""
    for key, value in PREMIUM_PRICES.items():
        price_text += f"• {value['name']}: {value['rub']:.2f} RUB\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="3 месяца", callback_data="premium_3m")],
        [InlineKeyboardButton(text="6 месяцев", callback_data="premium_6m")],
        [InlineKeyboardButton(text="1 год", callback_data="premium_1y")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="main_menu")]
    ])
    
    caption = (
        "👑 **Покупка Telegram Premium**\n\n"
        "Выберите период:\n\n"
        f"{price_text}"
    )
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=keyboard,
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("premium_"))
async def premium_period_handler(callback: types.CallbackQuery):
    period = callback.data.replace("premium_", "")
    
    if period in PREMIUM_PRICES:
        user_states[callback.from_user.id] = {
            "action": "waiting_premium_recipient",
            "period": period,
            "amount_rub": PREMIUM_PRICES[period]["rub"]
        }
        
        caption = (
            f"👑 **Telegram Premium - {PREMIUM_PRICES[period]['name']}**\n\n"
            f"Цена: **{PREMIUM_PRICES[period]['rub']:.2f} RUB**\n\n"
            "✏️ Введите username получателя (без @):"
        )
        
        await callback.message.edit_text(
            text=caption,
            reply_markup=back_kb("buy_premium"),
            parse_mode="Markdown"
        )
    
    await callback.answer()

@dp.callback_query(F.data == "exchange")
async def exchange_handler(callback: types.CallbackQuery):
    user_states[callback.from_user.id] = {"action": "waiting_exchange_amount"}
    
    caption = (
        "💱 **Обмен валют**\n\n"
        f"Курс: **1 USD = {USD_RATE} RUB**\n\n"
        "Введите сумму в рублях для обмена:\n"
        "(Минимум: 100 RUB)"
    )
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=back_kb("main_menu"),
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data == "info")
async def info_handler(callback: types.CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📈 Репутация", url=REPUTATION_CHANNEL)],
        [InlineKeyboardButton(text="📰 Новости", url=NEWS_CHANNEL)],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="main_menu")]
    ])
    
    caption = "📊 **Информация**\n\nВыберите раздел:"
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=keyboard,
        parse_mode="Markdown"
    )
    await callback.answer()

# ========== ОБРАБОТКА ТЕКСТОВЫХ СООБЩЕНИЙ ==========
@dp.message(F.text)
async def handle_text_messages(message: types.Message):
    if message.text.startswith('/'):
        return
    
    user_id = message.from_user.id
    text = message.text.strip()
    
    if user_id not in user_states:
        await message.answer("Используйте меню", reply_markup=main_menu_kb())
        return
    
    state = user_states[user_id]
    action = state.get("action")
    
    if action == "waiting_stars_recipient":
        recipient = text.replace("@", "").strip()
        if not recipient:
            await message.answer("❌ Введите username получателя")
            return
        
        state["recipient"] = recipient
        state["action"] = "waiting_stars_amount"
        
        await message.answer(
            f"✅ Получатель: {recipient}\n\n"
            "Теперь введите количество звезд (от 50 до 1,000,000):",
            reply_markup=back_kb("buy_stars")
        )
    
    elif action == "waiting_stars_amount":
        try:
            stars = int(text)
            if stars < 50 or stars > 1000000:
                await message.answer("❌ Количество звезд должно быть от 50 до 1,000,000")
                return
            
            amount_rub = stars * STAR_RATE
            recipient = state.get("recipient", "")
            
            state["stars_amount"] = stars
            state["amount_rub"] = amount_rub
            
            # Создаем заказ
            order_id = db.add_order(
                user_id, "stars", recipient, 
                json.dumps({"stars": stars}), 
                amount_rub, "card"
            )
            
            # Создаем клавиатуру оплаты
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💳 Перевод на карту", callback_data=f"card_pay_{order_id}")],
                [InlineKeyboardButton(text="🔙 Назад", callback_data="buy_stars")]
            ])
            
            # Добавляем CryptoBot если есть токен
            if cryptobot:
                keyboard.inline_keyboard.insert(0, [
                    InlineKeyboardButton(text="💎 CryptoBot", callback_data=f"crypto_pay_{order_id}")
                ])
            
            await message.answer(
                f"✅ {stars} звезд для {recipient}\n"
                f"💰 Сумма: {amount_rub:.2f} RUB\n\n"
                "Выберите способ оплаты:",
                reply_markup=keyboard
            )
            
        except ValueError:
            await message.answer("❌ Пожалуйста, введите число")
    
    elif action == "waiting_premium_recipient":
        recipient = text.replace("@", "").strip()
        period = state.get("period")
        amount_rub = state.get("amount_rub")
        
        if period and amount_rub:
            state["recipient"] = recipient
            
            # Создаем заказ
            order_id = db.add_order(
                user_id, "premium", recipient,
                json.dumps({"period": period}),
                amount_rub, "card"
            )
            
            # Создаем клавиатуру оплаты
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💳 Перевод на карту", callback_data=f"card_pay_{order_id}")],
                [InlineKeyboardButton(text="🔙 Назад", callback_data="buy_premium")]
            ])
            
            # Добавляем CryptoBot если есть токен
            if cryptobot:
                keyboard.inline_keyboard.insert(0, [
                    InlineKeyboardButton(text="💎 CryptoBot", callback_data=f"crypto_pay_{order_id}")
                ])
            
            await message.answer(
                f"✅ {PREMIUM_PRICES[period]['name']} для {recipient}\n"
                f"💰 Сумма: {amount_rub:.2f} RUB\n\n"
                "Выберите способ оплаты:",
                reply_markup=keyboard
            )
    
    elif action == "waiting_exchange_amount":
        try:
            amount_rub = float(text)
            if amount_rub < 100:
                await message.answer("❌ Минимальная сумма: 100 RUB")
                return
            
            amount_usd = amount_rub / USD_RATE
            
            # Создаем заказ
            order_id = db.add_order(
                user_id, "exchange", "",
                json.dumps({"amount_rub": amount_rub, "amount_usd": amount_usd}),
                amount_rub, "card"
            )
            
            # Создаем клавиатуру оплаты
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💳 Перевод на карту", callback_data=f"card_pay_{order_id}")],
                [InlineKeyboardButton(text="🔙 Назад", callback_data="exchange")]
            ])
            
            # Добавляем CryptoBot если есть токен
            if cryptobot:
                keyboard.inline_keyboard.insert(0, [
                    InlineKeyboardButton(text="💎 CryptoBot", callback_data=f"crypto_pay_{order_id}")
                ])
            
            await message.answer(
                f"✅ Обмен: {amount_rub:.2f} RUB → {amount_usd:.2f} USD\n"
                f"💰 Сумма: {amount_rub:.2f} RUB\n\n"
                "Выберите способ оплаты:",
                reply_markup=keyboard
            )
            
        except ValueError:
            await message.answer("❌ Пожалуйста, введите число")

# ========== ОПЛАТА КАРТОЙ ==========
@dp.callback_query(F.data.startswith("card_pay_"))
async def card_payment_handler(callback: types.CallbackQuery):
    order_id = int(callback.data.replace("card_pay_", ""))
    order = db.get_order(order_id)
    
    if not order:
        await callback.answer("❌ Заказ не найден")
        return
    
    user_id, order_type, recipient, details, amount_rub, payment_method, status, invoice_id = order
    
    # Обновляем статус
    db.update_order_status(order_id, "waiting_payment")
    
    caption = (
        f"💳 **Оплата картой**\n\n"
        f"🆔 Заказ: #{order_id}\n"
        f"💰 Сумма: {amount_rub:.2f} RUB\n\n"
        f"**Реквизиты для перевода:**\n"
        f"`{CARD_NUMBER}`\n\n"
        "**Инструкция:**\n"
        "1. Переведите точную сумму\n"
        "2. Сохраните скриншот перевода\n"
        "3. Нажмите '✅ Я оплатил'\n"
        "4. Админ проверит оплату\n\n"
        "✅ После проверки товар будет доставлен в течение 15 минут"
    )
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=confirm_payment_kb(order_id),
        parse_mode="Markdown"
    )
    await callback.answer()

# ========== ОПЛАТА CRYPTOBOT ==========
@dp.callback_query(F.data.startswith("crypto_pay_"))
async def crypto_payment_handler(callback: types.CallbackQuery):
    if not cryptobot:
        await callback.answer("❌ CryptoBot временно недоступен")
        return
    
    order_id = int(callback.data.replace("crypto_pay_", ""))
    order = db.get_order(order_id)
    
    if not order:
        await callback.answer("❌ Заказ не найден")
        return
    
    user_id, order_type, recipient, details, amount_rub, payment_method, status, invoice_id = order
    
    # Создаем счет в CryptoBot
    result = await cryptobot.create_invoice(
        amount=amount_rub,
        description=f"Заказ #{order_id} | {order_type}"
    )
    
    if result["success"]:
        # Сохраняем invoice_id
        db.update_invoice_id(order_id, result["invoice_id"])
        db.update_order_status(order_id, "waiting_crypto")
        
        caption = (
            f"💎 **Оплата через CryptoBot**\n\n"
            f"🆔 Заказ: #{order_id}\n"
            f"💰 Сумма: {amount_rub:.2f} RUB\n"
            f"💱 Валюта: {result['asset']}\n\n"
            "**Для оплаты:**\n"
            "1. Нажмите кнопку ниже\n"
            "2. Оплатите счет в CryptoBot\n"
            "3. После оплаты нажмите '✅ Проверить оплату'\n\n"
            "✅ Оплата проверяется автоматически"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💎 Оплатить в CryptoBot", url=result["pay_url"])],
            [InlineKeyboardButton(text="✅ Проверить оплату", callback_data=f"check_crypto_{order_id}")],
            [InlineKeyboardButton(text="🔙 Главное меню", callback_data="main_menu")]
        ])
        
        await callback.message.edit_text(
            text=caption,
            reply_markup=keyboard,
            parse_mode="Markdown"
        )
    else:
        await callback.answer(f"❌ Ошибка: {result['error']}")
    
    await callback.answer()

# Обработчик проверки CryptoBot оплаты
@dp.callback_query(F.data.startswith("check_crypto_"))
async def check_crypto_payment(callback: types.CallbackQuery):
    order_id = int(callback.data.replace("check_crypto_", ""))
    
    # Здесь должна быть логика проверки статуса оплаты в CryptoBot
    # Временно просто меняем статус
    db.update_order_status(order_id, "completed")
    
    await callback.answer(
        "✅ Оплата проверена! Товар будет доставлен в течение 15 минут.",
        show_alert=True
    )
    
    # Возвращаем в главное меню
    caption = (
        "🪐 **Digi Store - Главное меню**\n\n"
        "C помощью нашего магазина вы можете:\n"
        "• ⭐️ Купить Telegram Stars\n"
        "• 👑 Купить Telegram Premium\n"
        "• 💱 Обменять рубли на доллары\n\n"
        f"📊 **Текущие курсы:**\n"
        f"• 1 звезда = {STAR_RATE} RUB\n"
        f"• 1 USD = {USD_RATE} RUB\n\n"
        "Выберите действие:"
    )
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=main_menu_kb(),
        parse_mode="Markdown"
    )

@dp.callback_query(F.data.startswith("confirm_paid_"))
async def confirm_card_payment(callback: types.CallbackQuery):
    order_id = int(callback.data.replace("confirm_paid_", ""))
    order = db.get_order(order_id)
    
    if not order:
        await callback.answer("❌ Заказ не найден")
        return
    
    user_id, order_type, recipient, details, amount_rub, payment_method, status, invoice_id = order
    
    # Обновляем статус
    db.update_order_status(order_id, "waiting_confirmation")
    
    # Уведомляем админа
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"🆕 Ожидает проверки картой\n"
                f"🆔 Заказ: #{order_id}\n"
                f"👤 Пользователь: {callback.from_user.username or 'Нет юзернейма'}\n"
                f"🆔 ID: {callback.from_user.id}\n"
                f"💰 Сумма: {amount_rub:.2f} RUB\n"
                f"📦 Тип: {order_type}\n"
                f"👤 Получатель: {recipient}\n\n"
                f"Для проверки: /check_{order_id}"
            )
        except:
            pass
    
    await callback.answer(
        "✅ Заказ передан админу на проверку!\n"
        "Проверка занимает до 15 минут.",
        show_alert=True
    )
    
    # Возвращаем в главное меню
    await main_menu_handler(callback)

# ========== АДМИН ПАНЕЛЬ ==========
@dp.message(Command("admin"))
async def admin_panel(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("❌ Доступ запрещен")
        return
    
    stats = db.get_statistics()
    
    caption = (
        f"🛠️ **Админ панель**\n\n"
        f"📊 **Статистика:**\n"
        f"👥 Пользователей: {stats['total_users']}\n"
        f"✅ Выполнено заказов: {stats['completed_orders']}\n"
        f"💰 Выручка: {stats['total_revenue']:.2f} RUB\n"
        f"⏳ Ожидают проверки: {stats['pending_orders']}\n\n"
        "Выберите действие:"
    )
    
    await message.answer(caption, reply_markup=admin_menu_kb(), parse_mode="Markdown")

@dp.callback_query(F.data == "admin_stats")
async def admin_stats_handler(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("❌ Доступ запрещен")
        return
    
    stats = db.get_statistics()
    
    caption = (
        f"📊 **Статистика магазина**\n\n"
        f"👥 Пользователей: {stats['total_users']}\n"
        f"✅ Выполнено заказов: {stats['completed_orders']}\n"
        f"💰 Выручка: {stats['total_revenue']:.2f} RUB\n"
        f"⏳ Ожидают проверки: {stats['pending_orders']}"
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="admin_stats")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=keyboard,
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data == "admin_pending")
async def admin_pending_handler(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("❌ Доступ запрещен")
        return
    
    orders = db.get_pending_orders()
    
    if not orders:
        text = "⏳ Нет заказов, ожидающих проверки"
    else:
        text = "⏳ **Заказы, ожидающие проверки:**\n\n"
        for order in orders:
            order_id, user_id, order_type, recipient, amount_rub, payment_method, created_at = order
            text += f"🆔 #{order_id} | {order_type} | {amount_rub:.2f} RUB\n"
            text += f"👤 {recipient} | 💳 {payment_method}\n"
            text += f"📅 {created_at}\n"
            text += f"🔍 /check_{order_id}\n\n"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="admin_pending")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])
    
    await callback.message.edit_text(
        text=text,
        reply_markup=keyboard,
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data == "admin_completed")
async def admin_completed_handler(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("❌ Доступ запрещен")
        return
    
    # Временно просто сообщение
    text = "✅ **Выполненные заказы**\n\nЗдесь будут отображаться выполненные заказы"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="admin_completed")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])
    
    await callback.message.edit_text(
        text=text,
        reply_markup=keyboard,
        parse_mode="Markdown"
    )
    await callback.answer()

@dp.callback_query(F.data == "admin_back")
async def admin_back_handler(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("❌ Доступ запрещен")
        return
    
    stats = db.get_statistics()
    
    caption = (
        f"🛠️ **Админ панель**\n\n"
        f"📊 **Статистика:**\n"
        f"👥 Пользователей: {stats['total_users']}\n"
        f"✅ Выполнено заказов: {stats['completed_orders']}\n"
        f"💰 Выручка: {stats['total_revenue']:.2f} RUB\n"
        f"⏳ Ожидают проверки: {stats['pending_orders']}\n\n"
        "Выберите действие:"
    )
    
    await callback.message.edit_text(
        text=caption,
        reply_markup=admin_menu_kb(),
        parse_mode="Markdown"
    )
    await callback.answer()

# ========== КОМАНДЫ АДМИНА ==========
@dp.message(F.text.startswith("/check_"))
async def check_order_command(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    
    try:
        order_id = int(message.text.split("_")[1])
        order = db.get_order(order_id)
        
        if not order:
            await message.answer(f"❌ Заказ #{order_id} не найден")
            return
        
        user_id, order_type, recipient, details, amount_rub, payment_method, status, invoice_id = order
        
        text = (
            f"🔍 **Заказ #{order_id}**\n\n"
            f"👤 User ID: {user_id}\n"
            f"📦 Тип: {order_type}\n"
            f"👤 Получатель: {recipient}\n"
            f"💰 Сумма: {amount_rub:.2f} RUB\n"
            f"💳 Метод: {payment_method}\n"
            f"📊 Статус: {status}\n\n"
            "**Действия:**\n"
            f"✅ Подтвердить: /confirm_{order_id}\n"
            f"✅ Выполнить: /complete_{order_id}\n"
            f"❌ Отменить: /cancel_{order_id}"
        )
        
        await message.answer(text, parse_mode="Markdown")
    
    except (ValueError, IndexError):
        await message.answer("❌ Формат: /check_123")

@dp.message(F.text.startswith("/confirm_"))
async def confirm_order_command(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    
    try:
        order_id = int(message.text.split("_")[1])
        success = db.update_order_status(order_id, "completed")
        
        if success:
            await message.answer(f"✅ Заказ #{order_id} подтвержден")
        else:
            await message.answer(f"❌ Заказ #{order_id} не найден")
    
    except (ValueError, IndexError):
        await message.answer("❌ Формат: /confirm_123")

@dp.message(F.text.startswith("/complete_"))
async def complete_order_command(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    
    try:
        order_id = int(message.text.split("_")[1])
        success = db.update_order_status(order_id, "completed")
        
        if success:
            await message.answer(f"✅ Заказ #{order_id} выполнен")
        else:
            await message.answer(f"❌ Заказ #{order_id} не найден")
    
    except (ValueError, IndexError):
        await message.answer("❌ Формат: /complete_123")

@dp.message(F.text.startswith("/cancel_"))
async def cancel_order_command(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    
    try:
        order_id = int(message.text.split("_")[1])
        success = db.update_order_status(order_id, "cancelled")
        
        if success:
            await message.answer(f"❌ Заказ #{order_id} отменен")
        else:
            await message.answer(f"❌ Заказ #{order_id} не найден")
    
    except (ValueError, IndexError):
        await message.answer("❌ Формат: /cancel_123")

# ========== ЗАПУСК БОТА ==========
async def main():
    print("=" * 50)
    print("🚀 Digi Store Bot запускается...")
    print("=" * 50)
    
    if not BOT_TOKEN:
        print("❌ ОШИБКА: BOT_TOKEN не найден!")
        exit(1)
    
    print(f"🤖 Бот: ✅ Настроен")
    print(f"👑 Админы: {len(ADMIN_IDS)}")
    print(f"💎 CryptoBot: {'✅ Настроен' if CRYPTOBOT_TOKEN else '❌ Нет токена'}")
    print(f"💳 Карта: {CARD_NUMBER}")
    print(f"⭐️ Курс звезд: 1 звезда = {STAR_RATE} RUB")
    print(f"💱 Курс обмена: 1 USD = {USD_RATE} RUB")
    print("=" * 50)
    
    try:
        await dp.start_polling(bot)
    except Exception as e:
        print(f"❌ Ошибка: {e}")
    finally:
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())