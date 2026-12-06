"""Table definitions (SQLAlchemy 2.0 declarative style).

books          one row per product, identified by its unique URL
price_history  one row each time a book is first seen or its price changes
load_runs      audit log: one row per loader run, with counts and status
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (Boolean, CheckConstraint, DateTime, Float, ForeignKey,
                        Index, Integer, String, Text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class LoadRun(Base):
    __tablename__ = "load_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(500), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(10), nullable=False)       # running|success|failed
    rows_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[Optional[str]] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("status IN ('running', 'success', 'failed')", name="ck_runs_status"),
    )


class Book(Base):
    __tablename__ = "books"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)  # natural key
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    rating: Mapped[Optional[int]] = mapped_column(Integer)
    in_stock: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_band: Mapped[str] = mapped_column(String(10), nullable=False)
    first_seen: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    price_history: Mapped[list["PriceHistory"]] = relationship(
        back_populates="book", cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_books_price_nonneg"),
        CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5", name="ck_books_rating_range"),
        CheckConstraint("price_band IN ('budget', 'mid', 'premium')", name="ck_books_price_band"),
        Index("ix_books_rating", "rating"),
        Index("ix_books_price_band", "price_band"),
    )


class PriceHistory(Base):
    __tablename__ = "price_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    book_id: Mapped[int] = mapped_column(
        ForeignKey("books.id", ondelete="CASCADE"), nullable=False, index=True)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    load_run_id: Mapped[int] = mapped_column(ForeignKey("load_runs.id"), nullable=False)

    book: Mapped["Book"] = relationship(back_populates="price_history")

    __table_args__ = (CheckConstraint("price >= 0", name="ck_history_price_nonneg"),)
