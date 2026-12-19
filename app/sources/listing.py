from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Listing:
    external_id: str
    title: str
    price: int
    url: str
    description: str = ""
    rating: Decimal | None = None
    review_count: int | None = None


def https_host(value: str) -> str | None:
    try:
        if any(character.isspace() or character in "\\<>" for character in value):
            return None
        url = urlsplit(value)
        if url.scheme == "https" and not url.username and not url.password and url.port in (None, 443):
            return url.hostname
    except ValueError:
        pass
    return None


def parse_listing(data: dict, avito: bool = False) -> Listing | None:
    try:
        url, title = str(data["url"]), str(data["title"] or "").strip()[:300]
        host = https_host(url)
        identifier = str(data["id"] or "").strip()
        if not host or not title or not identifier or len(identifier) > 160 or len(url) > 2000:
            return None
        if data.get("currency", "RUB") != "RUB":
            return None
        if avito and host not in {"avito.ru", "www.avito.ru", "m.avito.ru"}:
            return None
        price = Decimal(str(data["price"])) * 100
        if not price.is_finite() or not 1 <= price <= 10**14 or price % 1:
            return None
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return None

    seller = data.get("seller")
    seller = seller if isinstance(seller, dict) else {}
    rating = None
    try:
        raw = Decimal(str(seller.get("rating", data.get("seller_rating"))))
        if raw.is_finite() and 0 <= raw <= 5:
            rating = raw.quantize(Decimal("0.01"))
    except InvalidOperation:
        pass

    reviews = seller.get("reviews_count", data.get("seller_reviews"))
    if reviews is None:
        words = str(seller.get("reviews_text") or "").casefold()
        prefix = words.split("отзыв", 1)[0].replace(" ", "").replace("\xa0", "").replace("\u202f", "")
        if "нет отзыв" in words or "без отзыв" in words:
            reviews = 0
        elif prefix.isdecimal() and len(prefix) <= 8:
            reviews = int(prefix)
    if type(reviews) is not int or not 0 <= reviews < 10**8:
        reviews = None

    return Listing(identifier, title, int(price), url, str(data.get("description") or "")[:4000], rating, reviews)
