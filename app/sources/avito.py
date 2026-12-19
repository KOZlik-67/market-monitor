from app.sources.listing import Listing, parse_listing
from app.sources.parser import SourceError, Transport

SEARCH_URL = "https://api.api.sh/avito/v1/search"


async def fetch_avito(settings, transport: Transport, query: str) -> list[Listing]:
    params = {"url" if "://" in query else "q": query, "sort": "newest", "page": 1}
    headers = {"x-api-key": settings.avito_api_key.get_secret_value()}
    results = {}
    for _ in range(settings.avito_max_pages):
        data = await transport.get(SEARCH_URL, params=params, headers=headers)
        rows = data.get("listings")
        if not isinstance(rows, list):
            raise SourceError("Avito response has no listings array")
        for row in rows:
            item = parse_listing(row, avito=True) if isinstance(row, dict) else None
            if item:
                results.setdefault(item.external_id, item)
        next_page = data.get("next_page")
        if type(next_page) is not int or not params["page"] < next_page <= 100:
            break
        params["page"] = next_page
    return list(results.values())
