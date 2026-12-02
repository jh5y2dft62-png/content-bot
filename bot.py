import asyncio
import os
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

# === НАСТРОЙКИ ===
BOT_TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_ТОКЕН_БОТА")
GROQ_KEY = os.getenv("GROQ_KEY", "ВСТАВЬ_КЛЮЧ_GROQ")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# --- Функция запроса к нейросети Groq ---
async def generate_post(topic: str) -> str:
    headers = {
        "Authorization": f"Bearer {GROQ_KEY}",
        "Content-Type": "application/json"
    }
    prompt = (
        f"Ты — профессиональный SMM-специалист и копирайтер. Твоя задача — писать вовлекающие, продающие и современные посты для Telegram и Instagram.\n\n"
        f"Напиши пост на тему: {topic}.\n\n"
        f"Требования к посту:\n"
        f"1. Цепляющий заголовок с эмодзи.\n"
        f"2. Основной текст (3-4 абзаца, короткие предложения, легко читать).\n"
        f"3. Призыв к действию (CTA) в конце.\n"
        f"4. 10 релевантных хэштегов.\n\n"
        f"Формат ответа: Сначала заголовок, затем текст, затем хэштеги."
    )
    
    data = {
        "model": "llama-3.3-70b-versatile", # Мощная бесплатная модель
        "messages": [{"role": "user", "content": prompt}]
    }

    async with aiohttp.ClientSession() as session:
        async with session.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=data) as resp:
            if resp.status == 200:
                result = await resp.json()
                return result['choices'][0]['message']['content']
            else:
                error_text = await resp.text()
                print(f"Ошибка API: {error_text}")
                return "⚠️ Ой, нейросеть немного устала. Попробуй еще раз через минуту."

# --- Хендлеры ---
@dp.message(CommandStart())
async def start(msg: Message):
    await msg.answer(
        "Привет! Я — твой личный SMM-помощник. 🤖\n\n"
        "Напиши мне тему, и я сгенерирую для тебя готовый пост с хэштегами.\n\n"
        "Например: *Новая коллекция одежды в Великом Новгороде* или *Скидки на кроссовки Nike*.",
        parse_mode="Markdown"
    )

@dp.message(F.text)
async def handle_text(msg: Message, state: FSMContext):
    topic = msg.text
    wait_msg = await msg.answer("⏳ Пишу пост... Это займет около 5-10 секунд.")
    
    post_text = await generate_post(topic)
    
    await wait_msg.delete()
    await msg.answer(post_text, parse_mode="Markdown")

# --- Веб-сервер для Render ---
async def handle(request):
    return web.Response(text="Content Bot is running!")

async def main():
    app = web.Application()
    app.router.add_get("/", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    print(f"Web server started on port {port}")

    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
