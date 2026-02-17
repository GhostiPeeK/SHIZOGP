import asyncio
import logging
import json
import hmac
import hashlib
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
import aiosqlite
from datetime import datetime, timedelta
import os
from dotenv import load_dotenv

load_dotenv()

# ========== КОНФИГ ==========
BOT_TOKEN = os.getenv('BOT_TOKEN', '8498694285:AAG3Ezx7BDGciUIYAAb4UHMtFUmBYvock3w')
ADMIN_IDS = [int(x) for x in os.getenv('ADMIN_IDS', '2091630272').split(',')]
WEBSITE_URL = os.getenv('WEBSITE_URL', 'https://shizogp.com')
VIP_CHAT_LINK = os.getenv('VIP_CHAT_LINK', 'https://t.me/+r3rxYlBjbTYyMDY6')
VIP_PRICE_COINS = 550

# ========== ИНИЦИАЛИЗАЦИЯ ==========
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
logging.basicConfig(level=logging.INFO)

# ========== ФУНКЦИИ БД ==========
async def get_user(user_id):
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            'SELECT * FROM users WHERE user_id = ?',
            (user_id,)
        )
        return await cursor.fetchone()

async def create_user(user_id, username, full_name, referrer_id=None):
    async with aiosqlite.connect('../shizogp.db') as db:
        cursor = await db.execute('SELECT user_id FROM users WHERE user_id = ?', (user_id,))
        if await cursor.fetchone():
            return
        
        await db.execute('''
            INSERT INTO users (user_id, username, full_name, referrer_id, last_visit)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ''', (user_id, username, full_name, referrer_id))
        
        if referrer_id:
            await db.execute('''
                UPDATE users SET balance_coins = balance_coins + 50 
                WHERE user_id = ?
            ''', (referrer_id,))
            
        await db.commit()

async def add_notification(user_id, type, title, message, data=None):
    async with aiosqlite.connect('../shizogp.db') as db:
        await db.execute('''
            INSERT INTO notifications (user_id, type, title, message, data)
            VALUES (?, ?, ?, ?, ?)
        ''', (user_id, type, title, message, json.dumps(data) if data else None))
        await db.commit()

# ========== WEBAPP AUTH ==========
def verify_webapp_data(init_data):
    """Проверка данных от Telegram WebApp"""
    BOT_TOKEN = os.getenv('BOT_TOKEN')
    
    data = {}
    for item in init_data.split('&'):
        key, value = item.split('=')
        data[key] = value
    
    if 'hash' not in data:
        return None
    
    hash_check = data.pop('hash')
    data_check_string = '\n'.join(f"{k}={v}" for k, v in sorted(data.items()))
    
    secret_key = hashlib.sha256(BOT_TOKEN.encode()).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    
    if computed_hash != hash_check:
        return None
    
    user = json.loads(data['user']) if 'user' in data else None
    return user

# ========== КЛАВИАТУРЫ ==========
def get_main_keyboard():
    buttons = [
        [InlineKeyboardButton(
            text="🛒 Открыть магазин", 
            web_app=WebAppInfo(url=f"{WEBSITE_URL}/webapp")
        )],
        [InlineKeyboardButton(text="💸 Продать скин", callback_data="sell_start")],
        [InlineKeyboardButton(text="📦 Мои сделки", callback_data="my_deals")],
        [InlineKeyboardButton(text="👑 VIP чат", url=VIP_CHAT_LINK)],
        [InlineKeyboardButton(text="💰 Баланс", callback_data="balance")],
        [InlineKeyboardButton(text="🤝 Рефералы", callback_data="referral")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# ========== СОСТОЯНИЯ ==========
class SellStates(StatesGroup):
    waiting_for_name = State()
    waiting_for_quality = State()
    waiting_for_price = State()
    waiting_for_link = State()

# ========== ХЕНДЛЕРЫ ==========
@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    user_id = message.from_user.id
    username = message.from_user.username or ""
    full_name = message.from_user.full_name
    
    args = message.text.split()
    referrer_id = None
    if len(args) > 1:
        ref_arg = args[1]
        if ref_arg.startswith("ref_"):
            try:
                referrer_id = int(ref_arg.replace("ref_", ""))
                if referrer_id == user_id:
                    referrer_id = None
            except:
                pass
    
    await create_user(user_id, username, full_name, referrer_id)
    
    text = (
        f"👋 Добро пожаловать в SHIZOGP!\n\n"
        f"🔥 Здесь ты можешь покупать и продавать скины CS2\n"
        f"💎 Плати как хочешь: карта, крипта, баланс\n"
        f"👑 VIP чат для избранных\n\n"
        f"⬇️ Жми кнопку ниже, чтобы открыть магазин прямо в Telegram!"
    )
    
    await message.answer(text, reply_markup=get_main_keyboard())

@dp.message(F.web_app_data)
async def web_app_data_handler(message: Message):
    """Обработка данных от Mini App"""
    user_id = message.from_user.id
    data = json.loads(message.web_app_data.data)
    
    if data['action'] == 'buy':
        listing_id = data['listing_id']
        
        async with aiosqlite.connect('../shizogp.db') as db:
            cursor = await db.execute('''
                SELECT seller_id, price_usd FROM listings 
                WHERE id = ? AND status = 'active'
            ''', (listing_id,))
            listing = await cursor.fetchone()
            
            if listing:
                seller_id, price = listing
                
                await db.execute('''
                    INSERT INTO transactions (listing_id, buyer_id, seller_id, amount_usd, status)
                    VALUES (?, ?, ?, ?, 'pending')
                ''', (listing_id, user_id, seller_id, price))
                
                await db.commit()
                
                # Создаём уведомление для продавца
                await add_notification(
                    seller_id,
                    'new_sale',
                    'Новая покупка!',
                    f'Ваш скин купили за ${price}',
                    {'listing_id': listing_id, 'buyer_id': user_id}
                )
        
        await message.answer("✅ Покупка оформлена! Проверьте уведомления.")
    
    elif data['action'] == 'review':
        transaction_id = data['transaction_id']
        rating = data['rating']
        comment = data['comment']
        
        async with aiosqlite.connect('../shizogp.db') as db:
            cursor = await db.execute('''
                SELECT seller_id, buyer_id FROM transactions WHERE id = ?
            ''', (transaction_id,))
            tx = await cursor.fetchone()
            
            if tx:
                seller_id, buyer_id = tx
                
                await db.execute('''
                    INSERT INTO reviews (from_user_id, to_user_id, transaction_id, rating, comment)
                    VALUES (?, ?, ?, ?, ?)
                ''', (user_id, seller_id if user_id == buyer_id else buyer_id, 
                      transaction_id, rating, comment))
                
                # Обновляем рейтинг
                cursor = await db.execute('''
                    SELECT AVG(rating) FROM reviews WHERE to_user_id = ?
                ''', (seller_id if user_id == buyer_id else buyer_id,))
                avg_rating = (await cursor.fetchone())[0]
                
                cursor = await db.execute('''
                    SELECT COUNT(*) FROM reviews WHERE to_user_id = ?
                ''', (seller_id if user_id == buyer_id else buyer_id,))
                rating_count = (await cursor.fetchone())[0]
                
                await db.execute('''
                    UPDATE users SET rating = ?, rating_count = ?
                    WHERE user_id = ?
                ''', (avg_rating, rating_count, 
                      seller_id if user_id == buyer_id else buyer_id))
                
                await db.commit()
        
        await message.answer("✅ Спасибо за отзыв!")

@dp.callback_query(F.data == "balance")
async def show_balance(callback: CallbackQuery):
    user = await get_user(callback.from_user.id)
    
    if not user:
        await callback.message.edit_text("Пользователь не найден")
        return
    
    text = (
        f"💰 ТВОЙ БАЛАНС\n\n"
        f"Монеты: {user['balance_coins']} 🪙\n"
        f"Крипта: {user['balance_crypto']:.6f} BTC\n\n"
        f"Рейтинг: {user['rating']:.1f} ⭐ ({user['rating_count']} отзывов)\n"
        f"Продаж: {user['total_sales']}\n"
        f"Покупок: {user['total_purchases']}"
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀ Назад", callback_data="main_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)

@dp.callback_query(F.data == "referral")
async def show_referral(callback: CallbackQuery):
    user_id = callback.from_user.id
    bot_info = await bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{user_id}"
    
    async with aiosqlite.connect('../shizogp.db') as db:
        cursor = await db.execute("SELECT COUNT(*) FROM users WHERE referrer_id = ?", (user_id,))
        count = await cursor.fetchone()
        referrals_count = count[0] if count else 0
    
    text = (
        f"🤝 **Реферальная программа**\n\n"
        f"Приглашай друзей и получай **50 монет** за каждого!\n\n"
        f"👥 Твоих рефералов: **{referrals_count}**\n\n"
        f"Твоя ссылка:\n`{ref_link}`"
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀ Назад", callback_data="main_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query(F.data == "sell_start")
async def sell_start(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(SellStates.waiting_for_name)
    await callback.message.edit_text(
        "💸 **Продажа скина**\n\n"
        "Введи название скина (например, AK-47 | Redline):",
        parse_mode="Markdown"
    )

@dp.message(SellStates.waiting_for_name)
async def sell_name(message: Message, state: FSMContext):
    await state.update_data(skin_name=message.text)
    await state.set_state(SellStates.waiting_for_quality)
    await message.answer("📦 Введи качество (Factory New, Minimal Wear и т.д.):")

@dp.message(SellStates.waiting_for_quality)
async def sell_quality(message: Message, state: FSMContext):
    await state.update_data(quality=message.text)
    await state.set_state(SellStates.waiting_for_price)
    await message.answer("💰 Введи цену в USD:")

@dp.message(SellStates.waiting_for_price)
async def sell_price(message: Message, state: FSMContext):
    try:
        price = int(message.text)
        if price <= 0:
            raise ValueError
    except:
        await message.answer("❌ Цена должна быть положительным числом. Попробуй ещё раз:")
        return
    
    await state.update_data(price=price)
    await state.set_state(SellStates.waiting_for_link)
    await message.answer("🔗 Введи ссылку на предмет в Steam:")

@dp.message(SellStates.waiting_for_link)
async def sell_link(message: Message, state: FSMContext):
    link = message.text.strip()
    data = await state.get_data()
    user_id = message.from_user.id
    
    async with aiosqlite.connect('../shizogp.db') as db:
        await db.execute('''
            INSERT INTO listings (seller_id, skin_name, quality, price_usd, steam_link)
            VALUES (?, ?, ?, ?, ?)
        ''', (user_id, data['skin_name'], data['quality'], data['price'], link))
        await db.commit()
        
        cursor = await db.execute("SELECT last_insert_rowid()")
        listing_id = (await cursor.fetchone())[0]
    
    await message.answer(
        f"✅ Объявление #{listing_id} создано!\n\n"
        f"Скин: {data['skin_name']} ({data['quality']})\n"
        f"Цена: ${data['price']}\n\n"
        f"Когда кто-то купит, ты получишь уведомление."
    )
    await state.clear()

@dp.callback_query(F.data == "main_menu")
async def back_to_main(callback: CallbackQuery):
    await callback.answer()
    await callback.message.edit_text("Главное меню:", reply_markup=get_main_keyboard())

# ========== АДМИН ПАНЕЛЬ ==========
@dp.message(Command("admin"))
async def admin_panel(message: Message):
    user_id = message.from_user.id
    if user_id not in ADMIN_IDS:
        await message.answer("⛔ Доступ запрещён")
        return
    
    text = "🔧 **Панель администратора**\n\nВыбери действие:"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton(text="💎 Заявки на вывод", callback_data="admin_withdrawals")],
        [InlineKeyboardButton(text="💰 Пополнить баланс", callback_data="admin_add_balance")],
        [InlineKeyboardButton(text="👑 Выдать VIP", callback_data="admin_give_vip")],
    ])
    
    await message.answer(text, reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query(F.data == "admin_stats")
async def admin_stats(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    async with aiosqlite.connect('../shizogp.db') as db:
        cursor = await db.execute("SELECT COUNT(*) FROM users")
        users_count = (await cursor.fetchone())[0]
        
        cursor = await db.execute("SELECT COUNT(*) FROM listings WHERE status = 'active'")
        listings_count = (await cursor.fetchone())[0]
        
        cursor = await db.execute("SELECT COUNT(*) FROM transactions")
        transactions_count = (await cursor.fetchone())[0]
        
        cursor = await db.execute("SELECT COUNT(*) FROM users WHERE vip_status = 1")
        vip_count = (await cursor.fetchone())[0]
    
    text = (
        f"📊 **Статистика**\n\n"
        f"👥 Пользователей: {users_count}\n"
        f"👑 VIP: {vip_count}\n"
        f"📦 Активных лотов: {listings_count}\n"
        f"💳 Сделок: {transactions_count}"
    )
    
    await callback.message.edit_text(text)

# ========== ЗАПУСК ==========
async def main():
    print("🔥 SHIZOGP Бот запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())