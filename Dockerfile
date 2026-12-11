# Берем базовый образ Python
FROM python:3.11-slim

# Устанавливаем ffmpeg (он нужен для конвертации голоса) и чистим кэш
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*

# Создаем рабочую директорию
WORKDIR /app

# Копируем все файлы из репозитория в контейнер
COPY . .

# Устанавливаем библиотеки из requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Команда запуска твоего бота
CMD ["python", "Izigil.py"]
