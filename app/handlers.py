"""Хендлери ops-бота Favex. Працює лише для ADMIN_IDS (твій особистий бот)."""

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app import db
from app.config import ADMIN_IDS, DEAL_TYPES, METHODS, PER_ZAYAVKA

log = logging.getLogger(__name__)
router = Router()
router.message.filter(F.from_user.id.in_(ADMIN_IDS))
router.callback_query.filter(F.from_user.id.in_(ADMIN_IDS))


def money(x) -> str:
    return f"{x:,.0f}".replace(",", " ") + " грн"


# ---------- головне меню ----------

def main_kb():
    b = InlineKeyboardBuilder()
    b.button(text="➕ Угода", callback_data="m:deal")
    b.button(text="📥 Заявки", callback_data="m:zay")
    b.button(text="💰 Оплата", callback_data="m:payin")
    b.button(text="🧾 Борг", callback_data="m:debt")
    b.button(text="♻️ Взаємозалік", callback_data="m:net")
    b.button(text="📊 Дашборд", callback_data="m:dash")
    b.button(text="🗓 Тиждень", callback_data="m:week")
    b.button(text="🏦 Інвестор", callback_data="m:inv")
    b.adjust(2, 2, 1, 2, 1)
    return b.as_markup()


@router.message(Command("start"))
async def cmd_start(msg: Message, state: FSMContext) -> None:
    await state.clear()
    await msg.answer(
        "⚙️ <b>Favex Ops</b> — твій операційник.\n\n"
        "Заноси угоди, веди заявки, бач дебіторку й зобов'язання, роби взаємозаліки. "
        "Раз на тиждень — підрахунок і вивід собі.\n\nОбери дію:",
        reply_markup=main_kb(),
    )


@router.callback_query(F.data == "m:home")
async def cb_home(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.message.edit_text("⚙️ <b>Favex Ops</b> — обери дію:", reply_markup=main_kb())
    await cb.answer()


def back_kb():
    b = InlineKeyboardBuilder()
    b.button(text="⬅️ Меню", callback_data="m:home")
    return b.as_markup()


# ---------- додати угоду ----------

class Deal(StatesGroup):
    cp = State()
    price = State()
    promised = State()
    due = State()


@router.callback_query(F.data == "m:deal")
async def deal_start(cb: CallbackQuery) -> None:
    b = InlineKeyboardBuilder()
    for key, (title, hint) in DEAL_TYPES.items():
        b.button(text=title, callback_data=f"dt:{key}")
    b.button(text="⬅️ Меню", callback_data="m:home")
    b.adjust(2, 2, 1)
    await cb.message.edit_text("Тип угоди:", reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("dt:"))
async def deal_type(cb: CallbackQuery, state: FSMContext) -> None:
    dtype = cb.data.split(":")[1]
    await state.update_data(dtype=dtype)
    await state.set_state(Deal.cp)
    title = DEAL_TYPES[dtype][0]
    who = "Від якого фонду? (назва)" if dtype == "sbor" else "Контрагент (клієнт/нік):"
    await cb.message.edit_text(f"<b>{title}</b>\n{who}")
    await cb.answer()


@router.message(Deal.cp)
async def deal_cp(msg: Message, state: FSMContext) -> None:
    await state.update_data(cp=msg.text.strip())
    data = await state.get_data()
    dtype = data["dtype"]
    await state.set_state(Deal.price)
    if dtype in PER_ZAYAVKA:
        await msg.answer("Ціна за <b>1 заявку</b> (грн):")
    else:
        await msg.answer("Сума угоди (грн):")


@router.message(Deal.price)
async def deal_price(msg: Message, state: FSMContext) -> None:
    try:
        price = float(msg.text.replace(",", ".").replace(" ", ""))
    except ValueError:
        return await msg.answer("Введи число, напр. 50")
    await state.update_data(price=price)
    data = await state.get_data()
    if data["dtype"] in PER_ZAYAVKA:
        await state.set_state(Deal.promised)
        await msg.answer("Скільки заявок обіцяно (план)?")
    else:
        await state.set_state(Deal.due)
        await _ask_method(msg, state)


async def _ask_method(msg: Message, state: FSMContext) -> None:
    b = InlineKeyboardBuilder()
    for key, title in METHODS.items():
        b.button(text=title, callback_data=f"dm:{key}")
    b.adjust(1)
    await msg.answer("Спосіб оплати:", reply_markup=b.as_markup())


@router.message(Deal.promised)
async def deal_promised(msg: Message, state: FSMContext) -> None:
    try:
        promised = int(msg.text.strip())
    except ValueError:
        return await msg.answer("Введи ціле число, напр. 200")
    await state.update_data(promised=promised)
    await state.set_state(Deal.due)
    await _ask_method(msg, state)


@router.callback_query(F.data.startswith("dm:"), Deal.due)
async def deal_method(cb: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(method=cb.data.split(":")[1])
    await cb.message.edit_text("До якої дати оплата? (напр. 05.12 або «-»)")
    await cb.answer()


@router.message(Deal.due)
async def deal_due(msg: Message, state: FSMContext) -> None:
    data = await state.get_data()
    due = msg.text.strip()
    if due == "-":
        due = ""
    dtype = data["dtype"]
    deal_id = db.add_deal(dtype, data["cp"], data["price"], data.get("promised"),
                          data["method"], due)
    await state.clear()
    title = DEAL_TYPES[dtype][0]
    if dtype in PER_ZAYAVKA:
        plan = data["price"] * data.get("promised", 0)
        extra = (f"План: {data['promised']} заявок × {money(data['price'])} = <b>{money(plan)}</b>\n"
                 "Заявки будеш заносити ввечері через 📥 Заявки.")
    else:
        extra = f"Сума: <b>{money(data['price'])}</b> (нараховано в дебіторку)."
    note = "\n💶 Прийде на ФОП → автоматично в корзину інвестора." if dtype == "sbor" else ""
    await msg.answer(f"✅ {title} #{deal_id} для <b>{data['cp']}</b> збережено.\n{extra}{note}",
                     reply_markup=back_kb())


# ---------- вечірній ввід заявок ----------

class Zay(StatesGroup):
    qty = State()


@router.callback_query(F.data == "m:zay")
async def zay_start(cb: CallbackQuery, state: FSMContext) -> None:
    deals = db.active_delivery_deals()
    if not deals:
        await cb.message.edit_text("Немає активних заливів/переливів.", reply_markup=back_kb())
        return await cb.answer()
    ids = [d["id"] for d in deals]
    await state.update_data(queue=ids, idx=0)
    await state.set_state(Zay.qty)
    await _zay_ask(cb.message, state, edit=True)
    await cb.answer()


async def _zay_ask(msg: Message, state: FSMContext, edit=False) -> None:
    data = await state.get_data()
    queue, idx = data["queue"], data["idx"]
    if idx >= len(queue):
        await state.clear()
        txt = "✅ Заявки занесено. Дякую!"
        return await (msg.edit_text(txt, reply_markup=back_kb()) if edit else msg.answer(txt, reply_markup=back_kb()))
    d = db.deal_by_id(queue[idx])
    left = (d["promised"] or 0) - (d["delivered"] or 0)
    t = DEAL_TYPES[d["type"]][0]
    txt = (f"📥 {idx+1}/{len(queue)} · <b>{t}</b> для {db.cp_name(d['cp_id'])}\n"
           f"Вже: {d['delivered']}/{d['promised']} · лишилось {left}\n\n"
           f"Скільки заявок <b>сьогодні</b>? (число, 0 якщо не було)")
    b = InlineKeyboardBuilder()
    b.button(text="0 / пропустити", callback_data="zay:skip")
    b.button(text="⬅️ Меню", callback_data="m:home")
    await (msg.edit_text(txt, reply_markup=b.as_markup()) if edit else msg.answer(txt, reply_markup=b.as_markup()))


@router.callback_query(F.data == "zay:skip", Zay.qty)
async def zay_skip(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await state.update_data(idx=data["idx"] + 1)
    await _zay_ask(cb.message, state, edit=True)
    await cb.answer("Пропущено")


@router.message(Zay.qty)
async def zay_qty(msg: Message, state: FSMContext) -> None:
    try:
        qty = int(msg.text.strip())
    except ValueError:
        return await msg.answer("Введи число, напр. 12 (або 0)")
    data = await state.get_data()
    d_id = data["queue"][data["idx"]]
    res = db.deal_add_delivered(d_id, qty)
    tail = ""
    if res.get("done"):
        tail = f"\n✅ План виконано для {res['cp']} — виставляй оплату!"
    await msg.answer(f"Записав +{qty}. Нараховано {money(res.get('accrued',0))}.{tail}")
    await state.update_data(idx=data["idx"] + 1)
    await _zay_ask(msg, state)


# ---------- оплата / борг / взаємозалік ----------

class Flow(StatesGroup):
    payin_cp = State()
    payin_amt = State()
    debt_cp = State()
    debt_amt = State()
    net_dr = State()
    net_cr = State()
    net_amt = State()


@router.callback_query(F.data == "m:payin")
async def payin_start(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Flow.payin_cp)
    await cb.message.edit_text("💰 Оплата ТОБІ.\nВід кого? (контрагент)")
    await cb.answer()


@router.message(Flow.payin_cp)
async def payin_cp(msg: Message, state: FSMContext) -> None:
    await state.update_data(cp=msg.text.strip())
    await state.set_state(Flow.payin_amt)
    await msg.answer("Сума (грн):")


@router.message(Flow.payin_amt)
async def payin_amt(msg: Message, state: FSMContext) -> None:
    try:
        amt = float(msg.text.replace(",", ".").replace(" ", ""))
    except ValueError:
        return await msg.answer("Введи число")
    await state.update_data(amt=amt)
    b = InlineKeyboardBuilder()
    for key, title in METHODS.items():
        b.button(text=title, callback_data=f"pim:{key}")
    b.adjust(1)
    await msg.answer("Чим оплатили?", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("pim:"), Flow.payin_amt)
async def payin_done(cb: CallbackQuery, state: FSMContext) -> None:
    method = cb.data.split(":")[1]
    data = await state.get_data()
    db.pay_in(data["cp"], data["amt"], method)
    await state.clear()
    note = "\n💶 ФОП → додано в корзину інвестора." if method == "fop" else ""
    await cb.message.edit_text(
        f"✅ Прийнято {money(data['amt'])} від <b>{data['cp']}</b> ({METHODS[method]}).{note}",
        reply_markup=back_kb())
    await cb.answer()


@router.callback_query(F.data == "m:debt")
async def debt_start(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Flow.debt_cp)
    await cb.message.edit_text("🧾 Твій борг (закуп тощо).\nКому винен? (контрагент)")
    await cb.answer()


@router.message(Flow.debt_cp)
async def debt_cp(msg: Message, state: FSMContext) -> None:
    await state.update_data(cp=msg.text.strip())
    await state.set_state(Flow.debt_amt)
    await msg.answer("Сума боргу (грн):")


@router.message(Flow.debt_amt)
async def debt_amt(msg: Message, state: FSMContext) -> None:
    try:
        amt = float(msg.text.replace(",", ".").replace(" ", ""))
    except ValueError:
        return await msg.answer("Введи число")
    data = await state.get_data()
    db.add_debt(data["cp"], amt)
    await state.clear()
    await msg.answer(f"✅ Записав борг {money(amt)} перед <b>{data['cp']}</b>.", reply_markup=back_kb())


@router.callback_query(F.data == "m:net")
async def net_start(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Flow.net_dr)
    await cb.message.edit_text(
        "♻️ Взаємозалік.\nХто платить замість тебе (боржник, що винен ТОБІ)?")
    await cb.answer()


@router.message(Flow.net_dr)
async def net_dr(msg: Message, state: FSMContext) -> None:
    await state.update_data(dr=msg.text.strip())
    await state.set_state(Flow.net_cr)
    await msg.answer("Кому він платить (кредитор, кому винен ТИ)?")


@router.message(Flow.net_cr)
async def net_cr(msg: Message, state: FSMContext) -> None:
    await state.update_data(cr=msg.text.strip())
    await state.set_state(Flow.net_amt)
    await msg.answer("Сума заліку (грн):")


@router.message(Flow.net_amt)
async def net_amt(msg: Message, state: FSMContext) -> None:
    try:
        amt = float(msg.text.replace(",", ".").replace(" ", ""))
    except ValueError:
        return await msg.answer("Введи число")
    data = await state.get_data()
    db.netting(data["dr"], data["cr"], amt)
    await state.clear()
    await msg.answer(
        f"✅ Залік {money(amt)}: борг <b>{data['dr']}</b> тобі −{money(amt)}, "
        f"твій борг <b>{data['cr']}</b> −{money(amt)}.", reply_markup=back_kb())


# ---------- дашборд ----------

@router.callback_query(F.data == "m:dash")
async def dash(cb: CallbackQuery) -> None:
    rec, rt = db.receivables()
    pay, pt = db.payables()
    inv = db.investor_state()
    methods = db.money_by_method()
    lines = ["📊 <b>Дашборд</b>\n"]
    lines.append(f"📥 <b>Дебіторка: {money(rt)}</b>")
    for n, b in rec[:12]:
        lines.append(f"  • {n}: {money(b)}")
    if not rec:
        lines.append("  — чисто")
    lines.append(f"\n📤 <b>Зобов'язання: {money(pt)}</b>")
    for n, b in pay[:12]:
        lines.append(f"  • {n}: {money(b)}")
    if not pay:
        lines.append("  — чисто")
    lines.append(f"\n🏦 Інвестор: повернуто {inv['pct']}%, ще ~{inv['months_left']} міс")
    lines.append(f"   у корзині ФОП→інвестору: {money(inv['fop_pool'])}")
    net = round(rt - pt, 2)
    lines.append(f"\n✅ <b>Чиста позиція: {money(net)}</b>\n<i>(дебіторка − зобов'язання)</i>")
    await cb.message.edit_text("\n".join(lines), reply_markup=back_kb())
    await cb.answer()


# ---------- тижневий підрахунок ----------

@router.callback_query(F.data == "m:week")
async def week(cb: CallbackQuery) -> None:
    w = db.week_summary()
    inv = db.investor_state()
    paid = db.investor_paid_this_month()
    lines = ["🗓 <b>Тижневий підрахунок</b>\n"]
    lines.append(f"Прийшло за 7 днів: <b>{money(w['income_total'])}</b>")
    for m, s in w["income"].items():
        lines.append(f"  • {METHODS.get(m, m)}: {money(s)}")
    lines.append(f"\nВідкладаю інвестору (тижнева доля): −{money(w['weekly_investor'])}")
    lines.append(f"Інвестору вже сплачено цього місяця: {money(paid)} з {money(inv['monthly_uah'])}")
    av = w["available"]
    sign = "✅" if av >= 0 else "⚠️"
    lines.append(f"\n{sign} <b>Доступно вивести собі: {money(max(0, av))}</b>")
    if av < 0:
        lines.append("<i>Цього тижня приходу не вистачає навіть на долю інвестора — собі поки 0.</i>")
    b = InlineKeyboardBuilder()
    b.button(text="🏦 Записати виплату інвестору", callback_data="inv:pay")
    b.button(text="⬅️ Меню", callback_data="m:home")
    b.adjust(1)
    await cb.message.edit_text("\n".join(lines), reply_markup=b.as_markup())
    await cb.answer()


# ---------- інвестор ----------

class Inv(StatesGroup):
    amt = State()


@router.callback_query(F.data == "m:inv")
async def inv_show(cb: CallbackQuery) -> None:
    s = db.investor_state()
    paid = db.investor_paid_this_month()
    txt = (f"🏦 <b>Інвестор</b>\n\n"
           f"Вклав: ${s['invested']:,.0f}\n"
           f"Повернуто: ${s['returned']:,.0f} ({s['pct']}%)\n"
           f"Лишилось: ${s['remaining']:,.0f}\n"
           f"Мінімум/міс: {money(s['monthly_uah'])} · сплачено цього місяця: {money(paid)}\n"
           f"До окупності: ~{s['months_left']} міс\n"
           f"У корзині ФОП→інвестору: {money(s['fop_pool'])}").replace(",", " ")
    b = InlineKeyboardBuilder()
    b.button(text="➕ Записати виплату", callback_data="inv:pay")
    b.button(text="⬅️ Меню", callback_data="m:home")
    b.adjust(1)
    await cb.message.edit_text(txt, reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data == "inv:pay")
async def inv_pay(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Inv.amt)
    await cb.message.edit_text("Сума виплати інвестору (грн):")
    await cb.answer()


@router.message(Inv.amt)
async def inv_amt(msg: Message, state: FSMContext) -> None:
    try:
        amt = float(msg.text.replace(",", ".").replace(" ", ""))
    except ValueError:
        return await msg.answer("Введи число")
    db.log_investor_payment(amt, "fop")
    await state.clear()
    s = db.investor_state()
    await msg.answer(
        f"✅ Записано {money(amt)} інвестору. Повернуто {s['pct']}%, лишилось ${s['remaining']:,.0f}.".replace(",", " "),
        reply_markup=back_kb())
