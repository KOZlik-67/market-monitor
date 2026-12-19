from decimal import Decimal
from hashlib import sha256

from app.sources.listing import Listing


def demo_listings(query: str) -> list[Listing]:
    digest = sha256(query.casefold().encode()).hexdigest()[:16]
    return [
        Listing(
            f"{digest}-{index}", f"[Демо] {query} · вариант {index}", price * 100,
            "https://example.com/", "Тестовое объявление", Decimal(rating), reviews,
        )
        for index, (price, rating, reviews) in enumerate(
            [(10000, "4.8", 10), (11000, "5.0", 8), (10500, "4.5", 91),
             (7500, "4.9", 7), (2500, "4.7", 0), (6000, "2.5", 3)], start=1,
        )
    ]
