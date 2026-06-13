#!/usr/bin/env python3
"""
Leads Bot — автоматический парсер заказов + полное управление через Telegram
"""

import asyncio
import sqlite3
import logging
import hashlib
import re
import json
from datetime import datetime

import aiohttp
import feedparser
from bs4 import BeautifulSoup
from telegram import Bot, Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, ConversationHandler, filters
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler

import config

# ── Logging ──────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler('bot.log', encoding='utf-8'),
    ]
)
log = logging.getLogger(__name__)

# ── ConversationHandler states ────────────────────────────────
WAITING_KEYWORD    = 1
WAITING_INTERVAL   = 2
WAITING_DEL_KW     = 3

# ═══════════════════════════════════════════════════════════════
# DATABASE
# ═══════════════════════════════════════════════════════════════

def db():
    return sqlite3.connect('leads.db')

def init_db():
    with db() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS seen (
            id TEXT PRIMARY KEY, source TEXT,
            title TEXT, url TEXT,
            ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS keywords (
            word TEXT PRIMARY KEY)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS sources (
            name TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1)''')

        # Init default keywords from config
        for kw in config.KEYWORDS:
            conn.execute('INSERT OR IGNORE INTO keywords (word) VALUES (?)', (kw,))

        # Init sources
        for src in ['FL.ru', 'Kwork', 'ВКонтакте', 'Telegram']:
            conn.execute('INSERT OR IGNORE INTO sources (name, enabled) VALUES (?,1)', (src,))

        # Init settings
        defaults = {
            'interval': str(config.CHECK_INTERVAL),
            'paused': '0',
            'min_budget': '0',
        }
        for k, v in defaults.items():
            conn.execute('INSERT OR IGNORE INTO settings (key,value) VALUES (?,?)', (k, v))

    log.info("Database ready")

def get_setting(key: str, default=None):
    with db() as conn:
        row = conn.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return row[0] if row else default

def set_setting(key: str, value: str):
    with db() as conn:
        conn.execute('INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)', (key, value))

def get_keywords() -> list:
    with db() as conn:
        return [r[0] for r in conn.execute('SELECT word FROM keywords ORDER BY word').fetchall()]

def add_keyword(word: str):
    with db() as conn:
        conn.execute('INSERT OR IGNORE INTO keywords (word) VALUES (?)', (word.lower().strip(),))

def del_keyword(word: str):
    with db() as conn:
        conn.execute('DELETE FROM keywords WHERE word=?', (word.lower().strip(),))

def get_sources() -> dict:
    with db() as conn:
        rows = conn.execute('SELECT name, enabled FROM sources').fetchall()
    return {r[0]: bool(r[1]) for r in rows}

def toggle_source(name: str):
    with db() as conn:
        conn.execute('UPDATE sources SET enabled = 1 - enabled WHERE name=?', (name,))

def is_seen(lead_id: str) -> bool:
    with db() as conn:
        return conn.execute('SELECT 1 FROM seen WHERE id=?', (lead_id,)).fetchone() is not None

def mark_seen(lead_id: str, source: str, title: str = '', url: str = ''):
    try:
        with db() as conn:
            conn.execute('INSERT INTO seen (id,source,title,url) VALUES (?,?,?,?)',
                         (lead_id, source, title[:200], url))
    except sqlite3.IntegrityError:
        pass

def get_stats() -> dict:
    with db() as conn:
        total = conn.execute('SELECT COUNT(*) FROM seen').fetchone()[0]
        by_src = dict(conn.execute('SELECT source, COUNT(*) FROM seen GROUP BY source').fetchall())
        recent = conn.execute(
            'SELECT source, title, url, ts FROM seen ORDER BY ts DESC LIMIT 5'
        ).fetchall()
    return {'total': total, 'by_source': by_src, 'recent': recent}

def clear_seen():
    with db() as conn:
        conn.execute('DELETE FROM seen')

# ═══════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════

def matches(text: str) -> bool:
    if not text:
        return False
    t = text.lower()
    return any(kw.lower() in t for kw in get_keywords())

def lead_id(url: str) -> str:
    return hashlib.md5(url.encode()).hexdigest()

EMOJI = {'FL.ru': '🔵', 'Kwork': '🟣', 'ВКонтакте': '🔷', 'Telegram': '✈️'}

def format_msg(title, body, url, source, budget=None):
    e = EMOJI.get(source, '📌')
    title = (title or '')[:180].strip()
    body  = (body or '').strip()
    if len(body) > 350:
        body = body[:350] + '…'
    msg  = f"{e} <b>{source}</b>\n\n<b>{title}</b>"
    if body and body.lower() != title.lower():
        msg += f"\n\n{body}"
    if budget:
        msg += f"\n\n💰 <b>Бюджет:</b> {budget}"
    msg += f"\n\n🔗 <a href='{url}'>Открыть заказ</a>"
    msg += f"\n<i>⏰ {datetime.now().strftime('%d.%m %H:%M')}</i>"
    return msg

# ═══════════════════════════════════════════════════════════════
# KEYBOARDS
# ═══════════════════════════════════════════════════════════════

def main_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Статистика",        callback_data="stats"),
         InlineKeyboardButton("📋 Последние лиды",    callback_data="recent")],
        [InlineKeyboardButton("📡 Источники",         callback_data="sources"),
         InlineKeyboardButton("🔑 Ключевые слова",    callback_data="keywords")],
        [InlineKeyboardButton("⏱ Интервал проверки", callback_data="interval"),
         InlineKeyboardButton("🔍 Проверить сейчас", callback_data="check_now")],
        [InlineKeyboardButton("⏸ Пауза / ▶️ Старт",  callback_data="toggle_pause"),
         InlineKeyboardButton("🗑 Сбросить историю", callback_data="clear_confirm")],
    ])

def sources_kb():
    srcs = get_sources()
    rows = []
    for name, enabled in srcs.items():
        icon = "✅" if enabled else "❌"
        rows.append([InlineKeyboardButton(f"{icon} {name}", callback_data=f"src_{name}")])
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="back_main")])
    return InlineKeyboardMarkup(rows)

def keywords_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Добавить слово",   callback_data="kw_add"),
         InlineKeyboardButton("➖ Удалить слово",    callback_data="kw_del")],
        [InlineKeyboardButton("📋 Все слова",        callback_data="kw_list")],
        [InlineKeyboardButton("⬅️ Назад",            callback_data="back_main")],
    ])

def confirm_kb(action: str):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Да",  callback_data=f"confirm_{action}"),
         InlineKeyboardButton("❌ Нет", callback_data="back_main")],
    ])

# ═══════════════════════════════════════════════════════════════
# SOURCES
# ═══════════════════════════════════════════════════════════════

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Accept-Language': 'ru-RU,ru;q=0.9',
}

async def parse_fl(session):
    leads, seen_links = [], set()
    for url in ['https://www.fl.ru/rss/all.xml?category=9',
                'https://www.fl.ru/rss/all.xml?category=11']:
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as r:
                xml = await r.text()
            for e in feedparser.parse(xml).entries:
                link  = e.get('link', '')
                title = e.get('title', '')
                desc  = re.sub(r'<[^>]+>', '', e.get('summary', ''))
                if not link or link in seen_links or not matches(title + ' ' + desc):
                    continue
                lid = lead_id(link)
                if is_seen(lid):
                    continue
                seen_links.add(link)
                mark_seen(lid, 'FL.ru', title, link)
                leads.append(dict(title=title, body=desc, url=link, source='FL.ru'))
        except Exception as ex:
            log.warning(f"FL.ru: {ex}")
    return leads

async def parse_kwork(session):
    leads = []
    for url in ['https://kwork.ru/projects?c=41', 'https://kwork.ru/projects?c=18']:
        try:
            async with session.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=20)) as r:
                html = await r.text()
            soup = BeautifulSoup(html, 'lxml')
            for card in soup.select('.wants-card, [class*="wants-card"]'):
                try:
                    a = card.select_one('a[href*="/projects/"]') or card.select_one('a')
                    if not a:
                        continue
                    title  = a.get_text(strip=True)
                    href   = a.get('href', '')
                    if not href.startswith('http'):
                        href = 'https://kwork.ru' + href
                    desc   = (card.select_one('[class*="description"]') or
                               card.select_one('[class*="text"]'))
                    desc   = desc.get_text(strip=True) if desc else ''
                    budget = card.select_one('[class*="price"]')
                    budget = budget.get_text(strip=True) if budget else None
                    if not matches(title + ' ' + desc):
                        continue
                    lid = lead_id(href)
                    if is_seen(lid):
                        continue
                    mark_seen(lid, 'Kwork', title, href)
                    leads.append(dict(title=title, body=desc, url=href,
                                      source='Kwork', budget=budget))
                except Exception:
                    pass
        except Exception as ex:
            log.warning(f"Kwork: {ex}")
    return leads

async def parse_vk(session):
    if not config.VK_TOKEN:
        return []
    leads = []
    for q in ['нужен сайт', 'разработка сайта', 'ищу разработчика',
              'дизайн сайта заказать', 'верстка лендинга']:
        try:
            async with session.get(
                'https://api.vk.com/method/newsfeed.search',
                params={'q': q, 'count': 20, 'access_token': config.VK_TOKEN, 'v': '5.131'},
                timeout=aiohttp.ClientTimeout(total=15)
            ) as r:
                data = await r.json()
            for item in data.get('response', {}).get('items', []):
                text = item.get('text', '')
                if not text or not matches(text):
                    continue
                owner_id = item.get('owner_id') or item.get('from_id')
                post_id  = item.get('id')
                if not owner_id or not post_id:
                    continue
                url = f"https://vk.com/wall{owner_id}_{post_id}"
                lid = lead_id(url)
                if is_seen(lid):
                    continue
                mark_seen(lid, 'ВКонтакте', text[:100], url)
                leads.append(dict(title=text[:100].replace('\n',' '), body=text,
                                  url=url, source='ВКонтакте'))
        except Exception as ex:
            log.warning(f"VK '{q}': {ex}")
    return leads

# ═══════════════════════════════════════════════════════════════
# SEND LEAD
# ═══════════════════════════════════════════════════════════════

async def send_lead(bot: Bot, lead: dict):
    msg = format_msg(lead['title'], lead.get('body',''),
                     lead['url'], lead['source'], lead.get('budget'))
    try:
        await bot.send_message(
            chat_id=config.YOUR_CHAT_ID, text=msg,
            parse_mode='HTML', disable_web_page_preview=True)
    except Exception as ex:
        log.error(f"Send error: {ex}")

# ═══════════════════════════════════════════════════════════════
# SCHEDULER JOB
# ═══════════════════════════════════════════════════════════════

scheduler: AsyncIOScheduler = None

async def check_sources(bot: Bot):
    if get_setting('paused') == '1':
        return
    log.info("⏱ Checking sources…")
    srcs = get_sources()
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(ssl=False)
    ) as session:
        pairs = [
            ('FL.ru',      parse_fl),
            ('Kwork',      parse_kwork),
            ('ВКонтакте',  parse_vk),
        ]
        total = 0
        for name, parser in pairs:
            if not srcs.get(name, True):
                continue
            try:
                leads = await parser(session)
                log.info(f"  {name}: {len(leads)} new")
                for lead in leads:
                    await send_lead(bot, lead)
                    await asyncio.sleep(0.3)
                total += len(leads)
            except Exception as ex:
                log.error(f"  {name} error: {ex}")
    log.info(f"✅ Done — {total} new leads")

def reschedule(bot: Bot, interval: int):
    scheduler.reschedule_job('check', trigger='interval', seconds=interval)
    set_setting('interval', str(interval))

# ═══════════════════════════════════════════════════════════════
# COMMAND HANDLERS
# ═══════════════════════════════════════════════════════════════

MAIN_TEXT = (
    "🤖 <b>Leads Bot — панель управления</b>\n\n"
    "Выбери раздел:"
)

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    paused = get_setting('paused') == '1'
    status = "⏸ На паузе" if paused else "▶️ Работает"
    interval = get_setting('interval', str(config.CHECK_INTERVAL))
    text = (
        f"🤖 <b>Leads Bot — панель управления</b>\n\n"
        f"Статус: <b>{status}</b>\n"
        f"Интервал проверки: <b>{int(interval)//60} мин</b>\n\n"
        "Выбери раздел:"
    )
    await update.message.reply_html(text, reply_markup=main_menu_kb())

async def cmd_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await cmd_start(update, ctx)

# ═══════════════════════════════════════════════════════════════
# CALLBACK HANDLERS
# ═══════════════════════════════════════════════════════════════

async def cb_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q    = update.callback_query
    data = q.data
    await q.answer()

    # ── Главное меню ──────────────────────────────────────────
    if data == 'back_main':
        await q.edit_message_text(MAIN_TEXT, parse_mode='HTML',
                                  reply_markup=main_menu_kb())

    # ── Статистика ────────────────────────────────────────────
    elif data == 'stats':
        s = get_stats()
        paused   = get_setting('paused') == '1'
        interval = int(get_setting('interval', str(config.CHECK_INTERVAL)))
        kws      = get_keywords()
        srcs     = get_sources()

        lines = [f"📊 <b>Статистика</b>\n"]
        lines.append(f"Статус: {'⏸ Пауза' if paused else '▶️ Работает'}")
        lines.append(f"Интервал: {interval//60} мин")
        lines.append(f"Найдено лидов: <b>{s['total']}</b>\n")
        lines.append("<b>По источникам:</b>")
        for src, enabled in srcs.items():
            cnt  = s['by_source'].get(src, 0)
            icon = "✅" if enabled else "❌"
            lines.append(f"{icon} {src}: {cnt}")
        lines.append(f"\n<b>Ключевых слов:</b> {len(kws)}")

        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="back_main")]])
        await q.edit_message_text('\n'.join(lines), parse_mode='HTML', reply_markup=kb)

    # ── Последние лиды ────────────────────────────────────────
    elif data == 'recent':
        s = get_stats()
        if not s['recent']:
            text = "📋 Лидов пока нет. Нажми 🔍 Проверить сейчас."
        else:
            lines = ["📋 <b>Последние 5 лидов:</b>\n"]
            for i, (src, title, url, ts) in enumerate(s['recent'], 1):
                e = EMOJI.get(src, '📌')
                dt = ts[:16] if ts else ''
                lines.append(f"{i}. {e} {src} <i>{dt}</i>")
                lines.append(f"   <a href='{url}'>{(title or 'без названия')[:60]}</a>")
            text = '\n'.join(lines)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="back_main")]])
        await q.edit_message_text(text, parse_mode='HTML',
                                  disable_web_page_preview=True, reply_markup=kb)

    # ── Источники ─────────────────────────────────────────────
    elif data == 'sources':
        await q.edit_message_text(
            "📡 <b>Источники</b>\n\nНажми чтобы включить / выключить:",
            parse_mode='HTML', reply_markup=sources_kb())

    elif data.startswith('src_'):
        name = data[4:]
        toggle_source(name)
        srcs = get_sources()
        icon = "✅" if srcs.get(name) else "❌"
        await q.answer(f"{icon} {name} {'включён' if srcs.get(name) else 'выключен'}")
        await q.edit_message_reply_markup(reply_markup=sources_kb())

    # ── Ключевые слова ────────────────────────────────────────
    elif data == 'keywords':
        await q.edit_message_text(
            "🔑 <b>Ключевые слова</b>\n\nБот ищет заказы по этим словам:",
            parse_mode='HTML', reply_markup=keywords_kb())

    elif data == 'kw_list':
        kws = get_keywords()
        text = "🔑 <b>Все ключевые слова:</b>\n\n" + '\n'.join(f"• {w}" for w in kws)
        if len(text) > 4000:
            text = text[:4000] + "\n…"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="keywords")]])
        await q.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    elif data == 'kw_add':
        ctx.user_data['state'] = WAITING_KEYWORD
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Отмена", callback_data="keywords")]])
        await q.edit_message_text(
            "✏️ Напиши слово или фразу для добавления:\n\n"
            "Например: <code>нужен верстальщик</code>",
            parse_mode='HTML', reply_markup=kb)

    elif data == 'kw_del':
        ctx.user_data['state'] = WAITING_DEL_KW
        kws = get_keywords()
        text = ("✏️ Напиши слово которое хочешь удалить:\n\n"
                + '\n'.join(f"• {w}" for w in kws[:30]))
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Отмена", callback_data="keywords")]])
        await q.edit_message_text(text, parse_mode='HTML', reply_markup=kb)

    # ── Интервал ──────────────────────────────────────────────
    elif data == 'interval':
        ctx.user_data['state'] = WAITING_INTERVAL
        cur = int(get_setting('interval', str(config.CHECK_INTERVAL))) // 60
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("5 мин",  callback_data="set_interval_300"),
             InlineKeyboardButton("10 мин", callback_data="set_interval_600"),
             InlineKeyboardButton("15 мин", callback_data="set_interval_900")],
            [InlineKeyboardButton("30 мин", callback_data="set_interval_1800"),
             InlineKeyboardButton("1 час",  callback_data="set_interval_3600")],
            [InlineKeyboardButton("⬅️ Назад", callback_data="back_main")],
        ])
        await q.edit_message_text(
            f"⏱ <b>Интервал проверки</b>\n\nСейчас: <b>{cur} мин</b>\n\nВыбери новый интервал:",
            parse_mode='HTML', reply_markup=kb)

    elif data.startswith('set_interval_'):
        secs = int(data.split('_')[-1])
        reschedule(q.get_bot(), secs)
        await q.answer(f"✅ Интервал: {secs//60} мин")
        await q.edit_message_text(MAIN_TEXT, parse_mode='HTML', reply_markup=main_menu_kb())

    # ── Проверить сейчас ──────────────────────────────────────
    elif data == 'check_now':
        await q.edit_message_text("🔍 Проверяю все источники…", parse_mode='HTML')
        await check_sources(q.get_bot())
        s = get_stats()
        await q.edit_message_text(
            f"✅ Готово!\nВсего в базе лидов: {s['total']}",
            parse_mode='HTML', reply_markup=main_menu_kb())

    # ── Пауза/Старт ───────────────────────────────────────────
    elif data == 'toggle_pause':
        paused = get_setting('paused') == '1'
        set_setting('paused', '0' if paused else '1')
        new_state = "▶️ Запущен" if paused else "⏸ На паузе"
        await q.answer(new_state)
        await q.edit_message_text(MAIN_TEXT, parse_mode='HTML', reply_markup=main_menu_kb())

    # ── Сброс истории ─────────────────────────────────────────
    elif data == 'clear_confirm':
        await q.edit_message_text(
            "⚠️ <b>Сбросить историю?</b>\n\n"
            "Бот заново пришлёт все заказы которые уже были.",
            parse_mode='HTML', reply_markup=confirm_kb('clear'))

    elif data == 'confirm_clear':
        clear_seen()
        await q.answer("🗑 История сброшена")
        await q.edit_message_text(MAIN_TEXT, parse_mode='HTML', reply_markup=main_menu_kb())


# ═══════════════════════════════════════════════════════════════
# MESSAGE HANDLER (для ввода ключевых слов и интервала)
# ═══════════════════════════════════════════════════════════════

async def msg_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    state = ctx.user_data.get('state')
    text  = update.message.text.strip()

    if state == WAITING_KEYWORD:
        ctx.user_data['state'] = None
        add_keyword(text)
        await update.message.reply_html(
            f"✅ Слово <b>{text}</b> добавлено!\n\n"
            f"Всего ключевых слов: <b>{len(get_keywords())}</b>",
            reply_markup=main_menu_kb())

    elif state == WAITING_DEL_KW:
        ctx.user_data['state'] = None
        del_keyword(text)
        await update.message.reply_html(
            f"✅ Слово <b>{text}</b> удалено!\n\n"
            f"Осталось ключевых слов: <b>{len(get_keywords())}</b>",
            reply_markup=main_menu_kb())

    else:
        await update.message.reply_html(
            "Используй /menu для управления ботом.", reply_markup=main_menu_kb())

# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════

async def main():
    global scheduler
    init_db()

    app = Application.builder().token(config.BOT_TOKEN).build()

    app.add_handler(CommandHandler('start',  cmd_start))
    app.add_handler(CommandHandler('menu',   cmd_menu))
    app.add_handler(CallbackQueryHandler(cb_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, msg_handler))

    scheduler = AsyncIOScheduler(timezone='Europe/Moscow')
    interval  = int(get_setting('interval', str(config.CHECK_INTERVAL)))
    scheduler.add_job(
        check_sources, trigger='interval', seconds=interval,
        args=[app.bot], id='check', next_run_time=datetime.now())
    scheduler.start()

    log.info(f"🚀 Bot started — interval {interval}s")

    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    try:
        await asyncio.Event().wait()
    finally:
        scheduler.shutdown()
        await app.updater.stop()
        await app.stop()
        await app.shutdown()

if __name__ == '__main__':
    asyncio.run(main())
