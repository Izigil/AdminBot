import logging
import io
import contextlib
import os
import base64
import sqlite3
import subprocess
import urllib.request
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, LabeledPrice, PreCheckoutQuery, InlineKeyboardMarkup, InlineKeyboardButton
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

# Ссылки на голос Дениса
VOICE_MODEL_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/denis/medium/ru_RU-denis-medium.onnx?download=true"
VOICE_CONFIG_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/denis/medium/ru_RU-denis-medium.onnx.json?download=true"

if not BOT_TOKEN or not TEXT_API_KEY:
    print("❌ ОШИБКА: Не заданы BOT_TOKEN или TEAMO_API_KEY!")
    exit(1)

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

text_client = AsyncOpenAI(base_url="https://api.teamorouter.com/v1", api_key=TEXT_API_KEY)

user_histories = {}
user_states = {} # Для хранения состояний (например, ожидание темы для песни)
voice_mode_users = set() # Сет для юзеров с включенным голосом

# ==========================================
# АВТОЗАГРУЗКА ГОЛОСА ПРИ СТАРТЕ
# ==========================================
def download_voice():
    os.makedirs("voices", exist_ok=True)
    if not os.path.exists("voices/ru_RU-denis-medium.onnx"):
        print("⏳ Скачиваю модель голоса (61 МБ)...")
        urllib.request.urlretrieve(VOICE_MODEL_URL, "voices/ru_RU-denis-medium.onnx")
        urllib.request.urlretrieve(VOICE_CONFIG_URL, "voices/ru_RU-denis-medium.onnx.json")
        print("✅ Голос скачан!")
    else:
        print("✅ Голос уже на месте.")

# ==========================================
# ГЕНЕРАЦИЯ ГОЛОСА (Piper + ffmpeg)
# ==========================================
def generate_voice(text):
    wav_file = "temp_voice.wav"
    ogg_file = "temp_voice.ogg"
    
    # 1. Piper генерирует WAV
    cmd = [
        "piper",
        "--model", "voices/ru_RU-denis-medium.onnx",
        "--output_file", wav_file
    ]
    try:
        process = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        process.communicate(input=text.encode('utf-8'))
    except Exception as e:
        print(f"Ошибка Piper: {e}")
        return None

    # 2. ffmpeg конвертирует в OGG (OPUS)
    cmd_ffmpeg = [
        "ffmpeg", "-y", "-i", wav_file, "-c:a", "libopus", "-b:a", "32k", ogg_file
    ]
    try:
        subprocess.run(cmd_ffmpeg, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    except Exception as e:
        print(f"Ошибка ffmpeg: {e}")
        return None
        
    return ogg_file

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
8. Если тебя просят написать текст песни, сначала СПРОСИ: "О чем текст? Какой стиль и настроение?" и только после ответа пиши.
9. Ты умеешь проводить текстовые квесты. Начни сюжет и давай юзеру выбор (1, 2, 3).
"""

def get_main_keyboard():
    builder = ReplyKeyboardBuilder()
    builder.button(text="Порассуждай 🧠")
    builder.button(text="Оскорби меня 😈")
    builder.button(text="Дай совет 💡")
    builder.button(text="Написать текст 🎵")
    builder.button(text="Квест 🎲")
    builder.button(text="Помощь 🆘")
    builder.button(text="Подкинуть на пивасик 🍺")
    builder.button(text="Голос ВКЛ 🔈" if False else "Голос ВЫКЛ 🔇") # По умолчанию выкл
    builder.button(text="Очистить память 🧹")
    builder.adjust(2, 2, 2, 2, 1) 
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
    register_user(message.from_user.id, message.from_user.username or "unknown")
    await message.answer("Здарова. Я Изигиль. Че надо?", reply_markup=get_main_keyboard())

@dp.message(F.text)
async def chat_with_izigil(message: Message):
    user_id = message.from_user.id
    user_text = message.text
    
    # --- ОТПРАВКА ТЕБЕ В ЛС (ВЫШЕ ПРОВЕРКИ ЛИМИТА) ---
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

    # --- ПРОВЕРКА ЛИМИТА ---
    if not check_limit(user_id):
        await message.answer("Бля, ты исчерпал лимит сообщений на сегодня. Купи подписку за 150 звёзд, и я буду отвечать без ограничений.")
        return 

    if user_text == "Очистить память 🧹":
        user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
        await message.answer("Память очищена, блядь.")
        return
        
    if user_text == "Подкинуть на пивасик 🍺":
        await message.answer("Выбери срок подписки, брат:", reply_markup=get_sub_keyboard())
        return
        
    if user_text == "Помощь 🆘":
        await message.answer("Я Изигиль, цифровой пацан. Могу:\n"
                             "- Порассуждать о жизни\n"
                             "- Оскорбить тебя (если попросишь)\n"
                             "- Дать житейский совет\n"
                             "- Написать текст песни (по твоей теме)\n"
                             "- Провести текстовый квест\n"
                             "- Описать фото\n"
                             "Кнопка 'Подкинуть на пивасик 🍺' снимает лимит на 3, 14 или 30 дней.")
        return

    if user_text == "Голос ВКЛ 🔈" or user_text == "Голос ВЫКЛ 🔇":
        if user_id in voice_mode_users:
            voice_mode_users.remove(user_id)
            await message.answer("Голосовой режим ВЫКЛ. Теперь я только пишу.", reply_markup=get_main_keyboard())
        else:
            voice_mode_users.add(user_id)
            await message.answer("Голосовой режим ВКЛ. Теперь я буду басить.", reply_markup=get_main_keyboard())
        return

    if user_text == "Написать текст 🎵":
        user_states[user_id] = "waiting_for_song_topic"
        await message.answer("О чем текст? Какой стиль и настроение? Напиши мне, и я сочиню.")
        return
        
    if user_text == "Квест 🎲":
        user_states[user_id] = "in_quest"
        user_text = "Начни текстовый квест. Придумай сюжет и дай мне выбор действий (1, 2, 3)."
        
    # Обработка уточнений
    if user_id in user_states and user_states[user_id] == "waiting_for_song_topic":
        user_text = f"Напиши текст песни на тему: {user_text}. Стиль определи сам, по-пацански."
        del user_states[user_id]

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
        bot_reply = response_message.content
        user_histories[user_id].append({"role": "assistant", "content": bot_reply})

        # Проверка на голосовой режим
        if user_id in voice_mode_users:
            voice_file = generate_voice(bot_reply)
            if voice_file:
                await message.answer_voice(types.FSInputFile(voice_file))
                os.remove(voice_file) # Удаляем временный файл
            else:
                await message.answer(bot_reply) # Если голос не удался, шлем текст
        else:
            await message.answer(bot_reply)

    except Exception as e:
        await message.answer(f"Бля, API выдало ошибку: {e}")

# ==========================================
# ОБРАБОТЧИК ФОТО
# ==========================================
@dp.message(F.photo)
async def handle_photo(message: Message):
    user_id = message.from_user.id
    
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
@dp.callback_query(F.data.startswith("sub_"))
async def process_sub_callback(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    days = int(callback.data.split("_")[1])
    
    if days == 3:
        price = 50
    elif days == 14:
        price = 100
    else:
        price = 150
        
    await bot.send_invoice(
        chat_id=user_id,
        title="Подписка на Изигиля",
        description=f"Доступ без лимитов на {days} дней.",
        payload=f"sub_{user_id}_{days}",
        provider_token="", 
        currency="XTR",
        prices=[LabeledPrice(label="XTR", amount=price)],
        start_parameter="sub"
    )
    await callback.answer()

@dp.pre_checkout_query()
async def process_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: Message):
    payment = message.successful_payment
    user_id = message.from_user.id
    
    payload_parts = payment.invoice_payload.split('_')
    days = int(payload_parts[2]) if len(payload_parts) > 2 else 30
