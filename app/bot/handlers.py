import asyncio
import logging
import re
import time

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.bot import keyboards as kb
from app.bot.menu import Menu, SETTINGS, SUBSCRIPTIONS, menu_middleware
from app.bot.states import AddSearch, EditSearch, TimerSettings
from app.db import insert_for
from app.models import SearchSchedule, Subscription, User
from app.monitor import collect, deliver
from app.notifications import rubles

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
router.message.middleware(menu_middleware)
router.callback_query.middleware(menu_middleware)
PAGE_SIZE = 8

HOME_TEXT = (
    "🔎 Мониторинг объявлений\n\n"
    "🔎 Поиск сейчас — проверить все включённые подписки сразу.\n"
    "➕ Добавить поиск — настроить, какие объявления присылать.\n"
    "📋 Мои подписки — посмотреть и настроить сохранённые поиски.\n"
    "⚙️ Настройки — включить или выключить таймер и выбрать интервал.\n"
    "📖 Показать команды — открыть список команд. Подсказки по поиску доступны по /help."
)
NAME_PROMPT = (
    "Шаг 1 из 5 · Название поиска\n\n"
    "Это подпись, под которой поиск будет виден в «Моих подписках» и в уведомлениях. "
    "Придумайте название, чтобы потом легко его найти.\n\n"
    "Например, «iPhone до 40 000 ₽». Бюджет можно задать на следующих шагах."
)
MINIMUM_PROMPT = (
    "Шаг 3 из 5 · Минимальная цена\n\n"
    "Бот будет присылать объявления с этой цены и выше. Например, если ввести 20000, "
    "объявления дешевле 20 000 ₽ будут отсеиваться.\n\n"
    "Введите сумму в рублях или нажмите «Пропустить», чтобы искать без нижней границы."
)
MAXIMUM_PROMPT = (
    "Шаг 4 из 5 · Максимальная цена\n\n"
    "Это ваш верхний предел бюджета. Например, если ввести 40000, бот покажет "
    "объявления за 40 000 ₽ и дешевле. Нижняя граница, если вы её задали, тоже учитывается.\n\n"
    "Введите сумму в рублях или нажмите «Пропустить», чтобы искать без верхней границы."
)
STOP_WORDS_EXPLANATION = (
    "Бот пропускает объявления, если слова или фразы из списка встречаются "
    "в заголовке или описании. Перечисляйте их через запятую.\n\n"
    "Например, «на запчасти, разбит, обмен»."
)


async def register(session, telegram_user):
    statement = insert_for(session, User).values(
        telegram_id=telegram_user.id, username=telegram_user.username,
    )
    await session.execute(statement.on_conflict_do_update(
        index_elements=["telegram_id"], set_={"username": statement.excluded.username},
    ))


def owned(user_id, subscription_id):
    return select(Subscription).where(
        Subscription.id == subscription_id, Subscription.user_id == user_id,
    )


def display_subscription(item):
    minimum = "любая" if item.min_price is None else rubles(item.min_price)
    maximum = "любая" if item.max_price is None else rubles(item.max_price)
    return (
        f"{item.name}\n{'🟢 Поиск включён' if item.is_active else '⚪ Поиск выключен'}\n\n"
        f"Запрос: {item.search_query_or_url}\n"
        f"Цена от: {minimum}\nЦена до: {maximum}\n"
        f"Стоп-слова: {item.stop_words or '—'}\n\n"
        "Поиск можно выключить и включить позже. Изменения стоп-слов применяются к следующим уведомлениям."
    )


@router.message(CommandStart(ignore_case=True))
@router.message(Command("menu", "cancel", ignore_case=True))
@router.message(StateFilter(None), F.text.strip().lower().in_({"start", "старт"}))
async def show_home(
    message: Message, state: FSMContext, sessions, source, menu: Menu,
    command: CommandObject | None = None,
):
    await state.clear()
    async with sessions.begin() as session:
        await register(session, message.from_user)
    suffix = "\n\nДеморежим показывает тестовые объявления." if source.name == "demo" else ""
    fresh = command is None or command.command.lower() != "cancel"
    await menu.show(HOME_TEXT + suffix, kb.home(), fresh=fresh)


@router.callback_query(F.data == "commands")
async def commands_menu(query: CallbackQuery, state: FSMContext, menu: Menu):
    await query.answer()
    await list_commands(query.message, state, menu)


@router.message(F.text == kb.COMMANDS)
async def list_commands(message: Message, state: FSMContext, menu: Menu):
    await state.clear()
    commands = "\n".join(f"/{entry.command} — {entry.description}" for entry in kb.BOT_COMMANDS)
    await menu.show(
        "📖 Команды бота\n\n" + commands,
        reply_markup=kb.keyboard([kb.button("Главное меню", "home")]),
    )


@router.message(Command("settings"))
@router.message(F.text == kb.SETTINGS)
async def open_settings(message: Message, state: FSMContext, sessions, source, menu: Menu):
    await state.clear()
    await show_timer(menu, message.from_user, sessions, source)


@router.message(Command("subscriptions"))
@router.message(F.text == kb.SUBSCRIPTIONS)
async def open_subscriptions(message: Message, state: FSMContext, sessions, menu: Menu):
    await state.clear()
    await send_subscriptions(menu, message.from_user.id, sessions, page=0)


@router.message(Command("search"))
@router.message(F.text == kb.SEARCH)
async def manual_search(message: Message, state: FSMContext, sessions, source, menu: Menu):
    await state.clear()
    await send_results(menu, message.from_user.id, sessions, source)


@router.callback_query(F.data == "home")
async def home(query: CallbackQuery, state: FSMContext, source, menu: Menu):
    await query.answer()
    await state.clear()
    suffix = "\n\nДеморежим показывает тестовые объявления." if source.name == "demo" else ""
    await menu.show(HOME_TEXT + suffix, kb.home())


@router.callback_query(F.data == "help")
async def help_menu(query: CallbackQuery, source, menu: Menu):
    await query.answer()
    await send_help(query.message, source, menu)


@router.message(Command("help"))
async def send_help(message: Message, source, menu: Menu):
    query_example = (
        "Напишите «iPhone 13» или вставьте ссылку на результаты поиска Авито с выбранным городом и фильтрами."
        if source.name == "avito"
        else "Напишите ключевые слова, например «iPhone 13»."
    )
    await menu.show(
        "ℹ️ Как настроить поиск\n\n"
        "1. Название — подпись для списка подписок, например «Телефон для себя».\n"
        f"2. Запрос — что искать. {query_example}\n"
        "3. Минимальная цена — нижняя граница, например 20 000 ₽.\n"
        "4. Максимальная цена — верхняя граница, например 40 000 ₽.\n"
        "5. Стоп-слова — повод пропустить объявление, например «разбит, на запчасти».\n\n"
        "Обе границы цены и стоп-слова можно пропустить. "
        "Кнопка «Поиск сейчас» проверяет включённые подписки сразу. В карточке подписки "
        "она запускает только этот поиск. Повторно одно и то же объявление по подписке не приходит.\n\n"
        "В «Настройках» выберите интервал или выключите таймер для ручного поиска.",
        reply_markup=kb.keyboard([kb.button("Главное меню", "home")]),
    )


@router.callback_query(F.data == "add")
async def add(query: CallbackQuery, state: FSMContext, menu: Menu):
    await query.answer()
    await begin_search(query.message, state, menu)


@router.message(Command("add"))
@router.message(F.text == kb.ADD)
async def begin_search(message: Message, state: FSMContext, menu: Menu):
    await state.clear()
    await state.set_state(AddSearch.name)
    await menu.show(NAME_PROMPT, reply_markup=kb.wizard())


@router.message(AddSearch.name)
async def add_name(message: Message, state: FSMContext, source, menu: Menu):
    value = (message.text or "").strip()
    if not 1 <= len(value) <= 120:
        await menu.show("Введите название длиной до 120 символов.", reply_markup=kb.wizard())
        return
    await state.update_data(name=value)
    await state.set_state(AddSearch.query)
    prompt = (
        "Напишите название товара, например «iPhone 13». "
        "Если вы уже настроили город и фильтры на Авито, скопируйте ссылку со страницы результатов "
        "поиска и отправьте её сюда."
        if source.name == "avito"
        else "Напишите, какой товар искать. Например, «iPhone 13» или «офисное кресло»."
    )
    await menu.show("Шаг 2 из 5 · Поисковый запрос\n\n" + prompt, reply_markup=kb.wizard())


@router.message(AddSearch.query)
async def add_query(message: Message, state: FSMContext, source, menu: Menu):
    value = (message.text or "").strip()
    if len(value) > 1024 or not source.validate_query(value):
        hint = (
            "Введите ключевые слова или полную ссылку на результаты поиска Авито, начиная с https://."
            if source.name == "avito" else "Введите ключевые слова, например «iPhone 13»."
        )
        await menu.show(hint, reply_markup=kb.wizard())
        return
    await state.update_data(search_query_or_url=value)
    await state.set_state(AddSearch.minimum)
    await menu.show(MINIMUM_PROMPT, reply_markup=kb.wizard(True))


def parse_price(value: str) -> int:
    compact = re.sub(r"\s+", "", value)
    if not re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,2})?", compact):
        raise ValueError("invalid price")
    whole, _, fraction = compact.replace(",", ".").partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


async def advance_price(menu: Menu, state, value):
    if await state.get_state() == AddSearch.minimum.state:
        await state.update_data(min_price=value)
        await state.set_state(AddSearch.maximum)
        await menu.show(MAXIMUM_PROMPT, reply_markup=kb.wizard(True))
        return
    minimum = (await state.get_data()).get("min_price")
    if minimum is not None and value is not None and minimum > value:
        await menu.show("Максимальная цена должна быть не ниже минимальной.", reply_markup=kb.wizard(True))
        return
    await state.update_data(max_price=value)
    await state.set_state(AddSearch.stop_words)
    await menu.show(
        "Шаг 5 из 5 · Стоп-слова\n\n" + STOP_WORDS_EXPLANATION
        + "\n\nНажмите «Пропустить», чтобы сохранить поиск без стоп-слов.",
        reply_markup=kb.wizard(True),
    )


@router.message(StateFilter(AddSearch.minimum, AddSearch.maximum))
async def enter_price(message: Message, state: FSMContext, menu: Menu):
    try:
        value = parse_price(message.text or "")
    except ValueError:
        await menu.show("Введите цену, например 15 000,50, или нажмите «Пропустить».", reply_markup=kb.wizard(True))
        return
    await advance_price(menu, state, value)


async def finish_words(menu: Menu, telegram_user, state, sessions, words: str):
    data = await state.get_data()
    async with sessions.begin() as session:
        if await state.get_state() == EditSearch.stop_words.state:
            item = await session.scalar(owned(telegram_user.id, data["subscription_id"]))
            if item is not None:
                item.stop_words = words
            response = "Стоп-слова сохранены." if item is not None else "Подписка уже удалена."
        else:
            await register(session, telegram_user)
            session.add(Subscription(user_id=telegram_user.id, stop_words=words, **data))
            response = (
                f"✅ Поиск «{data['name']}» добавлен.\n\n"
                "Нажмите «Поиск сейчас», чтобы проверить включённые подписки. "
                "Для автоматических проверок настройте таймер в «Настройках»."
            )
    await state.clear()
    await menu.show(response, reply_markup=kb.home())


@router.message(StateFilter(AddSearch.stop_words, EditSearch.stop_words))
async def enter_words(message: Message, state: FSMContext, sessions, menu: Menu):
    value = message.text
    if value is None or len(value) > 600:
        editing = await state.get_state() == EditSearch.stop_words.state
        await menu.show(
            "Введите стоп-слова через запятую, до 600 символов.",
            reply_markup=kb.wizard(True, skip_label="Очистить список" if editing else "Пропустить"),
        )
        return
    words = ", ".join(dict.fromkeys(word.strip() for word in value.split(",") if word.strip()))
    await finish_words(menu, message.from_user, state, sessions, words)


@router.callback_query(F.data == "skip")
async def skip(query: CallbackQuery, state: FSMContext, sessions, menu: Menu):
    step = await state.get_state()
    if step not in {
        AddSearch.minimum.state, AddSearch.maximum.state, AddSearch.stop_words.state, EditSearch.stop_words.state,
    }:
        await query.answer("Эта кнопка больше не действует.")
        return
    await query.answer()
    if step in {AddSearch.minimum.state, AddSearch.maximum.state}:
        await advance_price(menu, state, None)
    else:
        await finish_words(menu, query.from_user, state, sessions, "")


@router.callback_query(F.data.regexp(r"^list:\d{1,8}$"))
async def show_subscriptions(query: CallbackQuery, state: FSMContext, sessions, menu: Menu):
    await query.answer()
    await state.clear()
    page = int(query.data.split(":")[1])
    await send_subscriptions(menu, query.from_user.id, sessions, page)


async def send_subscriptions(menu: Menu, user_id: int, sessions, page: int):
    async with sessions() as session:
        items = (await session.scalars(
            select(Subscription).where(Subscription.user_id == user_id)
            .order_by(Subscription.id).offset(page * PAGE_SIZE).limit(PAGE_SIZE + 1)
        )).all()
    if items:
        title = (
            f"Мои подписки · страница {page + 1}\n\n"
            "🟢 Поиск включён · ⚪ Поиск выключен\n"
            "Нажмите на название, чтобы открыть настройки поиска."
        )
    else:
        title = "Здесь появятся сохранённые поиски. Чтобы создать поиск, откройте главное меню."
    await menu.show(
        title, kb.subscriptions(items[:PAGE_SIZE], page, len(items) > PAGE_SIZE), banner=SUBSCRIPTIONS,
    )


@router.callback_query(F.data.regexp(r"^(sub|on|off|edit|confirm|delete):[1-9]\d{0,15}(?::\d{1,3})?$"))
async def manage_subscription(query: CallbackQuery, state: FSMContext, sessions, menu: Menu):
    await query.answer()
    await state.clear()
    action, item_id, *pages = query.data.split(":")
    async with sessions.begin() as session:
        item = await session.scalar(owned(query.from_user.id, int(item_id)))
        if item is None:
            response, keyboard = "Подписка не найдена.", kb.home()
        elif action == "delete":
            await session.delete(item)
            response, keyboard = "Подписка удалена.", kb.home()
        elif action == "confirm":
            response = f"Удалить поиск «{item.name}»? Вместе с ним будет удалена история найденных объявлений."
            keyboard = kb.keyboard(
                [kb.button("Удалить", f"delete:{item.id}"), kb.button("Отмена", f"sub:{item.id}")]
            )
        elif action == "edit":
            await state.set_state(EditSearch.stop_words)
            await state.update_data(subscription_id=item.id)
            response = (
                "Изменение стоп-слов\n\n" + STOP_WORDS_EXPLANATION
                + "\n\nНовый список заменит текущий. Чтобы удалить все стоп-слова, нажмите «Очистить список»."
            )
            keyboard = kb.wizard(True, skip_label="Очистить список")
        else:
            if action in {"on", "off"}:
                item.is_active = action == "on"
            response, keyboard = display_subscription(item), kb.subscription(item)
            # A long search URL and stop-word list can exceed a photo caption.
            if len(response) > 1024:
                parts = [response[i:i + 980] for i in range(0, len(response), 980)]
                page = min(int(pages[0]), len(parts) - 1) if pages else 0
                response = f"Карточка · {page + 1} из {len(parts)}\n\n{parts[page]}"
                arrows = []
                if page:
                    arrows.append(kb.button("← Назад", f"sub:{item.id}:{page - 1}"))
                if page + 1 < len(parts):
                    arrows.append(kb.button("Далее →", f"sub:{item.id}:{page + 1}"))
                keyboard.inline_keyboard.insert(0, arrows)
    await menu.show(response, reply_markup=keyboard, banner=SUBSCRIPTIONS)


@router.callback_query(F.data.regexp(r"^search(?::[1-9]\d{0,15})?$"))
async def search_now(query: CallbackQuery, state: FSMContext, sessions, source, menu: Menu):
    await query.answer("Проверяю объявления…")
    await state.clear()
    _, _, target = query.data.partition(":")
    await send_results(menu, query.from_user.id, sessions, source, int(target) if target else None)


async def send_results(menu: Menu, user_id: int, sessions, source, subscription_id=None):
    try:
        result = await collect(
            sessions, source, manual_user=user_id,
            subscription_id=subscription_id,
        )
        if not result.subscriptions:
            await menu.show(
                "Нет включённых подписок для поиска. Добавьте поиск или включите его в «Моих подписках».",
                reply_markup=kb.home(),
            )
            return
        for item_id in result.pending:
            delay = await deliver(menu.bot, sessions, item_id, manual_user=user_id)
            if delay:
                await asyncio.sleep(delay)
                await menu.show(
                    "Telegram временно ограничил отправку. Позже повторите поиск, "
                    "чтобы получить оставшиеся объявления.", reply_markup=kb.home(),
                )
                return
            await asyncio.sleep(0.06)
    except SQLAlchemyError:
        logger.exception("Could not complete manual search")
        await menu.show("Не удалось завершить поиск. Попробуйте ещё раз.", reply_markup=kb.home())
        return

    if result.failed == result.subscriptions:
        text = "Не удалось получить объявления. Проверьте доступ к источнику или попробуйте позже."
    else:
        text = "Поиск завершён." if result.pending else "Новых подходящих объявлений нет."
        if result.failed:
            text += f"\nНе удалось проверить подписок — {result.failed}."
    await menu.show(text, reply_markup=kb.home())


def format_interval(seconds: int) -> str:
    if seconds % 3600 == 0:
        return f"{seconds // 3600} ч"
    if seconds % 60 == 0:
        return f"{seconds // 60} мин"
    return f"{seconds} с"


async def show_timer(menu: Menu, telegram_user, sessions, source, *, active=None, hours=None):
    async with sessions.begin() as session:
        await register(session, telegram_user)
        user = await session.get(User, telegram_user.id)
        schedule = await session.get(SearchSchedule, user.telegram_id)
        if schedule is None:
            schedule = SearchSchedule(user_id=user.telegram_id)
            session.add(schedule)
        if hours is not None:
            schedule.interval_seconds = hours * 3600
        interval = schedule.interval_seconds or source.settings.monitor_interval_seconds
        if hours is not None or (active is True and not user.is_active):
            schedule.next_run_at = int(time.time()) + interval
        if active is not None:
            user.is_active = active

    if user.is_active:
        status = "🟢 Таймер включён. Бот проверяет все включённые подписки и присылает новые объявления."
        remaining = max(0, schedule.next_run_at - int(time.time()))
        if remaining:
            status += f"\nСледующая проверка примерно через {(remaining + 59) // 60} мин."
    else:
        status = "⚪ Таймер выключен. Для автоматических проверок нажмите «Включить таймер»."
    await menu.show(
        f"⚙️ Настройки поиска\n\n{status}\n\nИнтервал — {format_interval(interval)}.\n"
        "Выберите интервал ниже или введите свой в часах. Изменение интервала запускает "
        "отсчёт заново, если таймер включён.\n\n"
        "«Поиск сейчас» работает и при выключенном таймере. Ручная проверка не сдвигает расписание.",
        reply_markup=kb.timer(user.is_active), banner=SETTINGS,
    )


@router.callback_query(F.data.in_({"settings", "pause", "resume"}))
async def settings(query: CallbackQuery, state: FSMContext, sessions, source, menu: Menu):
    await query.answer()
    await state.clear()
    active = {"pause": False, "resume": True}.get(query.data)
    await show_timer(menu, query.from_user, sessions, source, active=active)


@router.callback_query(F.data.regexp(r"^interval:(1|3|6|12|24|custom)$"))
async def select_interval(query: CallbackQuery, state: FSMContext, sessions, source, menu: Menu):
    await query.answer()
    await state.clear()
    value = query.data.split(":")[1]
    if value != "custom":
        await show_timer(menu, query.from_user, sessions, source, hours=int(value))
        return
    await state.set_state(TimerSettings.hours)
    await menu.show(
        "Через сколько часов повторять поиск? Введите целое число от 1 до 8760. "
        "Например, 2 для проверки каждые два часа.",
        reply_markup=kb.keyboard([kb.button("Отмена", "settings")]), banner=SETTINGS,
    )


@router.message(TimerSettings.hours)
async def enter_interval(message: Message, state: FSMContext, sessions, source, menu: Menu):
    value = (message.text or "").strip()
    if not re.fullmatch(r"[0-9]{1,4}", value) or not 1 <= int(value) <= 8760:
        await menu.show(
            "Введите целое число часов от 1 до 8760, например 2.",
            reply_markup=kb.keyboard([kb.button("Отмена", "settings")]), banner=SETTINGS,
        )
        return
    await show_timer(menu, message.from_user, sessions, source, hours=int(value))
    await state.clear()
