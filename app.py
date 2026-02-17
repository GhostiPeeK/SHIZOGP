from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, Depends
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
import aiosqlite
import json
import asyncio
from datetime import datetime, timedelta
import hmac
import hashlib
import os
from dotenv import load_dotenv
import aiohttp
from typing import List

load_dotenv()

app = FastAPI()

# Монтируем статику
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# Конфиг
BOT_TOKEN = os.getenv('BOT_TOKEN')
WEBSITE_URL = os.getenv('WEBSITE_URL', 'https://shizogp.com')
VIP_CHAT_LINK = os.getenv('VIP_CHAT_LINK', 'https://t.me/+r3rxYlBjbTYyMDY6')

# ========== WEBSOCKET МЕНЕДЖЕР ==========
class ConnectionManager:
    def __init__(self):
        self.active_connections: dict[int, List[WebSocket]] = {}
    
    async def connect(self, websocket: WebSocket, user_id: int):
        await websocket.accept()
        if user_id not in self.active_connections:
            self.active_connections[user_id] = []
        self.active_connections[user_id].append(websocket)
    
    def disconnect(self, websocket: WebSocket, user_id: int):
        if user_id in self.active_connections:
            self.active_connections[user_id].remove(websocket)
    
    async def send_notification(self, user_id: int, notification: dict):
        if user_id in self.active_connections:
            for connection in self.active_connections[user_id]:
                try:
                    await connection.send_json(notification)
                except:
                    pass

manager = ConnectionManager()

# ========== API РОУТЫ ==========
@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Главная страница"""
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute('''
            SELECT l.*, u.username as seller_name 
            FROM listings l
            JOIN users u ON l.seller_id = u.user_id
            WHERE l.status = 'active'
            ORDER BY l.created_at DESC
            LIMIT 8
        ''')
        listings = await cursor.fetchall()
    
    return templates.TemplateResponse(
        "index.html", 
        {
            "request": request, 
            "listings": listings,
            "vip_chat_link": VIP_CHAT_LINK
        }
    )

@app.get("/webapp", response_class=HTMLResponse)
async def webapp(request: Request):
    """Telegram Mini App страница"""
    return templates.TemplateResponse("webapp.html", {"request": request})

@app.get("/catalog", response_class=HTMLResponse)
async def catalog(request: Request):
    """Каталог"""
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute('''
            SELECT l.*, u.username as seller_name, u.rating
            FROM listings l
            JOIN users u ON l.seller_id = u.user_id
            WHERE l.status = 'active'
            ORDER BY l.created_at DESC
        ''')
        listings = await cursor.fetchall()
    
    return templates.TemplateResponse(
        "catalog.html", 
        {"request": request, "listings": listings}
    )

@app.get("/item/{listing_id}", response_class=HTMLResponse)
async def item(request: Request, listing_id: int):
    """Страница товара"""
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute('''
            SELECT l.*, u.username as seller_name, u.rating, u.rating_count
            FROM listings l
            JOIN users u ON l.seller_id = u.user_id
            WHERE l.id = ?
        ''', (listing_id,))
        listing = await cursor.fetchone()
        
        if not listing:
            return HTMLResponse("Скин не найден", status_code=404)
        
        # Увеличиваем просмотры
        await db.execute('UPDATE listings SET views = views + 1 WHERE id = ?', (listing_id,))
        
        # Комментарии
        cursor = await db.execute('''
            SELECT c.*, u.username, u.telegram_avatar
            FROM comments c
            JOIN users u ON c.user_id = u.user_id
            WHERE c.listing_id = ?
            ORDER BY c.created_at DESC
        ''', (listing_id,))
        comments = await cursor.fetchall()
        
        await db.commit()
    
    return templates.TemplateResponse(
        "item.html", 
        {"request": request, "listing": listing, "comments": comments}
    )

@app.get("/profile/{user_id}", response_class=HTMLResponse)
async def profile(request: Request, user_id: int):
    """Профиль пользователя"""
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute('SELECT * FROM users WHERE user_id = ?', (user_id,))
        user = await cursor.fetchone()
        
        if not user:
            return HTMLResponse("Пользователь не найден", status_code=404)
        
        # Активные объявления
        cursor = await db.execute('''
            SELECT * FROM listings 
            WHERE seller_id = ? AND status = 'active'
            ORDER BY created_at DESC
        ''', (user_id,))
        listings = await cursor.fetchall()
        
        # Отзывы
        cursor = await db.execute('''
            SELECT r.*, u.username as from_username
            FROM reviews r
            JOIN users u ON r.from_user_id = u.user_id
            WHERE r.to_user_id = ?
            ORDER BY r.created_at DESC
        ''', (user_id,))
        reviews = await cursor.fetchall()
    
    return templates.TemplateResponse(
        "profile.html", 
        {"request": request, "profile_user": user, "listings": listings, "reviews": reviews}
    )

# ========== API ДЛЯ MINI APP ==========
@app.post("/api/webapp/user")
async def webapp_user(data: dict):
    """Получение данных пользователя для Mini App"""
    init_data = data.get('initData')
    
    # Проверяем подпись
    params = {}
    for item in init_data.split('&'):
        key, value = item.split('=')
        params[key] = value
    
    if 'hash' not in params:
        return JSONResponse({'error': 'Invalid data'}, 400)
    
    hash_check = params.pop('hash')
    data_check_string = '\n'.join(f"{k}={v}" for k, v in sorted(params.items()))
    
    secret_key = hashlib.sha256(BOT_TOKEN.encode()).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    
    if computed_hash != hash_check:
        return JSONResponse({'error': 'Invalid signature'}, 400)
    
    user = json.loads(params['user'])
    
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            'SELECT * FROM users WHERE user_id = ?',
            (user['id'],)
        )
        db_user = await cursor.fetchone()
    
    return JSONResponse(dict(db_user) if db_user else user)

@app.post("/api/webapp/action")
async def webapp_action(data: dict):
    """Обработка действий из Mini App"""
    action = data.get('action')
    
    if action == 'buy':
        listing_id = data.get('listing_id')
        user_id = data.get('user_id')
        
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
                
                await db.execute('''
                    UPDATE listings SET status = 'sold' WHERE id = ?
                ''', (listing_id,))
                
                await db.commit()
                
                await manager.send_notification(seller_id, {
                    'type': 'new_sale',
                    'title': 'Новая продажа!',
                    'message': f'Ваш скин купили за ${price}',
                    'data': {'listing_id': listing_id, 'buyer_id': user_id}
                })
        
        return JSONResponse({'success': True})
    
    elif action == 'review':
        transaction_id = data.get('transaction_id')
        rating = data.get('rating')
        comment = data.get('comment')
        user_id = data.get('user_id')
        
        async with aiosqlite.connect('../shizogp.db') as db:
            cursor = await db.execute('''
                SELECT seller_id, buyer_id FROM transactions WHERE id = ?
            ''', (transaction_id,))
            tx = await cursor.fetchone()
            
            if tx:
                seller_id, buyer_id = tx
                to_user = seller_id if user_id == buyer_id else buyer_id
                
                await db.execute('''
                    INSERT INTO reviews (from_user_id, to_user_id, transaction_id, rating, comment)
                    VALUES (?, ?, ?, ?, ?)
                ''', (user_id, to_user, transaction_id, rating, comment))
                
                cursor = await db.execute('''
                    SELECT AVG(rating) FROM reviews WHERE to_user_id = ?
                ''', (to_user,))
                avg_rating = (await cursor.fetchone())[0]
                
                cursor = await db.execute('''
                    SELECT COUNT(*) FROM reviews WHERE to_user_id = ?
                ''', (to_user,))
                rating_count = (await cursor.fetchone())[0]
                
                await db.execute('''
                    UPDATE users SET rating = ?, rating_count = ?
                    WHERE user_id = ?
                ''', (avg_rating, rating_count, to_user))
                
                await db.commit()
                
                await manager.send_notification(to_user, {
                    'type': 'new_review',
                    'title': 'Новый отзыв!',
                    'message': f'Вам поставили {rating}⭐',
                    'data': {'transaction_id': transaction_id}
                })
        
        return JSONResponse({'success': True})
    
    return JSONResponse({'error': 'Unknown action'}, 400)

@app.get("/api/listings")
async def get_listings():
    """Получение списка скинов"""
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute('''
            SELECT l.*, u.username as seller_name, u.rating
            FROM listings l
            JOIN users u ON l.seller_id = u.user_id
            WHERE l.status = 'active'
            ORDER BY l.created_at DESC
            LIMIT 50
        ''')
        listings = await cursor.fetchall()
    
    return JSONResponse([dict(l) for l in listings])

@app.post("/api/user/deals")
async def get_user_deals(data: dict):
    """Получение сделок пользователя"""
    user_id = data.get('userId')
    
    async with aiosqlite.connect('../shizogp.db') as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute('''
            SELECT t.*, l.skin_name, l.quality,
                   u1.username as buyer_name,
                   u2.username as seller_name
            FROM transactions t
            JOIN listings l ON t.listing_id = l.id
            JOIN users u1 ON t.buyer_id = u1.user_id
            JOIN users u2 ON t.seller_id = u2.user_id
            WHERE t.buyer_id = ? OR t.seller_id = ?
            ORDER BY t.created_at DESC
        ''', (user_id, user_id))
        deals = await cursor.fetchall()
    
    return JSONResponse([dict(d) for d in deals])

# ========== WEBSOCKET ==========
@app.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: int):
    await manager.connect(websocket, user_id)
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            
            if message['type'] == 'ping':
                await websocket.send_json({'type': 'pong'})
            
            elif message['type'] == 'mark_read':
                async with aiosqlite.connect('../shizogp.db') as db:
                    await db.execute('''
                        UPDATE notifications SET is_read = 1
                        WHERE id = ? AND user_id = ?
                    ''', (message['notification_id'], user_id))
                    await db.commit()
    
    except WebSocketDisconnect:
        manager.disconnect(websocket, user_id)

# ========== ЗАПУСК ==========
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)