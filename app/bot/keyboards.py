from aiogram import Bot
from aiogram.types import (
    BotCommand, BotCommandScopeAllPrivateChats, InlineKeyboardButton,
    InlineKeyboardMarkup, KeyboardButton, MenuButtonCommands, ReplyKeyboardMarkup,
)

SEARCH = "🔎 Поиск сейчас"
ADD = "➕ Добавить поиск"
SUBSCRIPTIONS = "📋 Мои подписки"
SETTINGS = "⚙️ Настройки"
COMMANDS = "📖 Показать команды"

BOT_COMMANDS = [
    BotCommand(command="menu", description="Открыть главное меню"),
    BotCommand(command="search", description="Проверить подписки сейчас"),
    BotCommand(command="add", description="Добавить поиск"),
    BotCommand(command="subscriptions", description="Мои подписки"),
    BotCommand(command="settings", description="Настроить таймер и уведомления"),
    BotCommand(command="help", description="Как пользоваться ботом"),
    BotCommand(command="cancel", description="Отменить ввод"),
    BotCommand(command="start", description="Начать работу"),
]


async def configure_commands(bot: Bot):
    await bot.set_my_commands(BOT_COMMANDS, scope=BotCommandScopeAllPrivateChats())
    await bot.set_chat_menu_button(menu_button=MenuButtonCommands())


def shortcuts() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=SEARCH)],
            [KeyboardButton(text=ADD), KeyboardButton(text=SUBSCRIPTIONS)],
            [KeyboardButton(text=SETTINGS), KeyboardButton(text=COMMANDS)],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выберите действие или напишите сообщение",
    )


def button(text: str, action: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=action)


def keyboard(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def home():
    return keyboard(
        [button(SEARCH, "search")],
        [button(ADD, "add")],
        [button(SUBSCRIPTIONS, "list:0")],
        [button(SETTINGS, "settings")],
        [button("ℹ️ Как пользоваться", "help")],
        [button(COMMANDS, "commands")],
    )


def timer(active: bool):
    toggle = button("⏸ Выключить таймер", "pause") if active else button("▶️ Включить таймер", "resume")
    return keyboard(
        [toggle],
        [button(f"{hours} ч", f"interval:{hours}") for hours in (1, 3, 6, 12, 24)],
        [button("✏️ Свой интервал", "interval:custom")],
        [button("🔎 Поиск сейчас", "search")],
        [button("Главное меню", "home")],
    )


def wizard(can_skip=False, *, skip_label="Пропустить"):
    rows = [[button(skip_label, "skip")]] if can_skip else []
    return keyboard(*rows, [button("Отмена", "home")])


def subscriptions(items, page, has_more):
    rows = [
        [button(f"{'🟢' if item.is_active else '⚪'} {item.name[:50]}", f"sub:{item.id}")]
        for item in items
    ]
    navigation = []
    if page:
        navigation.append(button("←", f"list:{page - 1}"))
    if has_more:
        navigation.append(button("→", f"list:{page + 1}"))
    if navigation:
        rows.append(navigation)
    return keyboard(*rows, [button("Главное меню", "home")])


def subscription(item):
    search = [[button("🔎 Поиск сейчас", f"search:{item.id}")]] if item.is_active else []
    return keyboard(
        *search,
        [button("Выключить" if item.is_active else "Включить",
                f"{'off' if item.is_active else 'on'}:{item.id}")],
        [button("Изменить стоп-слова", f"edit:{item.id}")],
        [button("Удалить", f"confirm:{item.id}")],
        [button("← Мои подписки", "list:0")],
    )
