import os
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

KYIV_TZ = ZoneInfo("Europe/Kyiv")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x}
DB_PATH = os.getenv("DB_PATH", "ops.db")

# Типи угод
DEAL_TYPES = {
    "zaliv":   ("Залив", "фікс за заявку"),
    "pereliv": ("Перелив", "фікс за заявку"),
    "reklama": ("Реклама CPM", "фікс за розміщення"),
    "sbor":    ("Збір", "фікс від фонду (ФОП → інвестору)"),
}
PER_ZAYAVKA = ("zaliv", "pereliv")   # угоди, де ціна за заявку і треба лічити заявки

# Способи оплати
METHODS = {
    "trc":   "Крипта TRC-20",
    "bep20": "Крипта BEP-20",
    "fop":   "ФОП (біле)",
}
