from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index,
    Numeric, String, Text, UniqueConstraint, func, text, true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class MenuMessage(Base):
    __tablename__ = "menu_messages"

    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger)


class User(Base):
    __tablename__ = "users"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    username: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())


class SearchSchedule(Base):
    __tablename__ = "search_schedules"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.telegram_id", ondelete="CASCADE"), primary_key=True, autoincrement=False,
    )
    interval_seconds: Mapped[int | None]
    next_run_at: Mapped[int] = mapped_column(BigInteger, default=0)


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("min_price IS NULL OR min_price >= 0"),
        CheckConstraint("max_price IS NULL OR max_price >= 0"),
        CheckConstraint("min_price IS NULL OR max_price IS NULL OR min_price <= max_price"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.telegram_id", ondelete="CASCADE"), index=True,
    )
    name: Mapped[str] = mapped_column(String(120))
    search_query_or_url: Mapped[str] = mapped_column(Text)
    min_price: Mapped[int | None] = mapped_column(BigInteger)
    max_price: Mapped[int | None] = mapped_column(BigInteger)
    stop_words: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())


class Item(Base):
    __tablename__ = "items"
    __table_args__ = (
        UniqueConstraint("subscription_id", "source", "external_id"),
        CheckConstraint("price > 0"),
        CheckConstraint("seller_rating IS NULL OR seller_rating BETWEEN 0 AND 5"),
        CheckConstraint("notification_status IN ('pending', 'sent', 'suppressed')"),
        Index("ix_items_pending", "notification_status", "next_attempt_at", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str] = mapped_column(String(160))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[int] = mapped_column(BigInteger)
    url: Mapped[str] = mapped_column(Text)
    seller_rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    seller_reviews: Mapped[int | None]
    market_mean: Mapped[int | None] = mapped_column(BigInteger)
    discount_percent: Mapped[int | None]
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    notification_status: Mapped[str | None] = mapped_column(String(12))
    next_attempt_at: Mapped[int] = mapped_column(BigInteger, default=0)
