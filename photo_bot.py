import logging
import os
import base64
import httpx
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.types import Message
import asyncio

# ==========================================
# НАСТРОЙКА
# ==========================================
BOT_TOKEN = os.getenv("PHOTO_BOT_TOKEN")  # Токен НОВОГО бота от BotFather
IMAGE_API_KEY = os.getenv("IMAGE_API_KEY") # Твой ключ от TeamoRouter для картинок
IMAGE_MODEL = "gpt-image-2.5-flare"

if not BOT_TOKEN or not IMAGE_API_KEY:
    print("❌ ОШИБКА: Не заданы PHOTO_BOT_TOKEN или IMAGE_API_KEY!")
    exit(1)

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Храним последнее фото и промт пользователя в памяти
user_data = {}

# ==========================================
# ОБРАБОТЧИКИ
# ==========================================
@dp.message(CommandStart())
async def start_cmd(message: Message):
    await message.answer(
        "Здарова. Я бот-фотограф. Скинь мне фото, потом напиши текстом, что с ним сделать (например, 'замени фон на закат')."
    )

@dp.message(F.photo)
async def handle_photo(message: Message):
    user_id = message.from_user.id
    
    # Скачиваем фото
    file_id = message.photo[-1].file_id
    file = await bot.get_file(file_id)
    downloaded_file = await bot.download_file(file.file_path)
    
    # Сохраняем фото в base64
    image_b64 = base64.b64encode(downloaded_file.read()).decode('utf-8')
    
    if user_id not in user_data:
        user_data[user_id] = {}
    
    user_data[user_id]['image'] = image_b64
    await message.answer("Фото получил. Теперь напиши, что с ним сделать (например: 'замени фон на закат').")

@dp.message(F.text)
async def handle_prompt(message: Message):
    user_id = message.from_user.id
    prompt = message.text
    
    if user_id not in user_data or 'image' not in user_data[user_id]:
        await message.answer("Слышь, ты сначала фото скинь, а потом я его обрабатывать буду.")
        return
    
    await message.answer("⚙️ *Обрабатываю, подожди...*", parse_mode="Markdown")
    
    image_b64 = user_data[user_id]['image']
    
    # Формируем запрос к API TeamoRouter для генерации/редактирования
    headers = {
        "Authorization": f"Bearer {IMAGE_API_KEY}",
        "Content-Type": "application/json"
    }
    
    payload = {
        "model": IMAGE_MODEL,
        "prompt": prompt,
        "image": image_b64,  # Передаем картинку как base64
        "n": 1,
        "size": "1024x1024"
    }
    
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            # ВАЖНО: Уточни в доке TeamoRouter, какой именно endpoint 
            # для Image-to-Image. Обычно это /v1/images/generations или /v1/images/edits
            # Здесь я использую стандартный для OpenAI-совместимых API
            response = await client.post(
                "https://api.teamorouter.com/v1/images/generations",
                headers=headers,
                json=payload
            )
            
            if response.status_code == 200:
                data = response.json()
                # Модель вернет ссылку на картинку (или base64)
                image_url = data['data'][0].get('url')
                if image_url:
                    await message.answer_photo(photo=image_url, caption="Держи, брат. Обработал.")
                else:
                    await message.answer("Бля, модель вернула пустоту. Проверь API.")
            else:
                await message.answer(f"Бля, ошибка API: {response.status_code}. {response.text[:300]}")
                
    except Exception as e:
        await message.answer(f"Бля, ошибка запроса: {e}")

async def main():
    print("Бот-фотограф запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
