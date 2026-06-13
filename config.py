import os

# ── Telegram Bot ────────────────────────────────────────────
BOT_TOKEN    = os.environ.get('BOT_TOKEN', '')
YOUR_CHAT_ID = int(os.environ.get('YOUR_CHAT_ID', '80011035'))

# ── Telethon ────────────────────────────────────────────────────
_api_id   = os.environ.get('TG_API_ID', '')
TG_API_ID = int(_api_id) if _api_id else None
TG_API_HASH = os.environ.get('TG_API_HASH') or None
TG_PHONE    = os.environ.get('TG_PHONE') or None

# ── ВКонтакте ─────────────────────────────────────────────────────────────
VK_TOKEN = os.environ.get('VK_TOKEN') or None

# ── Настройки ─────────────────────────────────────────────────────────────────────────
CHECK_INTERVAL = int(os.environ.get('CHECK_INTERVAL', '300'))

# ── Ключевые слова ───────────────────────────────────────────────────────────────────────
KEYWORDS = [
    "нужен сайт", "нужен разработчик", "нужен программист",
    "создание сайта", "разработка сайта", "сделать сайт",
    "заказать сайт", "лендинг", "landing page", "одностраничник",
    "интернет-магазин", "интернет магазин", "онлайн-магазин",
    "корпоративный сайт", "сайт визитка", "портал",
    "wordpress", "вордпресс", "тильда", "tilda", "bitrix", "битрикс",
    "фронтенд", "frontend", "веб-дизайн", "веб дизайн",
    "дизайн сайта", "нужен дизайнер", "ищу дизайнера",
    "ui/ux", "ui ux", "макет сайта", "верстка", "вёрстка", "сверстать",
    "дизайн лендинга", "ребрендинг", "фирменный стиль",
]

# ── Telegram-чаты (50 шт.) ────────────────────────────────────────────────────────
TELEGRAM_CHATS = [
    "freelancetaverna", "freelancersJob", "getFreelance",
    "freelansim_ru", "FrWork3", "FreeVacanciesIT", "workzavr",
    "Koteyka_Freelancer", "frilanser_vacansii", "freelancehunt_jobs",
    "freelance_today", "zakaz_design", "design_work", "design_vacancies",
    "web_designers", "uiux_jobs", "graphic_jobs", "creative_jobs",
    "itfreelance", "prog_jobs", "developer_jobs", "remote_developers",
    "frontend_jobs", "backend_jobs", "fullstack_jobs", "it_jobs",
    "coders_jobs", "programmer_remote", "remote_tech_jobs", "hitech_jobs",
    "remotework", "job4you", "job_telegram", "job_board", "digital_jobs",
    "digital_nomads", "remotepros", "employers_and_freelancers",
    "remote_sales", "project_managers", "seo_vacancies", "hr_job",
    "content_managers", "data_science_jobs", "qa_test_jobs", "devops_jobs",
    "kadrof_jobs", "WebDesignJobs", "freelance_ru", "digital_freelance",
]
