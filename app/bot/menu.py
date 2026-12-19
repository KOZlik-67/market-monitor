import logging
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, InputMediaPhoto, Message

from app.bot import keyboards as kb
from app.db import insert_for
from app.models import MenuMessage

logger = logging.getLogger(__name__)
HOME = "Главное меню.png"
SETTINGS = "Настройки.png"
SUBSCRIPTIONS = "Подписки.png"
BANNER_DIR = Path(__file__).resolve().parent / "banners"
banner_cache: dict[tuple[int, str], tuple[int, str]] = {}


class Menu:
    def __init__(self, message: Message, sessions, clicked_id=None):
        self.message = message
        self.bot = message.bot
        self.chat_id = message.chat.id
        self.sessions = sessions
        self.clicked_id = clicked_id

    async def remember(self, message_id):
        async with self.sessions.begin() as session:
            statement = insert_for(session, MenuMessage).values(
                bot_id=self.bot.id, chat_id=self.chat_id, message_id=message_id,
            )
            await session.execute(statement.on_conflict_do_update(
                index_elements=["bot_id", "chat_id"], set_={"message_id": message_id},
            ))

    async def show(self, text: str, reply_markup: InlineKeyboardMarkup, *, banner=HOME, fresh=False):
        async with self.sessions() as session:
            saved = await session.get(MenuMessage, (self.bot.id, self.chat_id))
        target = self.clicked_id or (saved.message_id if saved else None)
        if target is None:
            # Telegram only permits inline buttons on an editable message.
            await self.message.answer(
                "Быстрые действия доступны под строкой ввода. Для навигации в одном сообщении "
                "используйте кнопки под фото.", reply_markup=kb.shortcuts(),
            )

        # A new /start or /menu must be visible below the command, even if the
        # previous menu already shows the same screen far up in the chat.
        if fresh:
            target = None
        try:
            sent = await self.render(target, banner, text, reply_markup)
        except TelegramBadRequest as error:
            reason = error.message.lower()
            if "message is not modified" in reason:
                if saved is None or saved.message_id != target:
                    await self.remember(target)
                return
            if not target or not any(part in reason for part in (
                "message to edit not found", "message can't be edited", "message_id_invalid",
                "message identifier is not specified", "message is not editable",
            )):
                raise
            sent = await self.render(None, banner, text, reply_markup)
        if saved is None or saved.message_id != sent.message_id:
            await self.remember(sent.message_id)
        if fresh:
            logger.info("Sent new home menu (message_id=%s)", sent.message_id)

    async def render(self, target, banner, text, markup):
        path = BANNER_DIR / banner
        key = (self.bot.id, banner)
        try:
            modified = path.stat().st_mtime_ns
        except OSError:
            logger.warning("Missing menu banner %s", banner)
            if target:
                try:
                    return await self.bot.edit_message_caption(
                        chat_id=self.chat_id, message_id=target, caption=text, reply_markup=markup,
                    )
                except TelegramBadRequest as error:
                    if "no caption" not in error.message.lower():
                        raise
                    return await self.bot.edit_message_text(
                        chat_id=self.chat_id, message_id=target, text=text, reply_markup=markup,
                    )
            return await self.message.answer(text, reply_markup=markup)

        cached = banner_cache.get(key)
        if cached and cached[0] == modified:
            try:
                return await self.photo(target, cached[1], text, markup)
            except TelegramBadRequest as error:
                if not any(term in error.message.lower() for term in ("file_id", "file reference", "file identifier")):
                    raise
                banner_cache.pop(key, None)

        sent = await self.photo(target, FSInputFile(path), text, markup)
        if sent.photo:
            banner_cache[key] = (modified, sent.photo[-1].file_id)
        return sent

    async def photo(self, target, image, text, markup):
        if target:
            return await self.bot.edit_message_media(
                chat_id=self.chat_id, message_id=target,
                media=InputMediaPhoto(media=image, caption=text), reply_markup=markup,
            )
        return await self.message.answer_photo(image, caption=text, reply_markup=markup)


async def menu_middleware(handler, event, data):
    if isinstance(event, CallbackQuery):
        data["menu"] = Menu(event.message, data["sessions"], event.message.message_id)
    else:
        data["menu"] = Menu(event, data["sessions"])
    return await handler(event, data)
