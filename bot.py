import asyncio
import os
import json
import aiohttp
from datetime import datetime, timedelta
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, PreCheckoutQuery, LabeledPrice
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

# === НАСТРОЙКИ ===
BOT_TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_ТОКЕН_БОТА")
GROQ_KEY = os.getenv("GROQ_KEY", "ВСТАВЬ_КЛЮЧ_GROQ")
STORAGE_FILE = "users.json"
PRICE_STARS = 100  # Цена подписки в Telegram Stars

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# --- База данных (сохраняем в файл) ---
def load_users():
    if os.path.exists(STORAGE_FILE):
        with open(STORAGE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_users(users):
    with open(STORAGE_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, ensure_ascii=False, indent=2)

users = load_users()

def get_user(uid: int):
    uid = str(uid)
    if uid not in users:
        users[uid] = {
            "free_gens": 3, # 3 бесплатные генерации
            "sub_until": None # Дата окончания подписки
        }
        save_users(users)
    return users[uid]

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
        "model": "openai/gpt-oss-120b",
        "messages": [{"role": "user", "content": prompt}]
    }

    async with aiohttp.ClientSession() as session:
        async with session.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=data) as resp:
            if resp.status == 200:
                result = await resp.json()
                return result['choices'][0]['message']['content']
            else:
                return "⚠️ Ошибка нейросети. Попробуйте позже."

# --- Проверка подписки ---
def check_limit(uid: int):
    user = get_user(uid)
    
    # Если есть активная подписка
    if user["sub_until"]:
        sub_date = datetime.fromisoformat(user["sub_until"])
        if datetime.now() < sub_date:
            return True, "Подписка активна"
        else:
            user["sub_until"] = None
            save_users(users)

    # Если бесплатные попытки не кончились
    if user["free_gens"] > 0:
        user["free_gens"] -= 1
        save_users(users)
        return True, f"Осталось бесплатных постов: {user['free_gens']}"

    return False, "Лимит исчерпан"

# --- Клавиатуры ---
def buy_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"💳 Купить безлимит на 30 дней ({PRICE_STARS} Stars)", callback_data="buy_sub")]
    ])

# --- Хендлеры ---
@dp.message(CommandStart())
async def start(msg: Message):
    get_user(msg.from_user.id)
    await msg.answer(
        "Привет! Я — твой личный SMM-помощник. 🤖\n\n"
        "Напиши мне тему, и я сгенерирую для тебя готовый пост с хэштегами.\n"
        "Тебе доступно **3 бесплатных генерации**. Для безлимита купи подписку.\n\n"
        "Например: *Новая коллекция одежды* или *Скидки на кроссовки Nike*.",
        parse_mode="Markdown"
    )

@dp.message(F.text)
async def handle_text(msg: Message, state: FSMContext):
    uid = msg.from_user.id
    allowed, reason = check_limit(uid)
    
    if not allowed:
        await msg.answer(
            "😔 Твои бесплатные попытки закончились.\n\n"
            "Купи безлимитный доступ на 30 дней, чтобы продолжать генерировать крутые посты!",
            reply_markup=buy_kb()
        )
        return

    topic = msg.text
    wait_msg = await msg.answer(f"⏳ Пишу пост... ({reason})")
    post_text = await generate_post(topic)
    await wait_msg.delete()
    await msg.answer(post_text, parse_mode="Markdown")

# --- Оплата Telegram Stars ---
@dp.callback_query(F.data == "buy_sub")
async def send_invoice(call: CallbackQuery):
    await bot.send_invoice(
        chat_id=call.from_user.id,
        title="Безлимит на 30 дней",
        description="Генерация постов без ограничений на 30 дней.",
        payload="sub_30_days",
        provider_token="",  # Для Stars это поле должно быть пустым!
        currency="XTR",     # XTR — это код валюты Telegram Stars
        prices=[LabeledPrice(label="Подписка", amount=PRICE_STARS)],
    )
    await call.answer()

@dp.pre_checkout_query()
async def pre_checkout(pre_checkout_q: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_q.id, ok=True)

@dp.message(F.successful_payment)
async def success_payment(msg: Message):
    uid = msg.from_user.id
    user = get_user(uid)
    
    # Даем подписку на 30 дней
    new_date = datetime.now() + timedelta(days=30)
    user["sub_until"] = new_date.isoformat()
    save_users(users)
    
    await msg.answer(
        f"🎉 Оплата прошла успешно!\nТвой безлимит активирован до {new_date.strftime('%d.%m.%Y')}.\n\n"
        "Просто отправь мне тему, и я напишу пост!"
    )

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

    await bot.delete_webhook(drop_pending_updates=True) # Очистка старых вебхуков
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
