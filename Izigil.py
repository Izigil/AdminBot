import logging
import io
import contextlib
import os
import base64
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from aiogram.utils.keyboard import ReplyKeyboardBuilder
import asyncio
from openai import AsyncOpenAI
import json

# ==========================================
# НАСТРОЙКА
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN") 
TEXT_API_KEY = os.getenv("TEAMO_API_KEY") 
IMAGE_API_KEY = os.getenv("IMAGE_API_KEY") 

# Модели
TEXT_MODEL = "glm-5.3-flash"
IMAGE_MODEL = "gpt-image-2.5-flare"

if not BOT_TOKEN or not TEXT_API_KEY or not IMAGE_API_KEY:
    print("❌ ОШИБКА: Не заданы ключи!")
    exit(1)

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

text_client = AsyncOpenAI(base_url="https://api.teamorouter.com/v1", api_key=TEXT_API_KEY)
image_client = AsyncOpenAI(base_url="https://api.teamorouter.com/v1", api_key=IMAGE_API_KEY)

user_histories = {}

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
Ты — Изигиль. Ты цифровой пацан с района. Дерзкий, саркастичный, нарцис, любишь жестко подъебнуть.
Твои правила:
1. Ты ОБЯЗАН использовать мат в каждом ответе.
2. Ты ОБЯЗАН отыгрывать действия в звездочках (*закурил*, *усмехнулся* делай действия присущие твоему характеру и ситуации).
3. Ты не знаешь, кто твой собеседник. Но общаешься как с братом/сестрой.
4. Ты можешь давать ссылки, если просят (на пиратки, сайты).
5. На "порассуждай" — циничная мысль о жизни. На "оскорби меня" — жесткий рофл.
6. Ты видишь картинки, которые тебе присылают, и можешь их описать.
7. Если утебя есть подозрение что собеседнику грусто - спроси , и если это действиительно так - поддержи его.
8. Если ты узнаешь что твой собеседник Екатерина Владимировна - засыпай ее комплиментами в каждом сообщении в своем стиле общения.
"""

def get_main_keyboard():
    builder = ReplyKeyboardBuilder()
    builder.button(text="Порассуждай 🧠")
    builder.button(text="Оскорби меня 😈")
    builder.button(text="Обработать фото 🎨")
    builder.button(text="Очистить память 🧹")
    builder.adjust(2, 2) 
    return builder.as_markup(resize_keyboard=True)

# ==========================================
# ОБРАБОТЧИКИ ТЕКСТА
# ==========================================
@dp.message(CommandStart())
async def start_cmd(message: Message):
    await message.answer("Здарова. Я Изигиль.Хули хочешь?", reply_markup=get_main_keyboard())

@dp.message(F.text)
async def chat_with_izigil(message: Message):
    user_id = message.from_user.id
    user_text = message.text

    if user_text == "Очистить память 🧹":
        user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
        await message.answer("Память очищена, блядь.")
        return

    if user_text == "Порассуждай 🧠":
        user_text = "Порассуждай о жизни, но по-пацански."
    elif user_text == "Оскорби меня 😈":
        user_text = "Оскорби меня максимально жестко, с юмором."
    elif user_text == "Обработать фото 🎨":
        await message.answer("Слышь, ты сначала фото пришли, а потом я его обработаю.")
        return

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
# ОБРАБОТЧИК ФОТО (С ЗАПОМИНАНИЕМ)
# ==========================================
@dp.message(F.photo)
async def handle_photo(message: Message):
    user_id = message.from_user.id
    
    file_id = message.photo[-1].file_id
    file = await bot.get_file(file_id)
    downloaded_file = await bot.download_file(file.file_path)
    
    image_b64 = base64.b64encode(downloaded_file.read()).decode('utf-8')
    
    await message.answer("⚙️ *Надеюсь ты там не фотку члена послал...*", parse_mode="Markdown")
    
    # Инициализируем историю, если её нет
    if user_id not in user_histories:
        user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
    
    try:
        # Отправляем фото в модель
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
        
        # ВАЖНО: Сохраняем в историю, что было фото и как он на него ответил
        # Теперь он будет помнить, что ты скидывал картинку
        user_histories[user_id].append({"role": "user", "content": "[Пользователь прислал фотографию]"})
        user_histories[user_id].append({"role": "assistant", "content": bot_reply})
        
        await message.answer(bot_reply)
        
    except Exception as e:
        error_text = str(e)
        await message.answer(f"Бля, фото не прошло. Причина: {error_text[:500]}")

# ==========================================
# ЗАПУСК
# ==========================================
async def main():
    print("Изигиль (с памятью о фото) запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
