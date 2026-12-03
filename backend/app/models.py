from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import Boolean, DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="user")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive)
    account: Mapped["TradingAccount"] = relationship(back_populates="user", uselist=False)


class TradingAccount(Base):
    __tablename__ = "trading_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    account_type: Mapped[str] = mapped_column(String(32), default="PAPER")
    balance: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=Decimal("10000"))
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=Decimal("0"))
    user: Mapped[User] = relationship(back_populates="account")


class LedgerEntry(Base):
    __tablename__ = "account_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id"), index=True)
    transaction_type: Mapped[str] = mapped_column(String(64))
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 2))
    balance_after: Mapped[Decimal] = mapped_column(Numeric(20, 2))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive)


class AccountAuditEntry(Base):
    __tablename__ = "account_audit_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id"), index=True)
    action: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    details: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive)


class Position(Base):
    __tablename__ = "simulated_positions"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(16), default="XAUUSD")
    direction: Mapped[str] = mapped_column(String(4))
    volume: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    entry_price: Mapped[Decimal] = mapped_column(Numeric(20, 5))
    stop_loss: Mapped[Decimal | None] = mapped_column(Numeric(20, 5), nullable=True)
    take_profit: Mapped[Decimal | None] = mapped_column(Numeric(20, 5), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="OPEN")
    execution_source: Mapped[str] = mapped_column(String(16), default="MANUAL")
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=Decimal("0"))
    commission: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=Decimal("0"))
    exit_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 5), nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PendingOrder(Base):
    __tablename__ = "pending_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(16), default="XAUUSD")
    direction: Mapped[str] = mapped_column(String(4))
    volume: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    limit_price: Mapped[Decimal] = mapped_column(Numeric(20, 5))
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    execution_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 5), nullable=True)
    position_id: Mapped[int | None] = mapped_column(ForeignKey("simulated_positions.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class BotInstance(Base):
    __tablename__ = "bot_instances"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id"), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    strategy: Mapped[str] = mapped_column(String(64), default="Trend-following demo")
    status_message: Mapped[str] = mapped_column(String(255), default="Running in paper mode")
    last_trade_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AdminAuditEntry(Base):
    __tablename__ = "admin_audit_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[int] = mapped_column()
    action: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(500))
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive)
