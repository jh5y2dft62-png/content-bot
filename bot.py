import asyncio
import os
import json
import aiohttp
import io
from datetime import datetime, timedelta
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, PreCheckoutQuery, LabeledPrice, BufferedInputFile
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from PIL import Image, ImageDraw, ImageFont

# === НАСТРОЙКИ ===
BOT_TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_ТОКЕН_БОТА")
GROQ_KEY = os.getenv("GROQ_KEY", "ВСТАВЬ_КЛЮЧ_GROQ")
HF_TOKEN = os.getenv("HF_TOKEN", "ВСТАВЬ_КЛЮЧ_HUGGINGFACE")
STORAGE_FILE = "users.json"
PRICE_STARS = 100

# ВАШ TELEGRAM ID (чтобы у вас был безлимит)
ADMIN_ID = 123456789  # <-- ЗАМЕНИТЕ НА ВАШ ID

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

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

# --- Улучшение промпта ---
async def enhance_image_prompt(user_prompt: str) -> str:
    headers = {"Authorization": f"Bearer {GROQ_KEY}", "Content-Type": "application/json"}
    prompt = f"Translate to English, add keywords for a beautiful image (photorealistic, 8k, highly detailed): {user_prompt}. Return ONLY the prompt."
    data = {"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": prompt}]}
    async with aiohttp.ClientSession() as session:
        async with session.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=data) as resp:
            if resp.status == 200:
                result = await resp.json()
                return result['choices'][0]['message']['content'].strip()
            return user_prompt

# --- Наложение текста (Pillow) ---
async def add_text_to_image(image_data: bytes, text: str) -> BufferedInputFile:
    img = Image.open(io.BytesIO(image_data)).convert("RGBA")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 70)
    except IOError:
        font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), text, font=font)
    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]
    
    x = (img.width - text_width) / 2
    y = img.height - text_height - 100 
    
    for adj in range(-3, 4):
        draw.text((x+adj, y), text, font=font, fill="black")
        draw.text((x, y+adj), text, font=font, fill="black")
    draw.text((x, y), text, font=font, fill="white")
    
    output = io.BytesIO()
    img.convert("RGB").save(output, format="JPEG")
    output.seek(0)
    return BufferedInputFile(output.read(), filename="image_with_text.jpg")

# --- Генерация картинки (Hugging Face + Резерв) ---
async def generate_image_hf(prompt: str):
    enhanced = await enhance_image_prompt(prompt)
    API_URL = "https://api-inference.huggingface.co/models/black-forest-labs/FLUX.1-schnell"
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    payload = {"inputs": enhanced}
    
    # Пытаемся получить картинку с Hugging Face (3 попытки)
    for attempt in range(3):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(API_URL, headers=headers, json=payload, timeout=20) as resp:
                    if resp.status == 200:
                        return await resp.read(), None
                    elif resp.status == 503:
                        await asyncio.sleep(3)
                        continue
                    else:
                        break
        except Exception as e:
            print(f"Ошибка HF: {e}")
            break

    # Если Hugging Face не справился, используем Pollinations (как запасной вариант)
    print("Hugging Face недоступен, переключаемся на Pollinations...")
    try:
        poll_url = f"https://image.pollinations.ai/prompt/{enhanced}?width=1024&height=1024&nologo=true"
        async with aiohttp.ClientSession() as session:
            async with session.get(poll_url, timeout=30) as resp:
                if resp.status == 200:
                    return await resp.read(), None
    except Exception as e:
        print(f"Ошибка Pollinations: {e}")

    return None, "Серверы перегружены. Попробуйте позже."

# --- Генерация текста ---
async def generate_content(topic: str, style: str, is_weekly: bool = False) -> str:
    headers = {"Authorization": f"Bearer {GROQ_KEY}", "Content-Type": "application/json"}
    style_desc = {"friendly": "дружелюбный", "business": "деловой", "selling": "продающий", "expert": "экспертный"}
    tone = style_desc.get(style, "нейтральный")

    if is_weekly:
        prompt = f"Составь контент-план на 7 дней для: {topic}. Тон: {tone}. Для каждого дня (Пн-Вс) напиши идею и заголовок."
    else:
        prompt = f"Напиши пост на тему: {topic}. Тон: {tone}. Формат: Заголовок с эмодзи, 3-4 абзаца, призыв к действию, 10 хэштегов."
        
    data = {"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": prompt}]}
    async with aiohttp.ClientSession() as session:
        async with session.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=data) as resp:
            if resp.status == 200:
                result = await resp.json()
                return result['choices'][0]['message']['content']
            return "⚠️ Ошибка нейросети."

# --- Проверка лимита ---
def check_limit(uid: int):
    if uid == ADMIN_ID: return True, "Режим создателя"
    user = get_user(uid)
    if user["sub_until"]:
        if datetime.now() < datetime.fromisoformat(user["sub_until"]):
            return True, "Подписка активна"
    if user["free_gens"] > 0:
        user["free_gens"] -= 1
        save_users(users)
        return True, f"Осталось попыток: {user['free_gens']}"
    return False, "Лимит исчерпан"

# --- Клавиатуры ---
def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✍️ Обычный пост", callback_data="action_post")],
        [InlineKeyboardButton(text="📅 План на неделю", callback_data="action_week")],
        [InlineKeyboardButton(text="🎨 Сгенерировать картинку", callback_data="action_image")],
    ])

def style_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="😊 Дружелюбный", callback_data="style_friendly")],
        [InlineKeyboardButton(text="👔 Деловой", callback_data="style_business")],
        [InlineKeyboardButton(text="🚀 Продающий", callback_data="style_selling")],
        [InlineKeyboardButton(text="🧠 Экспертный", callback_data="style_expert")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_main")],
    ])

def image_options_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🖼 Просто картинка", callback_data="img_just")],
        [InlineKeyboardButton(text="📝 Картинка с текстом", callback_data="img_with_text")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_main")],
    ])

def post_actions_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Опубликовать в канал", callback_data="publish_channel")],
        [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_main")]
    ])

def back_to_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ В главное меню", callback_data="back_main")]])

def buy_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"💳 Купить безлимит ({PRICE_STARS} Stars)", callback_data="buy_sub")]])

# --- Состояния ---
class GenState(StatesGroup):
    waiting_style = State()
    waiting_topic_post = State()
    waiting_topic_week = State()
    waiting_image_prompt = State()
    waiting_image_text = State()
    waiting_channel_id = State()

# --- Хендлеры ---
@dp.message(CommandStart())
async def start(msg: Message):
    get_user(msg.from_user.id)
    await msg.answer(
        "Привет! Я — твой SMM-помощник. 🤖\nТеперь можно генерировать картинки без текста!\nТебе доступно **3 бесплатные попытки**.",
        reply_markup=main_menu(), parse_mode="Markdown"
    )

@dp.callback_query(F.data == "back_main")
async def cb_back_main(call: CallbackQuery, state: FSMContext):
    await state.clear() # Сбрасываем все состояния
    try: await call.message.delete()
    except: pass 
    await call.message.answer("Главное меню:", reply_markup=main_menu())
    await call.answer()

# --- Посты и Планы ---
@dp.callback_query(F.data == "action_post")
async def action_post(call: CallbackQuery, state: FSMContext):
    await state.set_state(GenState.waiting_style)
    await state.update_data(is_weekly=False)
    await call.message.edit_text("Выбери стиль:", reply_markup=style_menu())
    await call.answer()

@dp.callback_query(F.data == "action_week")
async def action_week(call: CallbackQuery, state: FSMContext):
    await state.set_state(GenState.waiting_style)
    await state.update_data(is_weekly=True)
    await call.message.edit_text("Выбери стиль:", reply_markup=style_menu())
    await call.answer()

@dp.callback_query(GenState.waiting_style, F.data.startswith("style_"))
async def set_style(call: CallbackQuery, state: FSMContext):
    await state.update_data(style=call.data.split("_")[1])
    data = await state.get_data()
    if data.get("is_weekly"):
        await state.set_state(GenState.waiting_topic_week)
        await call.message.edit_text("Напиши нишу/тему для плана:")
    else:
        await state.set_state(GenState.waiting_topic_post)
        await call.message.edit_text("Напиши тему для поста:")
    await call.answer()

@dp.message(GenState.waiting_topic_post)
async def handle_post(msg: Message, state: FSMContext):
    allowed, reason = check_limit(msg.from_user.id)
    if not allowed:
        await msg.answer("😔 Лимит исчерпан. Купи безлимит!", reply_markup=buy_kb())
        return
    data = await state.get_data()
    wait_msg = await msg.answer(f"⏳ Пишу... ({reason})")
    text = await generate_content(msg.text, data.get("style", "friendly"))
    await wait_msg.delete()
    await msg.answer(text, parse_mode="Markdown", reply_markup=post_actions_kb())
    await state.clear() # СБРОС

@dp.message(GenState.waiting_topic_week)
async def handle_week(msg: Message, state: FSMContext):
    allowed, reason = check_limit(msg.from_user.id)
    if not allowed:
        await msg.answer("😔 Лимит исчерпан.", reply_markup=buy_kb())
        return
    data = await state.get_data()
    wait_msg = await msg.answer(f"⏳ Составляю план... ({reason})")
    text = await generate_content(msg.text, data.get("style", "friendly"), is_weekly=True)
    await wait_msg.delete()
    await msg.answer(text, parse_mode="Markdown", reply_markup=back_to_menu_kb())
    await state.clear() # СБРОС

# --- Картинки ---
@dp.callback_query(F.data == "action_image")
async def action_image(call: CallbackQuery, state: FSMContext):
    await state.set_state(GenState.waiting_image_prompt)
    await call.message.edit_text("Опиши картинку, которую нужно нарисовать:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_main")]]))
    await call.answer()

@dp.message(GenState.waiting_image_prompt)
async def handle_image_prompt(msg: Message, state: FSMContext):
    await state.update_data(image_prompt=msg.text)
    await msg.answer(
        "Хочешь наложить текст на картинку?", 
        reply_markup=image_options_kb()
    )

@dp.callback_query(F.data == "img_just")
async def img_just(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    prompt = data.get("image_prompt")
    
    allowed, reason = check_limit(call.from_user.id)
    if not allowed:
        await call.message.answer("😔 Лимит исчерпан.", reply_markup=buy_kb())
        await state.clear()
        return
        
    wait_msg = await call.message.answer(f"🎨 Рисую... ({reason})")
    image_bytes, error = await generate_image_hf(prompt)
    
    if image_bytes:
        await wait_msg.delete()
        await call.message.answer_photo(
            photo=BufferedInputFile(image_bytes, filename="img.jpg"), 
            caption="Готово!", 
            reply_markup=back_to_menu_kb()
        )
    else:
        await wait_msg.delete()
        await call.message.answer(f"Не удалось сгенерировать: {error}", reply_markup=back_to_menu_kb())
    
    await state.clear() # СБРОС состояния
    await call.answer()

@dp.callback_query(F.data == "img_with_text")
async def img_with_text(call: CallbackQuery, state: FSMContext):
    await state.set_state(GenState.waiting_image_text)
    await call.message.edit_text("Напиши текст, который нужно наложить на картинку (например: 'СКИДКА 20%'):")
    await call.answer()

@dp.message(GenState.waiting_image_text)
async def handle_image_text(msg: Message, state: FSMContext):
    allowed, reason = check_limit(msg.from_user.id)
    if not allowed:
        await msg.answer("😔 Лимит исчерпан.", reply_markup=buy_kb())
        await state.clear()
        return
    
    data = await state.get_data()
    prompt = data.get("image_prompt")
    
    wait_msg = await msg.answer(f"🎨 Рисую и накладываю текст... ({reason})")
    image_bytes, error = await generate_image_hf(prompt)
    
    if image_bytes:
        try:
            final_photo = await add_text_to_image(image_bytes, msg.text)
            await wait_msg.delete()
            await msg.answer_photo(photo=final_photo, caption="Готово!", reply_markup=back_to_menu_kb())
        except Exception as e:
            await wait_msg.delete()
            await msg.answer(f"Ошибка при наложении текста: {e}", reply_markup=back_to_menu_kb())
    else:
        await wait_msg.delete()
        await msg.answer(f"Не удалось сгенерировать: {error}", reply_markup=back_to_menu_kb())
        
    await state.clear() # СБРОС

# --- Автопостинг ---
@dp.callback_query(F.data == "publish_channel")
async def ask_channel(call: CallbackQuery, state: FSMContext):
    post_text = call.message.text or call.message.caption
    await state.update_data(post_to_publish=post_text)
    await state.set_state(GenState.waiting_channel_id)
    await call.message.answer(
        "Отправь мне юзернейм канала (например: `@my_channel`).\n⚠️ **Бот должен быть админом в канале!**",
        parse_mode="Markdown"
    )
    await call.answer()

@dp.message(GenState.waiting_channel_id)
async def do_publish(msg: Message, state: FSMContext):
    channel_id = msg.text.strip()
    if not channel_id.startswith("@"):
        channel_id = "@" + channel_id
        
    data = await state.get_data()
    post_text = data.get("post_to_publish")
    
    try:
        await bot.send_message(chat_id=channel_id, text=post_text, parse_mode="Markdown")
        await msg.answer("✅ Пост опубликован!", reply_markup=back_to_menu_kb())
    except Exception as e:
        await msg.answer(f"❌ Ошибка. Добавьте бота в админы канала {channel_id}.", reply_markup=back_to_menu_kb())
    await state.clear()

# --- Оплата ---
@dp.callback_query(F.data == "buy_sub")
async def send_invoice(call: CallbackQuery):
    await bot.send_invoice(chat_id=call.from_user.id, title="Безлимит", description="Без ограничений", payload="sub", provider_token="", currency="XTR", prices=[LabeledPrice(label="Подписка", amount=PRICE_STARS)])
    await call.answer()

@dp.pre_checkout_query()
async def pre_checkout(pre_checkout_q: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_q.id, ok=True)

@dp.message(F.successful_payment)
async def success_payment(msg: Message):
    user = get_user(msg.from_user.id)
    user["sub_until"] = (datetime.now() + timedelta(days=30)).isoformat()
    save_users(users)
    await msg.answer("🎉 Оплата прошла! Безлимит активирован.", reply_markup=back_to_menu_kb())

# --- Веб-сервер ---
async def handle(request): return web.Response(text="Bot is running!")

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
