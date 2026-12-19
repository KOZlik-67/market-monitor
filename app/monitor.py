import asyncio
import logging
import time
from dataclasses import dataclass, field

from aiogram.exceptions import (
    TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError,
    TelegramRetryAfter, TelegramServerError,
)
from sqlalchemy import or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.analytics import market_stats, matches, suspected
from app.db import insert_for
from app.models import Item, SearchSchedule, Subscription, User
from app.notifications import notify
from app.sources.parser import MarketSource, SourceError

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    subscriptions: int = 0
    failed: int = 0
    pending: list[int] = field(default_factory=list)


async def record(sessions, subscription_ids, source_name, listings, *, manual_user=None):
    pending = []
    if not listings:
        return pending
    initial = market_stats(listings)
    clean = [item for item in listings if not suspected(item, initial)]
    stats = market_stats(clean)

    for subscription_id in subscription_ids:
        async with sessions.begin() as session:
            subscription = await session.get(Subscription, subscription_id)
            if subscription is None or not subscription.is_active:
                continue
            user = await session.get(User, subscription.user_id)
            if user is None or (manual_user is None and not user.is_active):
                continue
            if manual_user is not None and subscription.user_id != manual_user:
                continue

            for listing in listings:
                eligible = stats is not None and not suspected(listing, initial) and matches(subscription, listing)
                statement = insert_for(session, Item).values(
                    source=source_name, external_id=listing.external_id,
                    subscription_id=subscription_id, title=listing.title, description=listing.description,
                    price=listing.price, url=listing.url, seller_rating=listing.rating,
                    seller_reviews=listing.review_count, market_mean=stats.mean if stats else None,
                    discount_percent=stats.discount(listing.price) if stats else None,
                    notification_status="pending" if eligible else None,
                )
                candidate = statement.excluded
                await session.execute(statement.on_conflict_do_update(
                    index_elements=["subscription_id", "source", "external_id"],
                    set_={field: getattr(candidate, field) for field in (
                        "title", "description", "price", "url", "seller_rating", "seller_reviews",
                        "market_mean", "discount_percent", "notification_status",
                    )},
                    where=Item.notification_status.is_(None),
                ))
            if manual_user is not None:
                # Only deliver matches from the requested page, never an old backlog.
                eligible_ids = [
                    item.external_id for item in clean if matches(subscription, item)
                ]
                pending.extend(await session.scalars(
                    select(Item.id).where(
                        Item.subscription_id == subscription_id, Item.source == source_name,
                        Item.external_id.in_(eligible_ids), Item.notification_status == "pending",
                        Item.next_attempt_at <= int(time.time()),
                    ).order_by(Item.id)
                ))
    return pending


async def scheduled_searches(sessions, default_interval, now):
    async with sessions.begin() as session:
        rows = (await session.execute(
            select(Subscription.user_id, Subscription.id, Subscription.search_query_or_url,
                   SearchSchedule.interval_seconds)
            .join(User, Subscription.user_id == User.telegram_id)
            .outerjoin(SearchSchedule, User.telegram_id == SearchSchedule.user_id)
            .where(
                User.is_active.is_(True), Subscription.is_active.is_(True),
                or_(SearchSchedule.user_id.is_(None), SearchSchedule.next_run_at <= now),
            )
        )).all()
        due = {}
        for user_id, _, _, interval in rows:
            due[user_id] = now + (interval or default_interval)
        claimed = set()
        for user_id, deadline in due.items():
            statement = insert_for(session, SearchSchedule).values(user_id=user_id, next_run_at=deadline)
            result = await session.execute(statement.on_conflict_do_update(
                index_elements=["user_id"], set_={"next_run_at": deadline},
                where=SearchSchedule.next_run_at <= now,
            ).returning(SearchSchedule.user_id))
            if result.scalar_one_or_none() is not None:
                claimed.add(user_id)
        return [(sid, query) for uid, sid, query, _ in rows if uid in claimed]


async def collect(sessions, source: MarketSource, *, manual_user=None, subscription_id=None):
    if manual_user is None:
        rows = await scheduled_searches(sessions, source.settings.monitor_interval_seconds, int(time.time()))
    else:
        statement = select(Subscription.id, Subscription.search_query_or_url).where(
            Subscription.user_id == manual_user, Subscription.is_active.is_(True),
        )
        if subscription_id is not None:
            statement = statement.where(Subscription.id == subscription_id)
        async with sessions() as session:
            rows = (await session.execute(statement)).all()

    result = SearchResult(subscriptions=len(rows))
    searches: dict[str, list[int]] = {}
    for subscription_id, query in rows:
        searches.setdefault(query, []).append(subscription_id)

    async def fetch(query, ids):
        try:
            return ids, await source.fetch(query)
        except SourceError as exc:
            logger.warning("Source %s, subscriptions %s: %s", source.name, ids[:5], exc)
            result.failed += len(ids)
            return ids, []

    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(fetch(query, ids)) for query, ids in searches.items()]
        for completed in asyncio.as_completed(tasks):
            ids, listings = await completed
            try:
                result.pending.extend(await record(
                    sessions, ids, source.name, listings, manual_user=manual_user,
                ))
            except SQLAlchemyError:
                result.failed += len(ids)
                logger.exception("Could not save listings for subscriptions %s", ids[:5])
    return result


async def collect_periodically(sessions, source, settings):
    while True:
        try:
            await collect(sessions, source)
        except SQLAlchemyError:
            logger.exception("Could not read subscriptions")
        # This tick only checks local deadlines. The provider is contacted for due searches.
        await asyncio.sleep(min(5, settings.monitor_interval_seconds))


async def pending_ids(sessions, source_name):
    async with sessions() as session:
        return (await session.scalars(
            select(Item.id).join(Subscription, Item.subscription_id == Subscription.id)
            .join(User, Subscription.user_id == User.telegram_id)
            .where(
                Item.source == source_name, Item.notification_status == "pending",
                Item.next_attempt_at <= int(time.time()),
                Subscription.is_active.is_(True), User.is_active.is_(True),
            )
            .order_by(Item.id).limit(30)
        )).all()


async def deliver(bot, sessions, item_id: int, *, manual_user=None) -> int:
    async with sessions.begin() as session:
        now = int(time.time())
        # A manual search and the automatic sender may see the same pending item.
        claim = await session.execute(
            update(Item).where(
                Item.id == item_id, Item.notification_status == "pending",
                Item.next_attempt_at <= now,
            ).values(next_attempt_at=now + 90)
        )
        if not claim.rowcount:
            return 0
        permission = User.is_active.is_(True) if manual_user is None else User.telegram_id == manual_user
        row = (await session.execute(
            select(Item, Subscription).join(Subscription, Item.subscription_id == Subscription.id)
            .join(User, Subscription.user_id == User.telegram_id).where(
                Item.id == item_id, Item.notification_status == "pending",
                Subscription.is_active.is_(True), permission,
            )
        )).one_or_none()
        if row is None:
            await session.rollback()
            return 0
        item, subscription = row
        if not matches(subscription, item):
            item.notification_status = None
            return 0

    delay = 0
    status = "sent"
    try:
        await notify(bot, subscription, item)
    except TelegramRetryAfter as exc:
        delay, status = int(exc.retry_after) + 1, "pending"
    except (TelegramNetworkError, TelegramServerError):
        delay, status = 30, "pending"
        logger.warning("Telegram temporarily unavailable for item %s", item_id)
    except (TelegramForbiddenError, TelegramBadRequest):
        logger.warning("Telegram rejected item %s", item_id)
        status = "suppressed"

    async with sessions.begin() as session:
        current = await session.get(Item, item_id)
        if current is not None:
            current.notification_status = status
            current.next_attempt_at = int(time.time()) + delay
    return delay


async def deliver_periodically(bot, sessions, source_name):
    while True:
        try:
            for item_id in await pending_ids(sessions, source_name):
                delay = await deliver(bot, sessions, item_id)
                if delay:
                    await asyncio.sleep(delay)
                    break
                await asyncio.sleep(0.06)
        except SQLAlchemyError:
            logger.exception("Could not process notification queue")
        await asyncio.sleep(2)


async def run_monitor(bot, sessions, settings, source):
    async with asyncio.TaskGroup() as group:
        group.create_task(collect_periodically(sessions, source, settings))
        group.create_task(deliver_periodically(bot, sessions, source.name))
