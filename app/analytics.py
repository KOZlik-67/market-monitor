from dataclasses import dataclass
from decimal import Decimal
from statistics import median
import re
import unicodedata

from app.sources.listing import Listing


@dataclass(frozen=True)
class MarketStats:
    median: Decimal
    mean: int
    count: int

    def discount(self, price: int) -> int | None:
        if self.count >= 3 and price * 100 <= self.median * 85:
            return int((self.median - price) * 100 // self.median)
        return None


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").split())


def contains_stop_words(stop_words: str, title: str, description: str) -> bool:
    fields = [normalize(title), normalize(description)]
    for word in map(normalize, stop_words.split(",")):
        if word:
            pattern = re.compile(r"(?<!\w)" + re.escape(word) + r"(?!\w)")
            if any(pattern.search(field) for field in fields):
                return True
    return False


def market_stats(listings: list[Listing]) -> MarketStats | None:
    prices = [Decimal(item.price) for item in listings]
    if not prices:
        return None
    return MarketStats(median(prices), round(sum(prices) / len(prices)), len(prices))


def suspected(item: Listing, stats: MarketStats) -> bool:
    return (
        (item.rating is not None and item.rating < Decimal("3.5"))
        or (item.review_count == 0 and stats.count >= 3 and item.price * 2 <= stats.median)
    )


def matches(subscription, item) -> bool:
    if subscription.min_price is not None and item.price < subscription.min_price:
        return False
    if subscription.max_price is not None and item.price > subscription.max_price:
        return False
    return not contains_stop_words(subscription.stop_words, item.title, item.description)
