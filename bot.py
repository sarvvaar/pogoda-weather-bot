import asyncio
import html
import json
import logging
import math
import os
import time as _time
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.error import Forbidden
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


def read_token() -> str:
    """Tokenni BOT_TOKEN muhit o'zgaruvchisidan yoki bot.py yonidagi .env faylidan oladi."""
    token = os.getenv("BOT_TOKEN")
    if token:
        return token.strip()
    env_file = Path(__file__).with_name(".env")
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "BOT_TOKEN" and value.strip():
                return value.strip().strip("\"'")
    raise SystemExit(
        f"Token topilmadi. {env_file} faylini yarating va ichiga yozing:\n"
        "BOT_TOKEN=123456:ABC..."
    )


BOT_TOKEN = read_token()

NOMINATIM_SEARCH = "https://nominatim.openstreetmap.org/search"
NOMINATIM_REVERSE = "https://nominatim.openstreetmap.org/reverse"
GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"  # zaxira qidiruv
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
HEADERS = {"User-Agent": "weather-telegram-bot/1.0"}

TZ = ZoneInfo("Asia/Tashkent")
SUB_HOURS = [5, 6, 7, 8, 9, 10, 20, 21]  # obuna uchun tanlanadigan soatlar
ALERT_HOUR = 19  # ertangi xavfli ob-havo haqida ogohlantirish vaqti
MAX_SUBS = 5  # bitta foydalanuvchi uchun eng ko'p obuna
DATA_DIR = Path(__file__).parent
SUBS_FILE = DATA_DIR / "subs.json"
PLACES_FILE = DATA_DIR / "places.json"

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

WEATHER_CODES = {
    0: "☀️ Ochiq osmon",
    1: "🌤 Asosan ochiq",
    2: "⛅ Qisman bulutli",
    3: "☁️ Bulutli",
    45: "🌫 Tuman",
    48: "🌫 Qirovli tuman",
    51: "🌦 Yengil shivalama",
    53: "🌦 Shivalama",
    55: "🌧 Kuchli shivalama",
    56: "🧊 Muzli shivalama",
    57: "🧊 Kuchli muzli shivalama",
    61: "🌧 Yengil yomg'ir",
    63: "🌧 Yomg'ir",
    65: "🌧 Kuchli yomg'ir",
    66: "🧊 Muzli yomg'ir",
    67: "🧊 Kuchli muzli yomg'ir",
    71: "🌨 Yengil qor",
    73: "🌨 Qor",
    75: "❄️ Kuchli qor",
    77: "🌨 Qor donalari",
    80: "🌦 Jala",
    81: "🌧 Kuchli jala",
    82: "⛈ Juda kuchli jala",
    85: "🌨 Qor jalasi",
    86: "❄️ Kuchli qor jalasi",
    95: "⛈ Momaqaldiroq",
    96: "⛈ Do'l bilan momaqaldiroq",
    99: "⛈ Kuchli do'l bilan momaqaldiroq",
}

WEEKDAYS = ["Du", "Se", "Chor", "Pay", "Ju", "Sha", "Yak"]

# Qidiruvda ko'rsatiladigan joy turlari (daryo, bekat va h.k. emas)
PLACE_TYPES = {
    "city", "town", "village", "hamlet", "suburb", "neighbourhood", "quarter",
    "city_district", "district", "county", "municipality", "state",
}


def t(x: float) -> int:
    return round(x) + 0  # -0 o'rniga 0


def describe(code: int) -> str:
    return WEATHER_CODES.get(code, "🌡 Noma'lum")


# ---------- HTTP ----------

_client: httpx.AsyncClient | None = None
_nominatim_lock = asyncio.Lock()
_nominatim_last = 0.0


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=15, headers=HEADERS)
    return _client


async def nominatim(url: str, params: dict):
    """Nominatim qoidasi: sekundiga 1 tadan ko'p so'rov yubormaslik."""
    global _nominatim_last
    async with _nominatim_lock:
        wait = 1.0 - (_time.monotonic() - _nominatim_last)
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            r = await client().get(url, params=params)
        finally:
            _nominatim_last = _time.monotonic()
    r.raise_for_status()
    return r.json()


def distance_km(a: dict, b: dict) -> float:
    dlat = math.radians(a["lat"] - b["lat"])
    dlon = math.radians(a["lon"] - b["lon"]) * math.cos(math.radians(a["lat"]))
    return 6371 * math.hypot(dlat, dlon)


def join_unique(parts) -> str:
    out, seen = [], set()
    for x in parts:
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return ", ".join(out)


async def search_places(name: str) -> list[dict]:
    try:
        places = await search_nominatim(name)
    except Exception:
        logging.exception("Nominatim qidiruv xatosi, zaxiraga o'tilmoqda")
        places = []
    if not places:
        places = await search_open_meteo(name)
    return places


async def search_nominatim(name: str) -> list[dict]:
    params = {
        "q": name,
        "countrycodes": "uz",
        "format": "jsonv2",
        "addressdetails": 1,
        "limit": 15,
        "accept-language": "uz",
    }
    results = [x for x in await nominatim(NOMINATIM_SEARCH, params)
               if x.get("addresstype") in PLACE_TYPES]
    # Viloyatni faqat boshqa natija bo'lmasa ko'rsatamiz ("Toshkent" -> shahar)
    if any(x["addresstype"] != "state" for x in results):
        results = [x for x in results if x["addresstype"] != "state"]
    places: list[dict] = []
    for x in results:
        a = x.get("address", {})
        p = {
            "label": join_unique([x.get("name"), a.get("city") or a.get("town"), a.get("state")]),
            "lat": float(x["lat"]),
            "lon": float(x["lon"]),
        }
        # bir xil joyning takror natijalarini tashlab yuboramiz
        if any(distance_km(p, q) < 3 for q in places):
            continue
        places.append(p)
        if len(places) == 8:
            break
    return places


async def search_open_meteo(name: str) -> list[dict]:
    params = {"name": name, "count": 8, "language": "en", "countryCode": "UZ"}
    r = await client().get(GEO_URL, params=params)
    r.raise_for_status()
    return [
        {
            "label": join_unique([p.get("name"), p.get("admin2"), p.get("admin1")]),
            "lat": p["latitude"],
            "lon": p["longitude"],
        }
        for p in r.json().get("results", [])
    ]


async def reverse_geocode(lat: float, lon: float) -> str | None:
    """Koordinatadan manzil nomini topadi."""
    params = {"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 14, "accept-language": "uz"}
    a = (await nominatim(NOMINATIM_REVERSE, params)).get("address", {})
    local = a.get("village") or a.get("hamlet") or a.get("neighbourhood") or a.get("suburb")
    district = a.get("city_district") or a.get("district") or a.get("county")
    city = a.get("city") or a.get("town")
    label = join_unique([local, district, city, a.get("state")])
    return ", ".join(label.split(", ")[:3]) or None


async def get_weather(lat: float, lon: float) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_probability_max,wind_gusts_10m_max",
        "wind_speed_unit": "ms",
        "timezone": "Asia/Tashkent",
        "forecast_days": 3,
    }
    r = await client().get(WEATHER_URL, params=params)
    r.raise_for_status()
    return r.json()


async def get_hourly(lat: float, lon: float) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,precipitation_probability,weather_code",
        "forecast_hours": 24,
        "timezone": "Asia/Tashkent",
    }
    r = await client().get(WEATHER_URL, params=params)
    r.raise_for_status()
    return r.json()


# ---------- Formatlash ----------

def day_warnings(daily: dict, i: int) -> list[str]:
    """Kunlik ma'lumotdan xavfli ob-havo ogohlantirishlarini chiqaradi."""
    code = daily["weather_code"][i]
    tmin = daily["temperature_2m_min"][i]
    tmax = daily["temperature_2m_max"][i]
    gust = (daily.get("wind_gusts_10m_max") or [0] * (i + 1))[i] or 0
    out = []
    if gust >= 15:
        out.append(f"💨 Kuchli shamol, {t(gust)} m/s gacha")
    if tmin <= -10:
        out.append(f"🥶 Qattiq sovuq, {t(tmin)}°C gacha")
    if tmax >= 40:
        out.append(f"🥵 Qattiq issiq, {t(tmax)}°C gacha")
    if code in (96, 99):
        out.append("⛈ Do'l bilan momaqaldiroq")
    elif code == 95:
        out.append("⛈ Momaqaldiroq")
    if code in (56, 57, 66, 67):
        out.append("🧊 Muzli yomg'ir, yo'llar sirpanchiq bo'ladi")
    if code in (65, 82):
        out.append("🌧 Kuchli yomg'ir")
    if code in (75, 86):
        out.append("❄️ Kuchli qor")
    if code in (45, 48):
        out.append("🌫 Tuman, yo'lda ehtiyot bo'ling")
    return out


def format_warnings(daily: dict) -> list[str]:
    lines = []
    for i, name in ((0, "Bugun"), (1, "Ertaga")):
        if i < len(daily["time"]):
            for w in day_warnings(daily, i):
                lines.append(f"• {name}: {w}")
    return ["", "⚠️ <b>Ogohlantirish:</b>", *lines] if lines else []


def format_weather(place: str, data: dict, here: bool = False) -> str:
    cur = data["current"]
    daily = data["daily"]
    place = html.escape(place)
    temp = f"<b>{t(cur['temperature_2m'])}°C</b> (his etilishi: {t(cur['apparent_temperature'])}°C)"
    if here:
        head = [
            f"📍 Siz hozir: <b>{place}</b>",
            "",
            f"Siz turgan ushbu joyda hozir harorat {temp}",
            describe(cur["weather_code"]),
        ]
    else:
        head = [
            f"📍 <b>{place}</b>",
            "",
            describe(cur["weather_code"]),
            f"🌡 Harorat: {temp}",
        ]
    lines = head + [
        f"💧 Namlik: {cur['relative_humidity_2m']}%",
        f"💨 Shamol: {cur['wind_speed_10m']:.1f} m/s",
        *format_warnings(daily),
        "",
        "<b>3 kunlik prognoz:</b>",
    ]
    for i, day in enumerate(daily["time"]):
        d = datetime.strptime(day, "%Y-%m-%d")
        lines.append(
            f"{WEEKDAYS[d.weekday()]} {d.strftime('%d.%m')}: "
            f"{t(daily['temperature_2m_min'][i])}…{t(daily['temperature_2m_max'][i])}°C, "
            f"{describe(daily['weather_code'][i])}, "
            f"yog'ingarchilik {daily['precipitation_probability_max'][i] or 0}%"
        )
    return "\n".join(lines)


def format_hourly(place: str, data: dict) -> str:
    h = data["hourly"]
    lines = [f"🕐 <b>{html.escape(place)}</b> — keyingi 24 soat:", ""]
    for i in range(0, len(h["time"]), 2):
        hour = h["time"][i][11:16]
        emoji = describe(h["weather_code"][i]).split()[0]
        lines.append(
            f"<code>{hour}</code>  {emoji} {t(h['temperature_2m'][i]):>3}°C"
            f"   💧{h['precipitation_probability'][i] or 0}%"
        )
    return "\n".join(lines)


# ---------- Saqlash ----------

def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(path)  # yozish paytida bot to'xtasa ham fayl buzilmaydi


def place_key(p: dict) -> str:
    """Joyning qisqa kaliti, tugmalarda ishlatiladi (Telegram limiti 64 bayt)."""
    return f"{p['lat']:.4f},{p['lon']:.4f}"


def remember_place(p: dict) -> str:
    """Joyni faylga yozib qo'yadi, shunda bot qayta ishga tushsa ham tugmalar ishlaydi."""
    key = place_key(p)
    places = load_json(PLACES_FILE)
    if places.get(key, {}).get("label") != p["label"]:
        places[key] = {"label": p["label"], "lat": p["lat"], "lon": p["lon"]}
        save_json(PLACES_FILE, places)
    return key


async def find_place(key: str) -> dict | None:
    place = load_json(PLACES_FILE).get(key)
    if place:
        return place
    try:  # fayl o'chib ketgan bo'lsa, kalitdagi koordinatadan tiklaymiz
        lat, lon = map(float, key.split(","))
    except ValueError:
        return None
    try:
        label = await reverse_geocode(lat, lon)
    except Exception:
        label = None
    return {"label": label or f"{lat:.2f}, {lon:.2f}", "lat": lat, "lon": lon}


def load_subs() -> dict[str, list[dict]]:
    """{chat_id: [{label, lat, lon, hour}, ...]}. Eski formatni ham o'qiydi."""
    subs = load_json(SUBS_FILE)
    for chat_id, value in list(subs.items()):
        if isinstance(value, dict):  # eski versiya: bitta joy, soat 07:00
            subs[chat_id] = [{
                "label": value["label"], "lat": value["lat"], "lon": value["lon"], "hour": 7,
            }]
    return subs


def hh(hour: int) -> str:
    return f"{hour:02d}:00"


# ---------- Telegram ----------

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [[KeyboardButton("📍 Joylashuvni yuborish", request_location=True)]],
    resize_keyboard=True,
)

HELP_TEXT = (
    "Salom! 👋 Men O'zbekiston tumanlari va shaharlari bo'yicha ob-havo botiman.\n\n"
    "Tuman yoki shahar nomini yozing (lotin yoki kirill), masalan:\n"
    "<i>Chirchiq, Qarshi, Urgut, Zomin, Nukus, Buxoro</i>\n\n"
    "Yoki pastdagi <b>📍 Joylashuvni yuborish</b> tugmasini bosing.\n\n"
    "Ob-havo ostidagi tugmalar:\n"
    "🕐 — keyingi 24 soat, soatma-soat\n"
    f"🔔 — har kuni o'zingiz tanlagan soatda prognoz (eng ko'pi {MAX_SUBS} ta joy)\n\n"
    f"⚠️ Obuna bo'lgan joylaringizda ertaga xavfli ob-havo kutilsa, "
    f"kechqurun soat {hh(ALERT_HOUR)} da ogohlantiraman.\n\n"
    "/obuna — obunalarim va ularni bekor qilish"
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT, parse_mode="HTML", reply_markup=MAIN_KEYBOARD)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.message.text.strip()
    try:
        places = await search_places(query)
    except Exception:
        logging.exception("Qidiruv xatosi")
        await update.message.reply_text("Xizmatga ulanib bo'lmadi. Keyinroq urinib ko'ring.")
        return

    if not places:
        await update.message.reply_text(
            "Bunday joy topilmadi 😕 Nomni boshqacha yozib ko'ring yoki joylashuv yuboring."
        )
        return

    if len(places) == 1:
        await send_weather(update.message, places[0])
        return

    keyboard = [
        [InlineKeyboardButton(p["label"], callback_data=f"w:{remember_place(p)}")]
        for p in places
    ]
    await update.message.reply_text(
        "Qaysi birini nazarda tutdingiz?", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def handle_location(update: Update, context: ContextTypes.DEFAULT_TYPE):
    loc = update.message.location
    try:
        label = await reverse_geocode(loc.latitude, loc.longitude)
    except Exception:
        logging.exception("Manzilni aniqlash xatosi")
        label = None
    place = {"label": label or "Sizning joylashuvingiz", "lat": loc.latitude, "lon": loc.longitude}
    await send_weather(update.message, place, here=True)


async def send_weather(message, place: dict, here: bool = False):
    try:
        data = await get_weather(place["lat"], place["lon"])
    except Exception:
        logging.exception("Ob-havo xatosi")
        await message.reply_text("Ob-havo ma'lumotini olib bo'lmadi. Keyinroq urinib ko'ring.")
        return
    key = remember_place(place)  # tugmalar aynan shu joyni o'zida saqlaydi
    buttons = InlineKeyboardMarkup([
        [InlineKeyboardButton("🕐 Soatma-soat", callback_data=f"h:{key}")],
        [InlineKeyboardButton("🔔 Har kuni yuborish", callback_data=f"s:{key}")],
    ])
    await message.reply_text(
        format_weather(place["label"], data, here=here),
        parse_mode="HTML",
        reply_markup=buttons,
    )


async def on_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    place = await find_place(q.data[2:])
    if not place:
        await q.message.reply_text("Qaytadan nom yozing.")
        return
    await send_weather(q.message, place)


async def on_hourly(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    place = await find_place(q.data[2:])
    if not place:
        await q.message.reply_text("Qaytadan nom yozing.")
        return
    try:
        data = await get_hourly(place["lat"], place["lon"])
    except Exception:
        logging.exception("Soatlik prognoz xatosi")
        await q.message.reply_text("Ma'lumotni olib bo'lmadi. Keyinroq urinib ko'ring.")
        return
    await q.message.reply_text(format_hourly(place["label"], data), parse_mode="HTML")


async def on_subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🔔 bosilganda: soatni tanlash tugmalarini ko'rsatadi."""
    q = update.callback_query
    await q.answer()
    key = q.data[2:]
    place = await find_place(key)
    if not place:
        await q.message.reply_text("Ob-havoni qaytadan so'rang.")
        return
    rows, row = [], []
    for h in SUB_HOURS:
        row.append(InlineKeyboardButton(hh(h), callback_data=f"t:{h}:{key}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    await q.message.reply_text(
        f"🔔 <b>{html.escape(place['label'])}</b> ob-havosini har kuni soat nechada yuboray?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def on_time_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    _, hour, key = q.data.split(":", 2)
    hour = int(hour)
    place = await find_place(key)
    if not place or hour not in SUB_HOURS:
        await q.answer("Ob-havoni qaytadan so'rang.", show_alert=True)
        return
    chat_id = str(q.message.chat_id)
    subs = load_subs()
    mine = subs.get(chat_id, [])
    existing = next((s for s in mine if place_key(s) == key), None)
    if existing:
        existing["hour"] = hour
    elif len(mine) >= MAX_SUBS:
        await q.answer(
            f"Eng ko'pi {MAX_SUBS} ta joyga obuna bo'lish mumkin. /obuna orqali birini o'chiring.",
            show_alert=True,
        )
        return
    else:
        mine.append({"label": place["label"], "lat": place["lat"], "lon": place["lon"], "hour": hour})
    subs[chat_id] = mine
    save_json(SUBS_FILE, subs)
    await q.answer("Saqlandi ✅")
    await q.edit_message_text(
        f"🔔 Har kuni soat <b>{hh(hour)}</b> da <b>{html.escape(place['label'])}</b> "
        "ob-havosini yuboraman.\nObunalarim: /obuna",
        parse_mode="HTML",
    )


def subs_view(chat_id: str) -> tuple[str, InlineKeyboardMarkup | None]:
    mine = load_subs().get(chat_id, [])
    if not mine:
        return "Sizda obuna yo'q. Ob-havoni ko'rib, 🔔 tugmasini bosing.", None
    lines = ["🔔 <b>Obunalaringiz:</b>", ""]
    lines += [f"• {hh(s['hour'])} — {html.escape(s['label'])}" for s in mine]
    lines += ["", "Bekor qilish uchun tugmani bosing:"]
    rows = [
        [InlineKeyboardButton(f"❌ {hh(s['hour'])} {s['label']}", callback_data=f"u:{place_key(s)}")]
        for s in mine
    ]
    if len(mine) > 1:
        rows.append([InlineKeyboardButton("🗑 Hammasini bekor qilish", callback_data="u:all")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def show_subscriptions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text, markup = subs_view(str(update.effective_chat.id))
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=markup)


async def on_unsubscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    key = q.data[2:]
    chat_id = str(q.message.chat_id)
    subs = load_subs()
    mine = subs.get(chat_id, [])
    mine = [] if key == "all" else [s for s in mine if place_key(s) != key]
    if mine:
        subs[chat_id] = mine
    else:
        subs.pop(chat_id, None)
    save_json(SUBS_FILE, subs)
    await q.answer("🔕 Bekor qilindi")
    text, markup = subs_view(chat_id)
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=markup)


async def on_old_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Botning eski versiyasidagi tugmalar uchun."""
    await update.callback_query.answer(
        "Bu tugma eskirgan. Joy nomini qaytadan yozing.", show_alert=True
    )


async def send_to_subscribers(context: ContextTypes.DEFAULT_TYPE, make_text):
    """Har bir obuna uchun make_text(sub, data) chaqiradi; None bo'lsa yubormaydi."""
    subs = load_subs()
    blocked = set()
    cache: dict[str, dict] = {}  # bir joy uchun bitta so'rov
    for chat_id, mine in subs.items():
        for sub in mine:
            if chat_id in blocked:
                break
            try:
                key = place_key(sub)
                if key not in cache:
                    cache[key] = await get_weather(sub["lat"], sub["lon"])
                text = make_text(sub, cache[key])
                if text:
                    await context.bot.send_message(chat_id, text, parse_mode="HTML")
                    await asyncio.sleep(0.05)  # Telegram limitidan oshmaslik uchun
            except Forbidden:
                blocked.add(chat_id)  # foydalanuvchi botni bloklagan
            except Exception:
                logging.exception("Obunachiga yuborish xatosi: %s", chat_id)
    if blocked:
        subs = load_subs()
        for chat_id in blocked:
            subs.pop(chat_id, None)
        save_json(SUBS_FILE, subs)


async def daily_job(context: ContextTypes.DEFAULT_TYPE):
    hour = context.job.data
    greeting = "🌅 Xayrli tong!" if hour < 12 else "🌙 Xayrli kech!"

    def make_text(sub, data):
        if sub["hour"] != hour:
            return None
        return f"{greeting}\n\n" + format_weather(sub["label"], data)

    await send_to_subscribers(context, make_text)


async def alert_job(context: ContextTypes.DEFAULT_TYPE):
    """Kechqurun: ertaga xavfli ob-havo kutilsa, obunachilarni ogohlantiradi."""
    def make_text(sub, data):
        warns = day_warnings(data["daily"], 1)
        if not warns:
            return None
        return (
            f"⚠️ <b>Ertaga, {html.escape(sub['label'])}:</b>\n\n"
            + "\n".join(f"• {w}" for w in warns)
        )

    await send_to_subscribers(context, make_text)


async def post_init(app: Application):
    await app.bot.set_my_commands([
        BotCommand("start", "Boshlash va yordam"),
        BotCommand("obuna", "Obunalarim"),
    ])


async def post_shutdown(app: Application):
    if _client is not None:
        await _client.aclose()


KEY = r"-?[\d.]+,-?[\d.]+"


def main():
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler(["start", "help", "yordam"], start))
    app.add_handler(CommandHandler(["obuna", "bekor"], show_subscriptions))
    app.add_handler(CallbackQueryHandler(on_choice, pattern=rf"^w:{KEY}$"))
    app.add_handler(CallbackQueryHandler(on_hourly, pattern=rf"^h:{KEY}$"))
    app.add_handler(CallbackQueryHandler(on_subscribe, pattern=rf"^s:{KEY}$"))
    app.add_handler(CallbackQueryHandler(on_time_chosen, pattern=rf"^t:\d+:{KEY}$"))
    app.add_handler(CallbackQueryHandler(on_unsubscribe, pattern=rf"^u:({KEY}|all)$"))
    app.add_handler(CallbackQueryHandler(on_old_button))
    app.add_handler(MessageHandler(filters.LOCATION, handle_location))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    for h in SUB_HOURS:
        app.job_queue.run_daily(daily_job, time(h, 0, tzinfo=TZ), data=h, name=f"daily-{h}")
    app.job_queue.run_daily(alert_job, time(ALERT_HOUR, 0, tzinfo=TZ), name="alerts")
    app.run_polling()


if __name__ == "__main__":
    main()
