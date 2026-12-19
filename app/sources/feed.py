from app.sources.listing import Listing, parse_listing
from app.sources.parser import SourceError, Transport


async def fetch_feed(settings, transport: Transport, query: str) -> list[Listing]:
    data = await transport.get(settings.feed_url, params={"q": query})
    rows = data.get("items")
    if not isinstance(rows, list):
        raise SourceError("feed response has no items array")
    results = {}
    for row in rows:
        item = parse_listing(row) if isinstance(row, dict) else None
        if item:
            results.setdefault(item.external_id, item)
    return list(results.values())
