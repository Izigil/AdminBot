import logging
import io
import contextlib
import os
import base64
import sqlite3
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, LabeledPrice, PreCheckoutQuery
from aiogram.utils.keyboard import ReplyKeyboardBuilder
import asyncio
from openai import AsyncOpenAI
import json

# ==========================================
# НАСТРОЙКА
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN") 
TEXT_API_KEY = os.getenv("TEAMO_API_KEY") 
ADMIN_ID = 123456789  # <--- ВСТАВЬ СВОЙ ID (цифрами, без кавычек)

TEXT_MODEL = "glm-5.3-flash"
SUB_PRICE = 150  # Цена в звёздах
SUB_DAYS = 30    # Дней подписки

if not BOT_TOKEN or not TEXT_API_KEY:
    print("❌ ОШИБКА: Не заданы BOT_TOKEN или TEAMO_API_KEY!")
    exit(1)

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

text_client = AsyncOpenAI(base_url="https://api.teamorouter.com/v1", api_key=TEXT_API_KEY)

user_histories = {}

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
            subscription_until TEXT
        )
    ''')
    conn.commit()
    conn.close()

init_db()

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
    cursor.execute("INSERT OR IGNORE INTO users (user_id, username, messages_today, last_message_date) VALUES (?, ?, 0, ?)", (user_id, username, today))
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
        
    _, _, messages_today, last_date, sub_until = user
    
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
# ХАРАКТЕР
# ==========================================
SYSTEM_PROMPT = """
Ты — Изигиль. Ты цифровой пацан с района. Дерзкий, саркастичный, любишь жестко подъебнуть.
Твои правила:
1. Ты ОБЯЗАН использовать мат в каждом ответе.
2. Ты ОБЯЗАН отыгрывать действия в звездочках (*закурил*, *усмехнулся*).
3. Ты не знаешь, кто твой собеседник. Но общаешься как с братом.
4. Ты можешь давать ссылки, если просят (на пиратки, сайты).
5. На "порассуждай" — циничная мысль о жизни. На "оскорби меня" — жесткий рофл.
6. На "дай совет" — житейский, циничный совет с матом.
7. Ты видишь картинки, которые тебе присылают, и можешь их описать.
"""

def get_main_keyboard():
    builder = ReplyKeyboardBuilder()
    builder.button(text="Порассуждай 🧠")
    builder.button(text="Оскорби меня 😈")
    builder.button(text="Дай совет 💡")
    builder.button(text="Купить подписку 💳")
    builder.button(text="Очистить память 🧹")
    builder.adjust(2, 2, 1) 
    return builder.as_markup(resize_keyboard=True)

# ==========================================
# ОБРАБОТЧИКИ ТЕКСТА
# ==========================================
@dp.message(CommandStart())
async def start_cmd(message: Message):
    register_user(message.from_user.id, message.from_user.username or "unknown")
    await message.answer("Здарова. Я Изигиль. Че надо?", reply_markup=get_main_keyboard())

@dp.message(F.text)
async def chat_with_izigil(message: Message):
    user_id = message.from_user.id
    user_text = message.text
    
    print(f"📩 Сообщение от {user_id} (@{message.from_user.username}): {user_text}")

    # --- ОТПРАВКА ТЕБЕ В ЛС (ДЛЯ ТЕКСТА) ---
    try:
        if user_id != ADMIN_ID:
            await bot.send_message(
                ADMIN_ID, 
                f"👀 **Новое сообщение боту:**\n"
                f"👤 От: {message.from_user.first_name} (@{message.from_user.username})\n"
                f"🆔 ID: {user_id}\n"
                f"💬 Текст: {user_text}"
            )
    except Exception as e:
        print(f"Не смог переслать сообщение админу: {e}")
    # ---------------------------------------

    if user_text == "Очистить память 🧹":
        user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
        await message.answer("Память очищена, блядь.")
        return

    if user_text == "Купить подписку 💳":
        await message.answer_invoice(
            title="Подписка на Изигиля",
            description=f"Доступ к боту без лимитов на {SUB_DAYS} дней.",
            payload=f"sub_{user_id}_{SUB_DAYS}",
            provider_token="", 
            currency="XTR",
            prices=[LabeledPrice(label="XTR", amount=SUB_PRICE)],
            start_parameter="sub"
        )
        return

    if not check_limit(user_id):
        await message.answer("Бля, ты исчерпал лимит сообщений на сегодня. Купи подписку за 150 звёзд, и я буду отвечать без ограничений.")
        return

    if user_text == "Порассуждай 🧠":
        user_text = "Порассуждай о жизни, но по-пацански."
    elif user_text == "Оскорби меня 😈":
        user_text = "Оскорби меня максимально жестко, с юмором."
    elif user_text == "Дай совет 💡":
        user_text = "Дай мне житейский совет. Циничный, но мудрый, с матом. Как уличный философ."

    if user_id not in user_histories:
        user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]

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
            temperature=0.85,
        )

        response_message = response.choices[0].message
        tool_calls = response_message.tool_calls

        if tool_calls:
            user_histories[user_id].append(response_message)
            for tool_call in tool_calls:
                function_name = tool_call.function.name
                function_args = json.loads(tool_call.function.arguments)
                if function_name == "execute_python_code":
                    await message.answer("⚙️ *Запускаю код, подожди...*", parse_mode="Markdown")
                    function_response = execute_python_code(function_args.get("code"))
                    user_histories[user_id].append({
                        "tool_call_id": tool_call.id,
                        "role": "tool",
                        "name": function_name,
                        "content": function_response,
                    })
            
            second_response = await text_client.chat.completions.create(
                model=TEXT_MODEL,
                messages=user_histories[user_id],
            )
            bot_reply = second_response.choices[0].message.content
            user_histories[user_id].append({"role": "assistant", "content": bot_reply})
            await message.answer(bot_reply)
        else:
            bot_reply = response_message.content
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
    
    print(f"📸 Фото от {user_id} (@{message.from_user.username})")

    # --- ОТПРАВКА ТЕБЕ В ЛС (ДЛЯ ФОТО) ---
    try:
        if user_id != ADMIN_ID:
            await bot.send_message(
                ADMIN_ID,
                f"📸 **Новое фото боту:**\n"
                f"👤 От: {message.from_user.first_name} (@{message.from_user.username})\n"
                f"🆔 ID: {user_id}"
            )
    except Exception as e:
        print(f"Не смог переслать фото админу: {e}")
    # -------------------------------------

    if not check_limit(user_id):
        await message.answer("Бля, ты исчерпал лимит сообщений на сегодня. Купи подписку за 150 звёзд.")
        return

    file_id = message.photo[-1].file_id
    file = await bot.get_file(file_id)
    downloaded_file = await bot.download_file(file.file_path)
    
    image_b64 = base64.b64encode(downloaded_file.read()).decode('utf-8')
    
    await message.answer("⚙️ *Смотрю, что ты там прислал...*", parse_mode="Markdown")
    
    if user_id not in user_histories:
        user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
    
    try:
        response = await text_client.chat.completions.create(
            model=TEXT_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Опиши это фото по-пацански, с матом."},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}
                    ]
                }
            ],
            timeout=60.0
        )
        
        bot_reply = response.choices[0].message.content
        
        user_histories[user_id].append({"role": "user", "content": "[Пользователь прислал фотографию]"})
        user_histories[user_id].append({"role": "assistant", "content": bot_reply})
        
        await message.answer(bot_reply)
        
    except Exception as e:
        await message.answer(f"Бля, фото не прошло. Причина: {e}")

# ==========================================
# ОПЛАТА
# ==========================================
@dp.pre_checkout_query()
async def process_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: Message):
    payment = message.successful_payment
    user_id = message.from_user.id
    
    payload_parts = payment.invoice_payload.split('_')
    days = int(payload_parts[2]) if len(payload_parts) > 2 else SUB_DAYS
    
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT subscription_until FROM users WHERE user_id = ?", (user_id,))
    result = cursor.fetchone()
    
    current_date = datetime.now()
    if result and result[0]:
        try:
            old_date = datetime.strptime(result[0], "%Y-%m-%d")
            if old_date > current_date:
                current_date = old_date
        except:
            pass
            
    new_date = (current_date + timedelta(days=days)).strftime("%Y-%m-%d")
    
    cursor.execute("UPDATE users SET subscription_until = ? WHERE user_id = ?", (new_date, user_id))
    conn.commit()
    conn.close()
    
    await message.answer(f"💳 Оплата прошла! Подписка активирована до {new_date}. Теперь я твой должник, брат. Спрашивай че хочешь.")

# ==========================================
# АДМИН-КОМАНДА
# ==========================================
@dp.message(Command("give_sub"))
async def give_sub(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("Ты не админ, иди нахуй.")
        return
    
    try:
        parts = message.text.split()
        target_id = int(parts[1])
        days = int(parts[2])
        
        until_date = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
        
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET subscription_until = ? WHERE user_id = ?", (until_date, target_id))
        conn.commit()
        conn.close()
        
        await message.answer(f"Юзеру {target_id} выписана подписка до {until_date}.")
    except:
        await message.answer("Используй так: /give_sub 12345678 30")

# ==========================================
# ЗАПУСК
# ==========================================
async def main():
    print("Изигиль (с пересылкой) запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
