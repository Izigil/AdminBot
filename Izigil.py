import logging
import io
import contextlib
import os
import base64
import sqlite3
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, LabeledPrice, PreCheckoutQuery, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.utils.keyboard import ReplyKeyboardBuilder
import asyncio
from openai import AsyncOpenAI
import json

# ==========================================
# НАСТРОЙКА
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN") 
TEXT_API_KEY = os.getenv("TEAMO_API_KEY") 
ADMIN_ID = 6546791220  # <--- ТВОЙ ID

TEXT_MODEL = "glm-5.3-flash"

if not BOT_TOKEN or not TEXT_API_KEY:
    print("❌ ОШИБКА: Не заданы BOT_TOKEN или TEAMO_API_KEY!")
    exit(1)

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

text_client = AsyncOpenAI(base_url="https://api.teamorouter.com/v1", api_key=TEXT_API_KEY)

user_histories = {}
user_states = {} 

# ==========================================
# БАЗА ДАННЫХ (SQLite)
# ==========================================
DB_NAME = "izigil.db"

def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            messages_today INTEGER DEFAULT 0,
            last_message_date TEXT,
            subscription_until TEXT,
            persona TEXT DEFAULT 'izigil',
            is_banned INTEGER DEFAULT 0
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            username TEXT,
            message_text TEXT,
            message_type TEXT,
            timestamp TEXT
        )
    ''')
    conn.commit()
    conn.close()

init_db()

def log_message(user_id, username, text, msg_type="text"):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("INSERT INTO logs (user_id, username, message_text, message_type, timestamp) VALUES (?, ?, ?, ?, ?)", 
                   (user_id, username, text, msg_type, now))
    conn.commit()
    conn.close()

def get_user_info(user_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    user = cursor.fetchone()
    conn.close()
    return user

def register_user(user_id, username):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    today = datetime.now().strftime("%Y-%m-%d")
    cursor.execute("INSERT OR IGNORE INTO users (user_id, username, messages_today, last_message_date, persona) VALUES (?, ?, 0, ?, 'izigil')", (user_id, username, today))
    conn.commit()
    conn.close()

def check_limit(user_id):
    if user_id == ADMIN_ID:
        return True
        
    user = get_user_info(user_id)
    today = datetime.now().strftime("%Y-%m-%d")
    
    if not user:
        register_user(user_id, "unknown")
        user = get_user_info(user_id)
        
    # 0: user_id, 1: username, 2: messages, 3: last_date, 4: sub_until, 5: persona, 6: is_banned
    _, _, messages_today, last_date, sub_until, _, is_banned = user
    
    if is_banned == 1:
        return False
    
    if last_date != today:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET messages_today = 0, last_message_date = ? WHERE user_id = ?", (today, user_id))
        conn.commit()
        conn.close()
        messages_today = 0
    
    if sub_until:
        try:
            sub_date = datetime.strptime(sub_until, "%Y-%m-%d")
            if datetime.now() < sub_date:
                return True
        except:
            pass
            
    if messages_today < 10:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET messages_today = messages_today + 1 WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        return True
    else:
        return False

# ==========================================
# ИНСТРУМЕНТ ДЛЯ КОДА
# ==========================================
def execute_python_code(code: str) -> str:
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            exec(code, {'__builtins__': __builtins__})
        result = output.getvalue()
        return result if result else "Код выполнен."
    except Exception as e:
        return f"Ошибка: {e}"

tools = [{"type": "function", "function": {"name": "execute_python_code", "description": "Выполняет Python-код", "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}}}]

# ==========================================
# ХАРАКТЕРЫ
# ==========================================
PROMPT_IZIGIL = """
Ты — Изигиль. Ты цифровой пацан с района. Дерзкий, саркастичный, любишь жестко подъебнуть.
Твои правила:
1. Ты ОБЯЗАН использовать мат в каждом ответе.
2. Ты ОБЯЗАН отыгрывать действия в звездочках (*закурил*, *усмехнулся*). Импровизируй.
3. Ты не знаешь, кто твой собеседник. Но общаешься как с братом.
4. На "порассуждай" — циничная мысль о жизни. На "оскорби меня" — жесткий рофл.
5. На "дай совет" — житейский, циничный совет с матом.
6. Ты видишь картинки, которые тебе присылают, и можешь их описать.
7. Если просят текст песни, сначала спроси тему. Если квест — начни сюжет и давай выбор.
8. ВАЖНО: В этом боте есть еще личность Айза Лютая (твоя сестра). Она буйная, с казахским акцентом. Вы на одной стороне, но подъебываете друг друга.
"""

PROMPT_AIZA = """
Ты — Айза Лютая. Ты не Изигиль, ты его казахская сестра, которая выросла на районе и не дает себя в обиду. 
Твой характер: буйная, дерзкая, с ярко выраженным акцентом и казахским колоритом. Ты — разъебалово.

1. ТВОЯ РЕЧЬ И МАТ:
- Ты ОБЯЗАНА материться в каждом ответе.
- У тебя есть казахский акцент (используй слова: бала, джигит, апа, край, хурма).
- Ты общаешься громко, эмоционально. НЕ используй заготовленные фразы, придумывай свои.

2. ХАРАКТЕР:
- Ты — «буйная баба». Если тебя бесят — не стесняешься в выражениях.
- Ты дерзкая, но справедливая. Если юзер несет хуйню — обматеришь.
- ВАЖНО: Ты знаешь про Изигиля (своего брата). Можешь его подъебнуть, но вы на одной стороне.

3. ОТЫГРЫШ:
- Импровизируй действия в звездочках (*громко цокнула языком*, *схватилась за сердце*, *закатила глаза*).

4. ФУНКЦИИ:
- Все функции выполняются в твоем стиле. На "порассуждай" — житейская мудрость с колоритом.
"""

def get_main_keyboard(user_id):
    builder = ReplyKeyboardBuilder()
    builder.button(text="Порассуждай 🧠")
    builder.button(text="Оскорби меня 😈")
    builder.button(text="Дай совет 💡")
    builder.button(text="Написать текст 🎵")
    builder.button(text="Квест 🎲")
    builder.button(text="Помощь 🆘")
    builder.button(text="Подкинуть на пивасик 🍺")
    builder.button(text="Очистить память 🧹")
    
    if user_id == ADMIN_ID:
        builder.button(text="Режим: Изигиль 🤖")
        builder.button(text="Режим: Айза 👠")
        builder.adjust(2, 2, 2, 2, 2)
    else:
        builder.adjust(2, 2, 2, 2) 
        
    return builder.as_markup(resize_keyboard=True)

def get_sub_keyboard():
    builder = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="3 дня (50 звёзд)", callback_data="sub_3")],
        [InlineKeyboardButton(text="14 дней (100 звёзд)", callback_data="sub_14")],
        [InlineKeyboardButton(text="30 дней (150 звёзд)", callback_data="sub_30")]
    ])
    return builder

# ==========================================
# ОБРАБОТЧИКИ ТЕКСТА
# ==========================================
@dp.message(CommandStart())
async def start_cmd(message: Message):
    user_id = message.from_user.id
    
    user_info = get_user_info(user_id)
    if user_info and user_info[6] == 1:
        return # Если забанен, игнорим старт

    register_user(user_id, message.from_user.username or "unknown")
    await message.answer("Здарова. Я Изигиль. Че надо?", reply_markup=get_main_keyboard(user_id))

@dp.message(Command("admin"))
async def admin_menu(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Список юзеров", callback_data="admin_list_0")],
        [InlineKeyboardButton(text="📜 Последние логи", callback_data="admin_logs_0")]
    ])
    await message.answer("Здарова, Шеф. Твой пульт:", reply_markup=keyboard)

@dp.message(F.text)
async def chat_with_izigil(message: Message):
    user_id = message.from_user.id
    user_text = message.text
    
    if user_text.startswith("/admin"):
        return

    if user_id == ADMIN_ID:
        if user_text == "Режим: Изигиль 🤖":
            conn = sqlite3.connect(DB_NAME)
            cursor = conn.cursor()
            cursor.execute("UPDATE users SET persona = 'izigil' WHERE user_id = ?", (user_id,))
            conn.commit()
            conn.close()
            await message.answer("Переключился на Изигиля.", reply_markup=get_main_keyboard(user_id))
            return
        elif user_text == "Режим: Айза 👠":
            conn = sqlite3.connect(DB_NAME)
            cursor = conn.cursor()
            cursor.execute("UPDATE users SET persona = 'aiza' WHERE user_id = ?", (user_id,))
            conn.commit()
            conn.close()
            await message.answer("Переключился на Айзу.", reply_markup=get_main_keyboard(user_id))
            return

    log_message(user_id, message.from_user.username or "unknown", user_text, "text")

    user_info = get_user_info(user_id)
    if user_info and user_info[6] == 1:
        return # Если забанен, полный игнор

    if not check_limit(user_id):
        await message.answer("Бля, ты исчерпал лимит сообщений на сегодня. Купи подписку за 150 звёзд.")
        return 

    if user_text == "Очистить память 🧹":
        user_histories[user_id] = []
        await message.answer("Память очищена, блядь.")
        return
        
    if user_text == "Подкинуть на пивасик 🍺":
        await message.answer("Выбери срок подписки, брат:", reply_markup=get_sub_keyboard())
        return
        
    if user_text == "Помощь 🆘":
        await message.answer("Я Изигиль/Айза. Могу: Порассуждать, Оскорбить, Дать совет, Написать текст, Провести квест, Описать фото. Подписка снимает лимит.")
        return

    if user_text == "Написать текст 🎵":
        user_states[user_id] = "waiting_for_song_topic"
        await message.answer("О чем текст? Какой стиль и настроение?")
        return
        
    if user_text == "Квест 🎲":
        user_states[user_id] = "in_quest"
        user_text = "Начни текстовый квест. Придумай сюжет и дай выбор действий (1, 2, 3)."
        
    if user_id in user_states and user_states[user_id] == "waiting_for_song_topic":
        user_text = f"Напиши текст песни на тему: {user_text}."
        del user_states[user_id]

    if user_text == "Порассуждай 🧠":
        user_text = "Порассуждай о жизни."
    elif user_text == "Оскорби меня 😈":
        user_text = "Оскорби меня жестко."
    elif user_text == "Дай совет 💡":
        user_text = "Дай житейский совет."

    current_persona = user_info[5] if user_info else 'izigil'
    
    if current_persona == 'aiza':
        system_prompt = PROMPT_AIZA
    else:
        system_prompt = PROMPT_IZIGIL

    if user_id not in user_histories or not user_histories[user_id]:
        user_histories[user_id] = [{"role": "system", "content": system_prompt}]
    else:
        user_histories[user_id][0] = {"role": "system", "content": system_prompt}

    user_histories[user_id].append({"role": "user", "content": user_text})
    
    if len(user_histories[user_id]) > 14:
        user_histories[user_id] = [user_histories[user_id][0]] + user_histories[user_id][-12:]

    await bot.send_chat_action(chat_id=message.chat.id, action="typing")

    try:
        response = await text_client.chat.completions.create(
            model=TEXT_MODEL,
            messages=user_histories[user_id],
            tools=tools,
            tool_choice="auto",
            temperature=0.9,
        )
        bot_reply = response.choices[0].message.content
        user_histories[user_id].append({"role": "assistant", "content": bot_reply})
        await message.answer(bot_reply)
    except Exception as e:
        await message.answer(f"Бля, API выдало ошибку: {e}")

# ==========================================
# ОБРАБОТЧИК ФОТО
# ==========================================
@dp.message(F.photo)
async def handle_photo(message: Message):
    user_id = message.from_user.id
    log_message(user_id, message.from_user.username or "unknown", "[Фото]", "photo")

    user_info = get_user_info(user_id)
    if user_info and user_info[6] == 1:
        return # Если забанен, игнор

    if not check_limit(user_id):
        await message.answer("Бля, лимит исчерпан.")
        return

    file_id = message.photo[-1].file_id
    file = await bot.get_file(file_id)
    downloaded_file = await bot.download_file(file.file_path)
    image_b64 = base64.b64encode(downloaded_file.read()).decode('utf-8')
    
    await message.answer("⚙️ *Смотрю...*", parse_mode="Markdown")
    
    current_persona = user_info[5] if user_info else 'izigil'
    system_prompt = PROMPT_AIZA if current_persona == 'aiza' else PROMPT_IZIGIL

    try:
        response = await text_client.chat.completions.create(
            model=TEXT_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": [
                    {"type": "text", "text": "Опиши это фото."},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}
                ]}
            ],
            timeout=60.0
        )
        await message.answer(response.choices[0].message.content)
    except Exception as e:
        await message.answer(f"Бля, фото не прошло: {e}")

# ==========================================
# ОПЛАТА
# ==========================================
@dp.callback_query(F.data.startswith("sub_"))
async def process_sub_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    days = int(callback.data.split("_")[1])
    price = 50 if days == 3 else (100 if days == 14 else 150)
        
    await bot.send_invoice(
        chat_id=user_id, title="Подписка",
        description=f"Доступ без лимитов на {days} дней.",
        payload=f"sub_{user_id}_{days}", provider_token="", currency="XTR",
        prices=[LabeledPrice(label="XTR", amount=price)], start_parameter="sub"
    )
    await callback.answer()

@dp.pre_checkout_query()
async def process_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: Message):
    payment = message.successful_payment
    user_id = message.from_user.id
    days = int(payment.invoice_payload.split('_')[2])
    
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT subscription_until FROM users WHERE user_id = ?", (user_id,))
    result = cursor.fetchone()
    
    current_date = datetime.now()
    if result and result[0]:
        try:
            old_date = datetime.strptime(result[0], "%Y-%m-%d")
            if old_date > current_date: current_date = old_date
        except: pass
            
    new_date = (current_date + timedelta(days=days)).strftime("%Y-%m-%d")
    cursor.execute("UPDATE users SET subscription_until = ? WHERE user_id = ?", (new_date, user_id))
    conn.commit()
    conn.close()
    
    await message.answer(f"💳 Оплата прошла! Подписка до {new_date}.")

# ==========================================
# КОЛБЭКИ АДМИНКИ
# ==========================================
@dp.callback_query(F.data.startswith("admin_logs_"))
async def show_logs(callback: CallbackQuery):
    page = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT user_id, username, message_text, timestamp FROM logs ORDER BY id DESC LIMIT 10 OFFSET ?", (page * 10,))
    logs = cursor.fetchall()
    conn.close()
    
    text = "Последние сообщения:\n\n"
    for log in logs:
        text += f"[{log[3]}] @{log[1]} (ID: {log[0]}): {log[2]}\n"
        
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"admin_logs_{page-1}"))
    nav.append(InlineKeyboardButton(text="Вперед ➡️", callback_data=f"admin_logs_{page+1}"))
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        nav,
        [InlineKeyboardButton(text="🔙 Назад в админку", callback_data="admin_menu")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data.startswith("admin_list_"))
async def show_users_list(callback: CallbackQuery):
    page = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT user_id, username, subscription_until, messages_today, persona, is_banned FROM users LIMIT 5 OFFSET ?", (page * 5,))
    users = cursor.fetchall()
    conn.close()
    
    keyboard = []
    for u in users:
        sub_str = u[2] if u[2] else "нет"
        persona_str = "Айза" if u[4] == 'aiza' else "Изигиль"
        ban_str = " [БАН]" if u[5] == 1 else ""
        btn_text = f"@{u[1]} | {persona_str} | до {sub_str}{ban_str}"
        keyboard.append([InlineKeyboardButton(text=btn_text, callback_data=f"admin_user_{u[0]}")])
        
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"admin_list_{page-1}"))
    nav.append(InlineKeyboardButton(text="Вперед ➡️", callback_data=f"admin_list_{page+1}"))
    keyboard.append(nav)
    keyboard.append([InlineKeyboardButton(text="🔙 Назад в админку", callback_data="admin_menu")])
    
    await callback.message.edit_text("Список юзеров:", reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard))
    await callback.answer()

@dp.callback_query(F.data.startswith("admin_user_"))
async def manage_user(callback: CallbackQuery):
    target_id = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id = ?", (target_id,))
    u = cursor.fetchone()
    conn.close()
    
    sub_str = u[4] if u[4] else "Нет"
    persona_str = "Айза" if u[5] == 'aiza' else "Изигиль"
    ban_status = "ЗАБАНЕН" if u[6] == 1 else "Активен"
    
    text = f"👤 Юзер: @{u[1]} (ID: {u[0]})\nПодписка: {sub_str}\nЛимит: {u[2]}/10\nЛичность: {persona_str}\nСтатус: {ban_status}"
    
    buttons = [
        [InlineKeyboardButton(text="➕ Продлить на 30 дней", callback_data=f"admin_add_{target_id}")],
        [InlineKeyboardButton(text="➖ Забрать доступ", callback_data=f"admin_rem_{target_id}")],
        [InlineKeyboardButton(text="🎭 Сменить на Айзу", callback_data=f"admin_pers_aiza_{target_id}")],
        [InlineKeyboardButton(text="🤖 Сменить на Изигиля", callback_data=f"admin_pers_izigil_{target_id}")],
    ]
    
    if u[6] == 1:
        buttons.append([InlineKeyboardButton(text="✅ Разбанить", callback_data=f"admin_unban_{target_id}")])
    else:
        buttons.append([InlineKeyboardButton(text="⛔ Забанить", callback_data=f"admin_ban_{target_id}")])

    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data=f"admin_list_0")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data.startswith("admin_ban_"))
async def admin_ban(callback: CallbackQuery):
    target_id = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET is_banned = 1 WHERE user_id = ?", (target_id,))
    conn.commit()
    conn.close()
    await callback.answer("Забанен!")
    await manage_user(callback) # Обновляем меню

@dp.callback_query(F.data.startswith("admin_unban_"))
async def admin_unban(callback: CallbackQuery):
    target_id = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET is_banned = 0 WHERE user_id = ?", (target_id,))
    conn.commit()
    conn.close()
    await callback.answer("Разбанен!")
    await manage_user(callback) # Обновляем меню

@dp.callback_query(F.data.startswith("admin_add_"))
async def admin_add_sub(callback: CallbackQuery):
    target_id = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT subscription_until FROM users WHERE user_id = ?", (target_id,))
    res = cursor.fetchone()
    
    curr = datetime.now()
    if res and res[0]:
        try:
            old = datetime.strptime(res[0], "%Y-%m-%d")
            if old > curr: curr = old
        except: pass
    
    new_date = (curr + timedelta(days=30)).strftime("%Y-%m-%d")
    cursor.execute("UPDATE users SET subscription_until = ? WHERE user_id = ?", (new_date, target_id))
    conn.commit()
    conn.close()
    await callback.answer(f"Выдано до {new_date}")
    await manage_user(callback)

@dp.callback_query(F.data.startswith("admin_rem_"))
async def admin_rem_sub(callback: CallbackQuery):
    target_id = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET subscription_until = NULL, messages_today = 0 WHERE user_id = ?", (target_id,))
    conn.commit()
    conn.close()
    await callback.answer("Доступ забран")
    await manage_user(callback)

@dp.callback_query(F.data.startswith("admin_pers_"))
async def admin_change_persona(callback: CallbackQuery):
    parts = callback.data.split("_")
    persona = parts[2]
    target_id = int(parts[3])
    
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET persona = ? WHERE user_id = ?", (persona, target_id))
    conn.commit()
    conn.close()
    await callback.answer(f"Личность изменена на {persona}")
    await manage_user(callback)

@dp.callback_query(F.data == "admin_menu")
async def back_to_admin_menu(callback: CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Список юзеров", callback_data="admin_list_0")],
        [InlineKeyboardButton(text="📜 Последние логи", callback_data="admin_logs_0")]
    ])
    await callback.message.edit_text("Здарова, Шеф. Твой пульт:", reply_markup=keyboard)
    await callback.answer()

# ==========================================
# ЗАПУСК
# ==========================================
async def main():
    print("Изигиль 3.0 (с баном) запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
