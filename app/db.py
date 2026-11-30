"""База даних ops-бота. Валюта обліку — гривня (UAH).

Баланс контрагента:
  > 0  — він винен ТОБІ (дебіторка)
  < 0  — ти винен ЙОМУ (твоє зобов'язання)

Рух у ledger і його вплив на баланс основного контрагента:
  accrual   +amount   (угода принесла заявки/суму — він винен тобі більше)
  debt      -amount   (ти взяв борг перед ним — закуп тощо)
  pay_in    -amount   (він заплатив тобі — винен менше)
  pay_out   +amount   (ти заплатив йому — винен менше)
  net       -amount   основному (боржнику), +amount другому (кредитору) — взаємозалік
  investor  (окремо, cp_id порожній) — виплата інвестору
"""

import sqlite3
import time
from datetime import datetime, date, timedelta

from app.config import DB_PATH, KYIV_TZ

_conn = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB_PATH)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _init(_conn)
    return _conn


def _init(c: sqlite3.Connection) -> None:
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);

        CREATE TABLE IF NOT EXISTS counterparties(
            id INTEGER PRIMARY KEY,
            name TEXT UNIQUE,
            note TEXT DEFAULT '',
            created TEXT
        );

        CREATE TABLE IF NOT EXISTS deals(
            id INTEGER PRIMARY KEY,
            type TEXT,
            cp_id INTEGER,
            price REAL,
            promised INTEGER,
            delivered INTEGER DEFAULT 0,
            method TEXT,
            due TEXT,
            status TEXT DEFAULT 'active',  -- active / done / paid / canceled
            note TEXT DEFAULT '',
            created TEXT
        );

        CREATE TABLE IF NOT EXISTS ledger(
            id INTEGER PRIMARY KEY,
            ts TEXT,
            kind TEXT,
            cp_id INTEGER,
            cp2_id INTEGER,
            deal_id INTEGER,
            amount REAL,
            method TEXT,
            note TEXT DEFAULT ''
        );
        """
    )
    c.commit()


def now_kyiv() -> datetime:
    return datetime.now(KYIV_TZ)


def _ts() -> str:
    return now_kyiv().isoformat(timespec="seconds")


# ---------- settings ----------

def get_setting(key: str, default=None):
    r = conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(key: str, value) -> None:
    conn().execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn().commit()


def get_float(key: str, default: float) -> float:
    v = get_setting(key)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# значення за замовчуванням по інвестору
def investor_defaults():
    if get_setting("inv_invested") is None:
        set_setting("inv_invested", 51500)      # USDT, вкладено
        set_setting("inv_returned", 11654)      # USDT, вже повернуто
        set_setting("inv_monthly_uah", 150000)  # мінімум на місяць, грн
        set_setting("usd_rate", 42)             # грн за $ (для перерахунку окупності)


# ---------- контрагенти ----------

def cp_get_or_create(name: str) -> int:
    name = name.strip()
    r = conn().execute("SELECT id FROM counterparties WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if r:
        return r["id"]
    cur = conn().execute("INSERT INTO counterparties(name,created) VALUES(?,?)", (name, _ts()))
    conn().commit()
    return cur.lastrowid


def cp_name(cp_id: int) -> str:
    r = conn().execute("SELECT name FROM counterparties WHERE id=?", (cp_id,)).fetchone()
    return r["name"] if r else f"#{cp_id}"


def cp_balance(cp_id: int) -> float:
    """> 0 — винен тобі, < 0 — ти винен йому."""
    bal = 0.0
    for row in conn().execute(
        "SELECT kind, cp_id, cp2_id, amount FROM ledger WHERE cp_id=? OR cp2_id=?", (cp_id, cp_id)
    ):
        a = row["amount"] or 0
        if row["cp_id"] == cp_id:
            k = row["kind"]
            if k == "accrual":
                bal += a
            elif k == "debt":
                bal -= a
            elif k == "pay_in":
                bal -= a
            elif k == "pay_out":
                bal += a
            elif k == "net":        # основний = боржник
                bal -= a
        if row["cp2_id"] == cp_id and row["kind"] == "net":  # другий = кредитор
            bal += a
    return round(bal, 2)


def cp_all_balances() -> list[tuple[int, str, float]]:
    rows = conn().execute("SELECT id, name FROM counterparties ORDER BY name").fetchall()
    out = [(r["id"], r["name"], cp_balance(r["id"])) for r in rows]
    return out


# ---------- ledger helper ----------

def _add(kind, cp_id=None, cp2_id=None, deal_id=None, amount=0.0, method="", note=""):
    conn().execute(
        "INSERT INTO ledger(ts,kind,cp_id,cp2_id,deal_id,amount,method,note) VALUES(?,?,?,?,?,?,?,?)",
        (_ts(), kind, cp_id, cp2_id, deal_id, amount, method, note),
    )
    conn().commit()


# ---------- угоди ----------

def add_deal(dtype, cp_name_, price, promised, method, due, note="") -> int:
    cp_id = cp_get_or_create(cp_name_)
    cur = conn().execute(
        "INSERT INTO deals(type,cp_id,price,promised,method,due,created,note) VALUES(?,?,?,?,?,?,?,?)",
        (dtype, cp_id, price, promised, method, due, _ts(), note),
    )
    conn().commit()
    deal_id = cur.lastrowid
    # Фікс-угоди (реклама/збір) одразу нараховують борг контрагента
    if dtype in ("reklama", "sbor"):
        _add("accrual", cp_id=cp_id, deal_id=deal_id, amount=price, method=method,
             note=f"{dtype}")
    return deal_id


def deal_by_id(deal_id: int):
    return conn().execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()


def active_delivery_deals() -> list[sqlite3.Row]:
    """Активні залив/перелив — для вечірнього вводу заявок."""
    return conn().execute(
        "SELECT * FROM deals WHERE type IN ('zaliv','pereliv') AND status='active' ORDER BY id"
    ).fetchall()


def deal_add_delivered(deal_id: int, add_qty: int) -> dict:
    """Додає заявки до угоди за заявку, нараховує борг на дельту, закриває при досягненні плану."""
    d = deal_by_id(deal_id)
    if not d:
        return {}
    add_qty = max(0, int(add_qty))
    new_delivered = (d["delivered"] or 0) + add_qty
    accrue = add_qty * (d["price"] or 0)
    conn().execute("UPDATE deals SET delivered=? WHERE id=?", (new_delivered, deal_id))
    conn().commit()
    if accrue:
        _add("accrual", cp_id=d["cp_id"], deal_id=deal_id, amount=accrue, method=d["method"],
             note=f"{add_qty} заявок")
    done = d["promised"] and new_delivered >= d["promised"]
    if done and d["status"] == "active":
        conn().execute("UPDATE deals SET status='done' WHERE id=?", (deal_id,))
        conn().commit()
    return {"delivered": new_delivered, "promised": d["promised"], "accrued": accrue,
            "done": done, "cp": cp_name(d["cp_id"])}


def deals_list(status=None) -> list[sqlite3.Row]:
    if status:
        return conn().execute("SELECT * FROM deals WHERE status=? ORDER BY id DESC", (status,)).fetchall()
    return conn().execute("SELECT * FROM deals ORDER BY id DESC").fetchall()


# ---------- гроші ----------

def pay_in(cp_name_, amount, method, note="") -> None:
    """Контрагент заплатив тобі."""
    cp_id = cp_get_or_create(cp_name_)
    _add("pay_in", cp_id=cp_id, amount=amount, method=method, note=note)
    if method == "fop":
        # біле з ФОП — у корзину інвестора
        set_setting("fop_pool", get_float("fop_pool", 0) + amount)


def pay_out(cp_name_, amount, method, note="") -> None:
    cp_id = cp_get_or_create(cp_name_)
    _add("pay_out", cp_id=cp_id, amount=amount, method=method, note=note)


def add_debt(cp_name_, amount, method="", note="") -> None:
    """Ти винен контрагенту (закуп тощо)."""
    cp_id = cp_get_or_create(cp_name_)
    _add("debt", cp_id=cp_id, amount=amount, method=method, note=note)


def netting(debtor_name, creditor_name, amount, note="") -> None:
    """Боржник платить кредитору замість тебе: його борг тобі -amount, твій борг кредитору -amount."""
    dr = cp_get_or_create(debtor_name)
    cr = cp_get_or_create(creditor_name)
    _add("net", cp_id=dr, cp2_id=cr, amount=amount, note=note)


# ---------- дебіторка / зобов'язання ----------

def receivables() -> tuple[list[tuple[str, float]], float]:
    items = [(n, b) for _, n, b in cp_all_balances() if b > 0.009]
    items.sort(key=lambda x: -x[1])
    return items, round(sum(b for _, b in items), 2)


def payables() -> tuple[list[tuple[str, float]], float]:
    items = [(n, -b) for _, n, b in cp_all_balances() if b < -0.009]
    items.sort(key=lambda x: -x[1])
    return items, round(sum(b for _, b in items), 2)


def money_by_method(since_iso: str = None) -> dict:
    q = "SELECT method, SUM(amount) s FROM ledger WHERE kind='pay_in'"
    args = []
    if since_iso:
        q += " AND ts>=?"
        args.append(since_iso)
    q += " GROUP BY method"
    return {r["method"]: round(r["s"] or 0, 2) for r in conn().execute(q, args)}


# ---------- інвестор ----------

def investor_state() -> dict:
    investor_defaults()
    invested = get_float("inv_invested", 51500)
    returned = get_float("inv_returned", 11654)
    monthly = get_float("inv_monthly_uah", 150000)
    rate = get_float("usd_rate", 42)
    remaining = max(0.0, invested - returned)
    pct = round(returned / invested * 100) if invested else 0
    months_left = round(remaining / (monthly / rate), 1) if monthly else 0
    return {"invested": invested, "returned": returned, "remaining": round(remaining, 2),
            "monthly_uah": monthly, "rate": rate, "pct": pct, "months_left": months_left,
            "fop_pool": round(get_float("fop_pool", 0), 2)}


def log_investor_payment(amount_uah, method="fop") -> None:
    st = investor_state()
    rate = st["rate"]
    _add("investor", amount=amount_uah, method=method, note="виплата інвестору")
    set_setting("inv_returned", st["returned"] + amount_uah / rate)  # у USDT
    if method == "fop":
        set_setting("fop_pool", max(0.0, get_float("fop_pool", 0) - amount_uah))


def investor_paid_this_month() -> float:
    start = now_kyiv().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
    r = conn().execute(
        "SELECT SUM(amount) s FROM ledger WHERE kind='investor' AND ts>=?", (start,)
    ).fetchone()
    return round(r["s"] or 0, 2)


# ---------- тижневий розрахунок ----------

def week_summary() -> dict:
    since = (now_kyiv() - timedelta(days=7)).isoformat()
    income = money_by_method(since)
    income_total = round(sum(income.values()), 2)
    st = investor_state()
    weekly_investor = round(st["monthly_uah"] / 4, 2)  # тижнева доля інвестора
    _, payables_total = payables()
    # доступно вивести собі = прийшло за тиждень - тижнева доля інвестора
    available = round(income_total - weekly_investor, 2)
    return {"since": since, "income": income, "income_total": income_total,
            "weekly_investor": weekly_investor, "payables_total": payables_total,
            "available": available}
