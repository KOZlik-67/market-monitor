from html import escape

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions


def rubles(kopecks: int) -> str:
    rub, fraction = divmod(kopecks, 100)
    number = f"{rub:,}".replace(",", " ")
    return (f"{number},{fraction:02d}" if fraction else number) + " ₽"


async def notify(bot, subscription, item):
    lines = []
    if item.discount_percent is not None:
        lines.append(f"🔥 <b>Выгодная цена (-{item.discount_percent}% от рынка)</b>")
    lines.append(f"<b>{escape(item.title)}</b>")
    lines.append(f"Цена <b>{rubles(item.price)}</b>")
    if item.market_mean is not None:
        lines.append(f"Средняя по выборке {rubles(item.market_mean)}")
    rating = "нет данных" if item.seller_rating is None else f"{item.seller_rating:.2f} / 5"
    lines.append(f"Рейтинг продавца {rating}")
    lines.append(f"Подписка «{escape(subscription.name)}»")

    await bot.send_message(
        subscription.user_id, "\n".join(lines), parse_mode="HTML",
        link_preview_options=LinkPreviewOptions(is_disabled=True),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть объявление", url=item.url),
        ]]),
    )
