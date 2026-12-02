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
from pollinations import Pollinations

# === НАСТРОЙКИ ===
BOT_TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_ТОКЕН_БОТА")
GROQ_KEY = os.getenv("GROQ_KEY", "ВСТАВЬ_КЛЮЧ_GROQ")
STORAGE_FILE = "users.json"
PRICE_STARS = 100

# Вставьте свой Telegram ID сюда, чтобы у вас был безлимит
ADMIN_ID = 123456789  # <-- ОБЯЗАТЕЛЬНО ЗАМЕНИТЕ НА ВАШ ID (цифры)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
pollinations_client = Pollinations()

# --- База данных ---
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
        users[uid] = {"free_gens": 3, "sub_until": None}
        save_users(users)
    return users[uid]

# --- Улучшение промпта для картинок (через Groq) ---
async def enhance_image_prompt(user_prompt: str) -> str:
    headers = {"Authorization": f"Bearer {GROQ_KEY}", "Content-Type": "application/json"}
    prompt = (
        f"You are a professional prompt engineer for AI image generation. "
        f"Translate the following user request to English and turn it into a highly detailed, descriptive prompt "
        f"for a photorealistic, high-quality image. Add keywords like 'photorealistic, 8k, highly detailed, cinematic lighting' if appropriate. "
        f"Return ONLY the final English prompt, without any introductory text, quotes, or explanations.\n\n"
        f"User request: {user_prompt}"
    )
    data = {"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": prompt}]}
    
    async with aiohttp.ClientSession() as session:
        async with session.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=data) as resp:
            if resp.status == 200:
                result = await resp.json()
                return result['choices'][0]['message']['content'].strip()
            return user_prompt

# --- Генерация текста ---
async def generate_post(topic: str) -> str:
    headers = {"Authorization": f"Bearer {GROQ_KEY}", "Content-Type": "application/json"}
    prompt = (
        f"Ты — профессиональный SMM-специалист. Напиши пост на тему: {topic}.\n"
        f"Требования: 1. Цепляющий заголовок с эмодзи. 2. Текст (3-4 абзаца). 3. Призыв к действию. 4. 10 хэштегов."
    )
    data = {"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": prompt}]}
    async with aiohttp.ClientSession() as session:
        async with session.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=data) as resp:
            if resp.status == 200:
                result = await resp.json()
                return result['choices'][0]['message']['content']
            return "⚠️ Ошибка нейросети."

# --- Генерация картинки ---
async def generate_image(prompt: str) -> str:
    enhanced_prompt = await enhance_image_prompt(prompt)
    image_url = pollinations_client.generate_image(enhanced_prompt, width=1024, height=1024)
    return image_url

# --- Проверка лимита ---
def check_limit(uid: int):
    if uid == ADMIN_ID:
        return True, "Режим создателя (безлимит)"
        
    user = get_user(uid)
    if user["sub_until"]:
        if datetime.now() < datetime.fromisoformat(user["sub_until"]):
            return True, "Подписка активна"
        user["sub_until"] = None
        save_users(users)
    if user["free_gens"] > 0:
        user["free_gens"] -= 1
        save_users(users)
        return True, f"Осталось попыток: {user['free_gens']}"
    return False, "Лимит исчерпан"

# --- Клавиатуры ---
def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✍️ Написать пост", callback_data="mode_text")],
        [InlineKeyboardButton(text="🎨 Сгенерировать картинку", callback_data="mode_image")],
    ])

def back_to_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_main")]
    ])

def buy_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"💳 Купить безлимит ({PRICE_STARS} Stars)", callback_data="buy_sub")]
    ])

# --- Состояния ---
class GenState(StatesGroup):
    waiting_topic = State()
    waiting_image_prompt = State()

# --- Хендлеры ---
@dp.message(CommandStart())
async def start(msg: Message):
    get_user(msg.from_user.id)
    await msg.answer(
        "Привет! Я — твой SMM-помощник. 🤖\n"
        "Я умею писать посты и генерировать картинки.\n"
        "Тебе доступно **3 бесплатные попытки**.",
        reply_markup=main_menu(),
        parse_mode="Markdown"
    )

@dp.callback_query(F.data == "back_main")
async def cb_back_main(call: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        # Пытаемся удалить предыдущее сообщение (будь то фото или текст)
        await call.message.delete()
    except Exception:
        pass 
        
    # Отправляем новое сообщение с меню
    await call.message.answer(
        "Главное меню. Выбери действие:", 
        reply_markup=main_menu()
    )
    await call.answer()

@dp.callback_query(F.data == "mode_text")
async def mode_text(call: CallbackQuery, state: FSMContext):
    await state.set_state(GenState.waiting_topic)
    await call.message.edit_text(
        "Напиши тему для поста (например: «Открытие кофейни»).",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_main")]])
    )
    await call.answer()

@dp.callback_query(F.data == "mode_image")
async def mode_image(call: CallbackQuery, state: FSMContext):
    await state.set_state(GenState.waiting_image_prompt)
    await call.message.edit_text(
        "Опиши картинку (например: «Кружка с надписью батя»).",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_main")]])
    )
    await call.answer()

@dp.message(GenState.waiting_topic)
async def handle_text(msg: Message, state: FSMContext):
    uid = msg.from_user.id
    allowed, reason = check_limit(uid)
    if not allowed:
        await msg.answer("😔 Лимит исчерпан. Купи безлимит!", reply_markup=buy_kb())
        return
    wait_msg = await msg.answer(f"⏳ Пишу пост... ({reason})")
    post_text = await generate_post(msg.text)
    await wait_msg.delete()
    
    await msg.answer(post_text, parse_mode="Markdown", reply_markup=back_to_menu_kb())
    await state.clear()

@dp.message(GenState.waiting_image_prompt)
async def handle_image(msg: Message, state: FSMContext):
    uid = msg.from_user.id
    allowed, reason = check_limit(uid)
    if not allowed:
        await msg.answer("😔 Лимит исчерпан. Купи безлимит!", reply_markup=buy_kb())
        return
    wait_msg = await msg.answer(f"🎨 Улучшаю промпт и рисую... ({reason})")
    image_url = await generate_image(msg.text)
    await wait_msg.delete()
    
    await msg.answer_photo(
        photo=image_url, 
        caption=f"Готово! Промпт: {msg.text}",
        reply_markup=back_to_menu_kb()
    )
    await state.clear()

# --- Оплата ---
@dp.callback_query(F.data == "buy_sub")
async def send_invoice(call: CallbackQuery):
    await bot.send_invoice(
        chat_id=call.from_user.id,
        title="Безлимит на 30 дней",
        description="Генерация постов и картинок без ограничений.",
        payload="sub_30_days",
        provider_token="",
        currency="XTR",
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
    new_date = datetime.now() + timedelta(days=30)
    user["sub_until"] = new_date.isoformat()
    save_users(users)
    await msg.answer(f"🎉 Оплата прошла! Безлимит до {new_date.strftime('%d.%m.%Y')}.", reply_markup=back_to_menu_kb())

# --- Веб-сервер ---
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
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
