import asyncio
import concurrent.futures
import hashlib
import hmac
import json
import logging
import os
import random
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from uuid import uuid4

import jwt
from fastapi import FastAPI, Header, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import SessionLocal, init_db
from app.models import AccountAuditEntry, AdminAuditEntry, BotInstance, LedgerEntry, PendingOrder, Position, TradingAccount, User
from app.trading_bot import (
    BOT_ABSOLUTE_MAX_HOLD_SECONDS,
    BOT_TARGET_BASKET,
    adjusted_bot_pnl,
    as_naive_utc,
    bot_hold_duration_seconds,
    bot_profit_target_price,
    confirmed_momentum_signal,
    entry_batch_size,
    held_duration,
    momentum_change,
    momentum_signal,
    random_bot_profit_target,
    position_exit_reason,
    trend_confirmed_scalping_signal,
    trend_position_exit_reason,
)

JWT_SECRET = os.getenv("JWT_SECRET", "development-only-change-me")
CONTRACT_SIZE = Decimal(os.getenv("XAUUSD_CONTRACT_SIZE", "100"))
SLIPPAGE = Decimal(os.getenv("XAUUSD_SLIPPAGE", "0.10"))
COMMISSION_PER_LOT = Decimal(os.getenv("XAUUSD_COMMISSION", "1.00"))
# Live-pips reference uses equal 0.50 lots so each gold pip visibly moves the counter.
BOT_VOLUME = Decimal(os.getenv("BOT_VOLUME", "0.50"))
BOT_MAX_OPEN_POSITIONS = min(max(int(os.getenv("BOT_MAX_OPEN_POSITIONS", "5")), 1), 5)
BOT_MIN_MOMENTUM = Decimal(os.getenv("BOT_MIN_MOMENTUM", "0.02"))
BOT_MIN_TREND_GAP = Decimal(os.getenv("BOT_MIN_TREND_GAP", "0.05"))
BOT_MIN_TREND_MOVE = Decimal(os.getenv("BOT_MIN_TREND_MOVE", "0.08"))
BOT_MAX_SPREAD = Decimal(os.getenv("BOT_MAX_SPREAD", "0.40"))
BOT_ADD_COOLDOWN_SECONDS = int(os.getenv("BOT_ADD_COOLDOWN_SECONDS", "0"))
BOT_STOP_DISTANCE = Decimal(os.getenv("BOT_STOP_DISTANCE", "0.80"))
BOT_COOLDOWN_SECONDS = int(os.getenv("BOT_COOLDOWN_SECONDS", "0"))
BOT_MAX_IDLE_SECONDS = int(os.getenv("BOT_MAX_IDLE_SECONDS", "0"))
# Match the live-pips reference: stack equal lots and flip them within seconds.
BOT_MIN_HOLD_SECONDS = 2
BOT_MAX_HOLD_SECONDS = 10
BOT_SCALE_PRICE_STEP = Decimal(os.getenv("BOT_SCALE_PRICE_STEP", "0.02"))
BOT_LOGIC_VERSION = "live-pips-instant-v7.2-responsive"
if BOT_COOLDOWN_SECONDS > BOT_MAX_IDLE_SECONDS:
    raise ValueError("Bot re-entry cooldown cannot exceed the maximum idle window")
BOT_DAILY_LOSS_PERCENT = Decimal(os.getenv("BOT_DAILY_LOSS_PERCENT", "0.01"))
DEMO_TICK_INTERVAL_SECONDS = float(os.getenv("DEMO_TICK_INTERVAL_SECONDS", "0.05"))
# Keep bot cycles slower than quote ticks so Supabase/session slots stay free for the app.
BOT_TICK_INTERVAL_SECONDS = float(os.getenv("BOT_TICK_INTERVAL_SECONDS", "1.0"))
PENDING_ORDER_INTERVAL_SECONDS = float(os.getenv("PENDING_ORDER_INTERVAL_SECONDS", "1.5"))
BOT_ACTIVE_ACCOUNT_TTL_SECONDS = float(os.getenv("BOT_ACTIVE_ACCOUNT_TTL_SECONDS", "180"))
BOT_MAX_ACCOUNTS_PER_CYCLE = min(max(int(os.getenv("BOT_MAX_ACCOUNTS_PER_CYCLE", "5")), 1), 40)
# Dedicated workers so bot/pending DB cycles cannot exhaust uvicorn's default threadpool
# (that starvation made /api/auth/demo and /api/account hang while /api/health stayed up).
_db_worker_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="db-worker")
_db_worker_lock = threading.Lock()
MARGIN_RATE = Decimal(os.getenv("XAUUSD_MARGIN_RATE", "0.01"))
quote_subscribers: list[asyncio.Queue] = []
latest_quote_payload: dict | None = None
account_event_subscribers: dict[int, set[asyncio.Queue]] = {}
account_event_loop: asyncio.AbstractEventLoop | None = None
# Accounts that recently opened the app — bot only trades these (+ open baskets).
active_trading_accounts: dict[int, float] = {}
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,https://localhost,capacitor://localhost,https://mt5-web-1edu.onrender.com",
    ).split(",")
    if origin.strip()
]
# Cover Render preview/static hostnames even if CORS_ORIGINS env is stale.
CORS_ORIGIN_REGEX = os.getenv(
    "CORS_ORIGIN_REGEX",
    r"https://.*\.onrender\.com|http://localhost:\d+|https://localhost|capacitor://localhost",
)

app = FastAPI(title="Meta Trader Ghost", version="0.1.0")
logger = logging.getLogger("aurum.paper_bot")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

mid_price = Decimal("3573.48")
recent_prices: deque[Decimal] = deque(maxlen=30)

# Major FX (+ gold) demonstration books. XAUUSD stays the paper-trading symbol.
MARKET_SPECS: dict[str, dict] = {
    "EURUSD": {"mid": Decimal("1.08415"), "spread": Decimal("0.00008"), "digits": 5, "pip": Decimal("0.0001"), "tick": Decimal("0.00004")},
    "GBPUSD": {"mid": Decimal("1.27342"), "spread": Decimal("0.00010"), "digits": 5, "pip": Decimal("0.0001"), "tick": Decimal("0.00005")},
    "USDJPY": {"mid": Decimal("149.852"), "spread": Decimal("0.008"), "digits": 3, "pip": Decimal("0.01"), "tick": Decimal("0.012")},
    "USDCHF": {"mid": Decimal("0.88721"), "spread": Decimal("0.00010"), "digits": 5, "pip": Decimal("0.0001"), "tick": Decimal("0.00004")},
    "AUDUSD": {"mid": Decimal("0.65738"), "spread": Decimal("0.00012"), "digits": 5, "pip": Decimal("0.0001"), "tick": Decimal("0.00005")},
    "USDCAD": {"mid": Decimal("1.42275"), "spread": Decimal("0.00012"), "digits": 5, "pip": Decimal("0.0001"), "tick": Decimal("0.00005")},
    "NZDUSD": {"mid": Decimal("0.59864"), "spread": Decimal("0.00014"), "digits": 5, "pip": Decimal("0.0001"), "tick": Decimal("0.00005")},
    "EURJPY": {"mid": Decimal("162.417"), "spread": Decimal("0.012"), "digits": 3, "pip": Decimal("0.01"), "tick": Decimal("0.015")},
    "GBPJPY": {"mid": Decimal("209.395"), "spread": Decimal("0.016"), "digits": 3, "pip": Decimal("0.01"), "tick": Decimal("0.018")},
    # Tight gold spread so 0.50-lot counters move in ~0.50 steps like the live-pips video.
    "XAUUSD": {"mid": mid_price, "spread": Decimal("0.02"), "digits": 2, "pip": Decimal("0.01"), "tick": Decimal("0.01")},
}
market_books: dict[str, dict] = {
    symbol: {
        "mid": spec["mid"],
        "day_open": spec["mid"],
        "day_high": spec["mid"],
        "day_low": spec["mid"],
        "direction": 1,
        "history": deque([spec["mid"]] * 24, maxlen=48),
    }
    for symbol, spec in MARKET_SPECS.items()
}
recent_prices.extend(market_books["XAUUSD"]["history"])


def utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AuthRequest(BaseModel):
    email: str
    password: str
    name: str = "Demo Trader"


class TradeRequest(BaseModel):
    direction: Literal["BUY", "SELL"]
    volume: Decimal = Field(gt=0, le=100)
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None


class PendingOrderRequest(BaseModel):
    direction: Literal["BUY", "SELL"]
    volume: Decimal = Field(gt=0, le=100)
    limit_price: Decimal = Field(gt=0)


class LedgerRequest(BaseModel):
    amount: Decimal = Field(gt=0)
    idempotency_key: str


class AccountTransactionRequest(BaseModel):
    transaction_type: Literal["TOP_UP", "DEDUCTION", "WITHDRAWAL"]
    amount: Decimal = Field(gt=0, max_digits=20, decimal_places=2)
    idempotency_key: str = Field(min_length=8, max_length=128)
    reason: str = Field(default="", max_length=500)


class BotControlRequest(BaseModel):
    enabled: bool


class BalanceAdjustmentRequest(BaseModel):
    direction: Literal["ADD", "SUBTRACT"]
    amount: Decimal = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)


class HistoryEditRequest(BaseModel):
    direction: Literal["BUY", "SELL"]
    volume: Decimal = Field(gt=0, le=100)
    entry_price: Decimal = Field(gt=0)
    exit_price: Decimal = Field(gt=0)
    commission: Decimal = Field(ge=0)
    net_pnl: Decimal
    opened_at: datetime
    closed_at: datetime
    reason: str = Field(min_length=1, max_length=500)


def db_session() -> Session:
    return SessionLocal()


def password_hash(password: str) -> str:
    salt = os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$", 1)
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120000).hex()
        return hmac.compare_digest(digest, candidate)
    except ValueError:
        return False


def create_token(user_id: int) -> str:
    payload = {"sub": str(user_id), "exp": datetime.now(timezone.utc) + timedelta(days=7)}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def current_user(authorization: str | None) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        payload = jwt.decode(authorization[7:], JWT_SECRET, algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    db = db_session()
    try:
        user = db.get(User, user_id)
        if not user or not user.active:
            raise HTTPException(status_code=401, detail="Account unavailable")
        # Detach while the session is open so later attribute access cannot lazy-load.
        db.expunge(user)
        return user
    finally:
        db.close()


def require_admin(authorization: str | None) -> User:
    user = current_user(authorization)
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def normalize_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def admin_position_snapshot(position: Position) -> dict:
    return {
        "direction": position.direction,
        "volume": str(position.volume),
        "entryPrice": str(position.entry_price),
        "exitPrice": str(position.exit_price) if position.exit_price is not None else None,
        "commission": str(position.commission),
        "netPnl": str(position.realized_pnl),
        "openedAt": position.opened_at.isoformat() if position.opened_at else None,
        "closedAt": position.closed_at.isoformat() if position.closed_at else None,
    }


def create_admin_audit(
    admin: User,
    account_id: int,
    entity_type: str,
    entity_id: int,
    action: str,
    reason: str,
    before: dict,
    after: dict,
) -> AdminAuditEntry:
    return AdminAuditEntry(
        admin_user_id=admin.id,
        account_id=account_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        reason=reason,
        before_json=json.dumps(before, sort_keys=True),
        after_json=json.dumps(after, sort_keys=True),
    )


def _quantize_price(value: Decimal, digits: int) -> Decimal:
    quant = Decimal("1").scaleb(-digits)
    return value.quantize(quant, rounding=ROUND_HALF_UP)


def quote_for(symbol: str = "XAUUSD") -> dict:
    spec = MARKET_SPECS[symbol]
    book = market_books[symbol]
    mid = book["mid"] if symbol != "XAUUSD" else mid_price
    spread = spec["spread"]
    digits = int(spec["digits"])
    pip = spec["pip"]
    bid = _quantize_price(mid - spread / 2, digits)
    ask = _quantize_price(mid + spread / 2, digits)
    change_pct = ((mid - book["day_open"]) / book["day_open"]) * Decimal("100")
    spread_points = int((spread / pip).to_integral_value(rounding=ROUND_HALF_UP))
    history = [str(_quantize_price(price, digits)) for price in book["history"]]
    return {
        "symbol": symbol,
        "bid": str(bid),
        "ask": str(ask),
        "mid": str(_quantize_price(mid, digits)),
        "spread": str(_quantize_price(spread, digits)),
        "spreadPoints": spread_points,
        "digits": digits,
        "changePercent": str(change_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "dayHigh": str(_quantize_price(book["day_high"], digits)),
        "dayLow": str(_quantize_price(book["day_low"], digits)),
        "history": history,
        "provider": "DEMONSTRATION",
        "mode": "DEMONSTRATION DATA",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "marketTimestamp": datetime.now(timezone.utc).isoformat(),
        "connected": True,
    }


def quote() -> dict:
    return quote_for("XAUUSD")


def all_quotes() -> list[dict]:
    return [quote_for(symbol) for symbol in MARKET_SPECS]


def tick_market_books() -> None:
    """Advance each book in discrete pip/point steps like a normal trading terminal."""
    global mid_price
    for symbol, spec in MARKET_SPECS.items():
        book = market_books[symbol]
        pip = spec["pip"]
        digits = int(spec["digits"])
        # Keep gold ticking almost every frame so position counters visibly move.
        roll = random.random()
        if symbol == "XAUUSD":
            if roll < 0.02:
                steps = 0
            elif roll < 0.78:
                steps = 1
            elif roll < 0.94:
                steps = 2
            else:
                steps = 3
            flip_chance = 0.07
        else:
            if roll < 0.08:
                steps = 0
            elif roll < 0.82:
                steps = 1
            elif roll < 0.95:
                steps = 2
            else:
                steps = 3
            flip_chance = 0.045
        # Persist direction most of the time so prices drift smoothly instead of flicker.
        if random.random() < flip_chance:
            book["direction"] *= -1
        delta = pip * steps * book["direction"]
        # Mild pull toward the session open so books don't runaway.
        pull = (spec["mid"] - book["mid"]) * Decimal("0.0025")
        next_mid = _quantize_price(
            max(spec["mid"] * Decimal("0.5"), book["mid"] + delta + pull),
            digits,
        )
        book["mid"] = next_mid
        book["day_high"] = max(book["day_high"], next_mid)
        book["day_low"] = min(book["day_low"], next_mid)
        book["history"].append(next_mid)
        if symbol == "XAUUSD":
            mid_price = next_mid
            recent_prices.append(next_mid)


def build_quote_payload() -> dict:
    payload = quote()
    payload["quotes"] = all_quotes()
    return payload


async def publish_quote_payload(payload: dict) -> None:
    global latest_quote_payload
    latest_quote_payload = payload
    stale: list[asyncio.Queue] = []
    for queue in quote_subscribers:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            stale.append(queue)
    for queue in stale:
        if queue in quote_subscribers:
            quote_subscribers.remove(queue)


def money_value(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def notify_account_changed(account_id: int) -> None:
    loop = account_event_loop
    if loop is None or loop.is_closed():
        return

    def publish() -> None:
        for queue in account_event_subscribers.get(account_id, set()):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait({"type": "account_updated"})
            except asyncio.QueueFull:
                logger.warning("Account event queue is full for account %s", account_id)

    loop.call_soon_threadsafe(publish)


def account_event_signatures(account_ids: list[int]) -> dict[int, tuple[int, int, str]]:
    if not account_ids:
        return {}
    db = db_session()
    try:
        latest_ledger_ids = dict(db.query(
            LedgerEntry.account_id,
            func.max(LedgerEntry.id),
        ).filter(LedgerEntry.account_id.in_(account_ids)).group_by(LedgerEntry.account_id).all())
        position_rows = db.query(
            Position.account_id,
            func.max(Position.id),
            func.max(Position.closed_at),
        ).filter(Position.account_id.in_(account_ids)).group_by(Position.account_id).all()
        latest_positions = {
            row[0]: (row[1] or 0, row[2].isoformat() if row[2] else "")
            for row in position_rows
        }
        return {
            account_id: (
                latest_ledger_ids.get(account_id) or 0,
                latest_positions.get(account_id, (0, ""))[0],
                latest_positions.get(account_id, (0, ""))[1],
            )
            for account_id in account_ids
        }
    finally:
        db.close()


def mark_account_active(account_id: int) -> None:
    active_trading_accounts[account_id] = time.monotonic()


def live_active_account_ids(max_age: float = BOT_ACTIVE_ACCOUNT_TTL_SECONDS) -> set[int]:
    now = time.monotonic()
    stale = [account_id for account_id, seen_at in active_trading_accounts.items() if now - seen_at > max_age]
    for account_id in stale:
        active_trading_accounts.pop(account_id, None)
    return set(active_trading_accounts)


async def account_event_worker() -> None:
    previous: dict[int, tuple[int, int, str]] = {}
    while True:
        await asyncio.sleep(2)
        try:
            watched = sorted(account_event_subscribers.keys())
            if not watched:
                previous = {}
                continue
            current = await asyncio.to_thread(account_event_signatures, watched)
            for account_id, signature in current.items():
                if account_id in previous and previous[account_id] != signature:
                    notify_account_changed(account_id)
            previous = current
        except Exception:
            logger.exception("Could not poll the shared ledger for account events")


def position_mark_to_market(
    position: Position,
    bid: Decimal,
    ask: Decimal,
    *,
    include_exit_slippage: bool = True,
    apply_bot_multiplier: bool = False,
) -> Decimal:
    if include_exit_slippage:
        exit_price = bid - SLIPPAGE if position.direction == "BUY" else ask + SLIPPAGE
    else:
        # Scale-in readiness ignores exit slippage so a small favorable move can unlock adds.
        exit_price = bid if position.direction == "BUY" else ask
    raw_pnl = (
        (exit_price - position.entry_price)
        if position.direction == "BUY"
        else (position.entry_price - exit_price)
    ) * position.volume * CONTRACT_SIZE
    pnl = money_value(raw_pnl - position.commission)
    if apply_bot_multiplier and position.execution_source == "BOT":
        return adjusted_bot_pnl(pnl)
    return pnl


def position_stop_risk(position: Position) -> Decimal:
    stop_distance = (
        abs(position.entry_price - position.stop_loss)
        if position.stop_loss is not None
        else BOT_STOP_DISTANCE
    )
    return (
        (stop_distance + SLIPPAGE) * position.volume * CONTRACT_SIZE
        + position.commission
    )


def create_virtual_close(
    db: Session,
    account: TradingAccount,
    position: Position,
    reason: str,
    bot: BotInstance | None = None,
) -> Decimal:
    if position.status != "OPEN":
        return position.realized_pnl
    if position.status != "OPEN":
        return position.realized_pnl or Decimal("0")
    current = quote()
    bid = Decimal(current["bid"])
    ask = Decimal(current["ask"])
    if bot is not None and reason == "take_profit" and position.take_profit is not None:
        exit_price = (
            position.take_profit - SLIPPAGE
            if position.direction == "BUY"
            else position.take_profit + SLIPPAGE
        )
    else:
        exit_price = bid - SLIPPAGE if position.direction == "BUY" else ask + SLIPPAGE
    raw_pnl = (
        (exit_price - position.entry_price)
        if position.direction == "BUY"
        else (position.entry_price - exit_price)
    ) * position.volume * CONTRACT_SIZE
    pnl = money_value(raw_pnl - position.commission)
    if bot is not None or position.execution_source == "BOT":
        pnl = adjusted_bot_pnl(pnl)
    position.status = "CLOSED"
    position.exit_price = exit_price
    position.realized_pnl = pnl
    position.closed_at = utc_now_naive()
    account.balance += pnl
    account.realized_pnl += pnl
    db.add(LedgerEntry(
        account_id=account.id,
        transaction_type="SIMULATED TRADE PROFIT" if pnl >= 0 else "SIMULATED TRADE LOSS",
        amount=pnl,
        balance_after=account.balance,
        idempotency_key=f"position-close-{position.id}",
    ))
    if bot is not None:
        remaining_open = db.query(Position).filter(
            Position.account_id == account.id,
            Position.status == "OPEN",
            Position.id != position.id,
            Position.execution_source == "BOT",
        ).count()
        # Only pause re-entry once the basket is flat so scale-ins stay in quick succession.
        if remaining_open == 0:
            bot.cooldown_until = utc_now_naive() + timedelta(seconds=BOT_COOLDOWN_SECONDS)
        if bot.enabled:
            bot.status_message = f"Position closed by {reason.replace('_', ' ')}"
    return pnl


def ensure_bot_instances() -> None:
    """Create missing bot rows only — never re-enable every historical demo account."""
    db = db_session()
    try:
        missing_accounts = (
            db.query(TradingAccount)
            .outerjoin(BotInstance, BotInstance.account_id == TradingAccount.id)
            .filter(BotInstance.id.is_(None))
            .limit(200)
            .all()
        )
        for account in missing_accounts:
            db.add(BotInstance(account_id=account.id, enabled=True, strategy="Trend-following demo"))
        db.commit()
    finally:
        db.close()


def backfill_ledger_opening_balances() -> None:
    db = db_session()
    try:
        # Cap startup work so historical demo accounts cannot pin the DB on every deploy.
        accounts = db.query(TradingAccount).order_by(TradingAccount.id.desc()).limit(100).all()
        for account in accounts:
            opening = db.query(LedgerEntry).filter(
                LedgerEntry.account_id == account.id,
                LedgerEntry.transaction_type == "SIMULATED OPENING BALANCE",
            ).first()
            if opening is not None:
                continue
            recorded_changes = db.query(
                func.coalesce(func.sum(LedgerEntry.amount), Decimal("0")),
            ).filter(LedgerEntry.account_id == account.id).scalar() or Decimal("0")
            opening_amount = money_value(account.balance - recorded_changes)
            db.add(LedgerEntry(
                account_id=account.id,
                transaction_type="SIMULATED OPENING BALANCE",
                amount=opening_amount,
                balance_after=account.balance,
                idempotency_key=f"opening-balance-{account.id}",
            ))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def hard_reset_open_positions(*, account_id: int | None = None) -> dict:
    """Force-close open tickets and clear bot cooldown so a stuck trade cannot freeze trading."""
    db = db_session()
    closed = 0
    accounts_reset = 0
    notify_after_commit: set[int] = set()
    try:
        if account_id is not None:
            accounts = db.query(TradingAccount).filter(TradingAccount.id == account_id).all()
        else:
            open_ids = {
                row[0]
                for row in db.query(Position.account_id).filter(Position.status == "OPEN").distinct().all()
            }
            accounts = db.query(TradingAccount).filter(TradingAccount.id.in_(open_ids)).all() if open_ids else []
        for account in accounts:
            bot = db.query(BotInstance).filter(BotInstance.account_id == account.id).first()
            open_positions = db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "OPEN",
            ).all()
            for position in open_positions:
                create_virtual_close(db, account, position, "startup_reset", bot)
                closed += 1
            if open_positions:
                notify_after_commit.add(account.id)
            if bot is not None:
                bot.enabled = True
                bot.cooldown_until = None
                bot.status_message = (
                    f"Hard reset cleared {len(open_positions)} open position(s) [{BOT_LOGIC_VERSION}]"
                )
            accounts_reset += 1
        db.commit()
        for changed_account_id in notify_after_commit:
            notify_account_changed(changed_account_id)
        return {"closed": closed, "accounts": accounts_reset}
    except Exception:
        db.rollback()
        logger.exception("Hard reset of open positions failed")
        raise
    finally:
        db.close()


def process_bot_cycle() -> None:
    if len(recent_prices) < 6:
        return
    now = utc_now_naive()
    current = quote()
    bid = Decimal(current["bid"])
    ask = Decimal(current["ask"])
    prices = list(recent_prices)
    confirmed_direction = trend_confirmed_scalping_signal(
        prices,
        BOT_MIN_MOMENTUM,
        BOT_MIN_TREND_GAP,
        BOT_MIN_TREND_MOVE,
    )
    db = db_session()
    notify_after_commit: set[int] = set()
    try:
        open_account_ids = {
            row[0]
            for row in db.query(Position.account_id).filter(Position.status == "OPEN").distinct().all()
        }
        # Never scan every demo bot — that saturates Supabase and freezes /api/health for the app.
        priority_ids = list(open_account_ids | live_active_account_ids())[:BOT_MAX_ACCOUNTS_PER_CYCLE]
        if not priority_ids:
            return
        instances = (
            db.query(BotInstance)
            .filter(
                BotInstance.enabled.is_(True),
                BotInstance.account_id.in_(priority_ids),
            )
            .all()
        )
        for bot in instances:
            account = db.get(TradingAccount, bot.account_id)
            if account is None:
                continue
            open_positions = db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "OPEN",
            ).all()
            live_momentum = momentum_signal(prices, BOT_MIN_MOMENTUM)
            for position in list(open_positions):
                if position.execution_source != "BOT":
                    if position.stop_loss is None:
                        position.stop_loss = (
                            position.entry_price - BOT_STOP_DISTANCE
                            if position.direction == "BUY"
                            else position.entry_price + BOT_STOP_DISTANCE
                        )
                    exit_reason = trend_position_exit_reason(
                        position.direction,
                        bid,
                        ask,
                        position.stop_loss,
                        position.take_profit,
                        None,
                    )
                    if exit_reason in {"stop_loss", "take_profit"}:
                        create_virtual_close(db, account, position, exit_reason)
                        notify_after_commit.add(account.id)
                    continue
                min_hold = timedelta(seconds=BOT_MIN_HOLD_SECONDS)
                held_for = held_duration(position.opened_at, now)
                try:
                    # Immediate kill switch for tickets that somehow survived past the hard cap.
                    if held_for >= timedelta(seconds=BOT_ABSOLUTE_MAX_HOLD_SECONDS):
                        create_virtual_close(db, account, position, "timeout", bot)
                        notify_after_commit.add(account.id)
                        continue
                    reason = position_exit_reason(
                        position.direction,
                        bid,
                        ask,
                        position.stop_loss,
                        position.take_profit,
                        position.opened_at,
                        now,
                        timedelta(seconds=bot_hold_duration_seconds(
                            position.id,
                            BOT_MIN_HOLD_SECONDS,
                            BOT_MAX_HOLD_SECONDS,
                        )),
                        min_duration=min_hold,
                    )
                    # After the short floor, allow trend/TP exits; absolute max hold is enforced inside position_exit_reason.
                    if reason is None and held_for >= min_hold:
                        reason = trend_position_exit_reason(
                            position.direction,
                            bid,
                            ask,
                            position.stop_loss,
                            position.take_profit,
                            confirmed_direction,
                        )
                    # Flip as soon as momentum turns — avoids SELL-only baskets that hang until timeout.
                    if (
                        reason is None
                        and held_for >= min_hold
                        and live_momentum is not None
                        and live_momentum != position.direction
                    ):
                        reason = "trend_reversal"
                    if reason:
                        create_virtual_close(db, account, position, reason, bot)
                        notify_after_commit.add(account.id)
                except Exception:
                    logger.exception("Failed to evaluate/close bot position %s; forcing reset close", position.id)
                    try:
                        create_virtual_close(db, account, position, "startup_reset", bot)
                        notify_after_commit.add(account.id)
                    except Exception:
                        logger.exception("Forced close also failed for position %s", position.id)

            if not bot.enabled:
                continue
            start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            daily_pnl = money_value(
                db.query(func.coalesce(func.sum(Position.realized_pnl), Decimal("0")))
                .filter(
                    Position.account_id == account.id,
                    Position.status == "CLOSED",
                    Position.closed_at >= start_of_day,
                )
                .scalar()
                or Decimal("0")
            )
            daily_loss_limit = money_value(account.balance * BOT_DAILY_LOSS_PERCENT)
            if daily_pnl <= -daily_loss_limit:
                bot.enabled = False
                bot.status_message = "Paused by daily loss protection"
                continue

            open_positions = db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "OPEN",
            ).all()

            last_trade_at = as_naive_utc(bot.last_trade_at) if bot.last_trade_at else None
            cooldown_until = as_naive_utc(bot.cooldown_until) if bot.cooldown_until else None
            if open_positions:
                idle_for = 0.0
            else:
                idle_anchor = last_trade_at
                if cooldown_until is not None:
                    idle_anchor = max(idle_anchor, cooldown_until) if idle_anchor else cooldown_until
                idle_for = (
                    max(0.0, (now - idle_anchor).total_seconds())
                    if idle_anchor is not None
                    else float(BOT_MAX_IDLE_SECONDS)
                )
            if cooldown_until and cooldown_until > now:
                # Hard cap: never remain idle longer than BOT_MAX_IDLE_SECONDS.
                flat_for = (
                    max(0.0, (now - last_trade_at).total_seconds())
                    if last_trade_at is not None
                    else float(BOT_MAX_IDLE_SECONDS)
                )
                if not open_positions and flat_for >= BOT_MAX_IDLE_SECONDS:
                    bot.cooldown_until = None
                else:
                    bot.status_message = "Waiting: re-entry cooldown"
                    continue
            if any(position.execution_source != "BOT" for position in open_positions):
                bot.status_message = "Waiting: close manual positions before bot entries"
                continue
            if Decimal(current["spread"]) > BOT_MAX_SPREAD:
                bot.status_message = "Waiting: spread exceeds trend limit"
                continue
            price_change = momentum_change(prices)
            # Prefer confirmed trend, then live momentum so BUY and SELL both fire.
            direction = confirmed_direction or live_momentum
            last_closed = (
                db.query(Position)
                .filter(
                    Position.account_id == account.id,
                    Position.status == "CLOSED",
                    Position.execution_source == "BOT",
                )
                .order_by(Position.closed_at.desc())
                .first()
            )
            last_direction = last_closed.direction if last_closed is not None else None
            if open_positions:
                # Keep scaling the live basket even if the strict trend filter flickers off.
                basket_direction = open_positions[0].direction
                if direction is None:
                    direction = basket_direction
                elif direction != basket_direction:
                    # Exit loop already closed on momentum flip; wait one cycle before re-entry.
                    bot.status_message = f"Waiting: flipping toward {direction}"
                    continue
            elif direction is None:
                # Flat baskets enter immediately — no wait for trend confirmation.
                direction = momentum_signal(prices) or (
                    ("SELL" if last_direction == "BUY" else "BUY")
                    if last_direction
                    else ("BUY" if (price_change or Decimal("0")) >= 0 else "SELL")
                )
            if direction is None:
                direction = "BUY"
            if any(position.direction != direction for position in open_positions):
                bot.status_message = "Waiting: existing bot positions have opposite direction"
                continue
            if open_positions and last_trade_at and now - last_trade_at < timedelta(seconds=BOT_ADD_COOLDOWN_SECONDS):
                bot.status_message = "Waiting: add-on cooldown"
                continue

            if open_positions:
                trend_ok = (
                    confirmed_direction == direction
                    or live_momentum == direction
                    or confirmed_momentum_signal(prices, BOT_MIN_MOMENTUM) == direction
                )
                if not trend_ok:
                    bot.status_message = "Waiting: trend must stay aligned before stacking more legs"
                    continue

            # Enter near market so floating PnL ticks from the first pip like the reference video.
            execution = ask if direction == "BUY" else bid
            slots = entry_batch_size(
                price_change or Decimal("0"),
                BOT_MIN_MOMENTUM,
                len(open_positions),
                BOT_MAX_OPEN_POSITIONS,
                target_basket=BOT_TARGET_BASKET,
            )
            if slots <= 0:
                bot.status_message = "Trade skipped: basket already full"
                continue

            # Equal lot stack like the reference video (same volume, slightly staggered prices).
            planned_volumes = [BOT_VOLUME for _ in range(slots)]
            for index, volume in enumerate(planned_volumes):
                staggered = (
                    execution + (BOT_SCALE_PRICE_STEP * index)
                    if direction == "BUY"
                    else execution - (BOT_SCALE_PRICE_STEP * index)
                )
                stop_loss = staggered - BOT_STOP_DISTANCE if direction == "BUY" else staggered + BOT_STOP_DISTANCE
                commission = COMMISSION_PER_LOT * volume
                take_profit = bot_profit_target_price(
                    direction,
                    staggered,
                    volume,
                    commission,
                    random_bot_profit_target(),
                    CONTRACT_SIZE,
                    SLIPPAGE,
                )
                db.add(Position(
                    account_id=account.id,
                    symbol="XAUUSD",
                    direction=direction,
                    volume=volume,
                    entry_price=staggered,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    commission=commission,
                    execution_source="BOT",
                    opened_at=now,
                ))
            if planned_volumes:
                notify_after_commit.add(account.id)
            bot.last_trade_at = now
            total_positions = len(open_positions) + len(planned_volumes)
            action = "stacked" if not open_positions else "added"
            bot.status_message = (
                f"Automatically {action} {len(planned_volumes)} equal-lot {direction} "
                f"position(s); {total_positions}/{BOT_MAX_OPEN_POSITIONS} open [{BOT_LOGIC_VERSION}]"
            )
        db.commit()
        for changed_account_id in notify_after_commit:
            notify_account_changed(changed_account_id)
    except Exception:
        db.rollback()
        logger.exception("Automatic paper-trading cycle failed")
    finally:
        db.close()


async def bootstrap_database_workers() -> None:
    # Retries cover brief Supabase pool saturation during Render rolling restarts.
    last_error: Exception | None = None
    for attempt in range(1, 9):
        try:
            await asyncio.to_thread(init_db)
            await asyncio.to_thread(ensure_bot_instances)
            await asyncio.to_thread(backfill_ledger_opening_balances)
            reset_summary = await asyncio.to_thread(hard_reset_open_positions)
            logger.warning(
                "Startup hard reset closed %s open position(s) across %s account(s)",
                reset_summary["closed"],
                reset_summary["accounts"],
            )
            last_error = None
            break
        except Exception as error:  # noqa: BLE001 - startup must keep retrying pool exhaustion
            last_error = error
            logger.warning("Database startup attempt %s/8 failed: %s", attempt, error)
            await asyncio.sleep(min(2 * attempt, 10))
    if last_error is not None:
        logger.error("Database bootstrap failed; quote feed stays live without bot until DB recovers")
        return
    app.state.background_tasks.extend([
        asyncio.create_task(bot_worker()),
        asyncio.create_task(pending_orders_worker()),
        asyncio.create_task(account_event_worker()),
    ])


@app.on_event("startup")
async def startup() -> None:
    global account_event_loop
    account_event_loop = asyncio.get_running_loop()
    try:
        from anyio.to_thread import current_default_thread_limiter

        # Keep HTTP sync routes from queuing forever behind a few stuck DB calls.
        current_default_thread_limiter().total_tokens = 64
    except Exception:
        logger.exception("Could not raise default thread limiter")
    # Quote ticks must start immediately and never wait on Supabase.
    app.state.background_tasks = [
        asyncio.create_task(demo_feed()),
        asyncio.create_task(bootstrap_database_workers()),
    ]


@app.on_event("shutdown")
async def shutdown() -> None:
    for task in getattr(app.state, "background_tasks", []):
        task.cancel()
    await asyncio.gather(*getattr(app.state, "background_tasks", []), return_exceptions=True)


@app.get("/", include_in_schema=False)
def root():
    return {
        "service": app.title,
        "status": "ok",
        "health": "/api/health",
        "docs": "/docs",
    }


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/api/health")
async def health():
    # Async so a saturated DB threadpool cannot freeze Render health checks.
    return {
        "status": "ok",
        "mode": "DEMONSTRATION DATA",
        "logicVersion": BOT_LOGIC_VERSION,
        "holdMinSeconds": BOT_MIN_HOLD_SECONDS,
        "holdMaxSeconds": BOT_MAX_HOLD_SECONDS,
    }


def _create_paper_account(*, email: str, password: str, name: str) -> dict:
    db = db_session()
    try:
        existing = db.query(User).filter(User.email == email.lower()).first()
        if existing is not None:
            account = db.query(TradingAccount).filter(TradingAccount.user_id == existing.id).one()
            bot = db.query(BotInstance).filter(BotInstance.account_id == account.id).first()
            if bot is None:
                db.add(BotInstance(account_id=account.id, enabled=True))
            else:
                bot.enabled = True
                bot.cooldown_until = None
            db.commit()
            mark_account_active(account.id)
            return {"access_token": create_token(existing.id), "token_type": "bearer"}

        user = User(
            email=email.lower(),
            password_hash=password_hash(password),
            name=name,
            role="user",
        )
        db.add(user)
        db.flush()
        account = TradingAccount(user_id=user.id, balance=Decimal("10000"), realized_pnl=Decimal("0"))
        db.add(account)
        db.flush()
        db.add(BotInstance(account_id=account.id, enabled=True))
        db.add(LedgerEntry(
            account_id=account.id,
            transaction_type="SIMULATED OPENING BALANCE",
            amount=account.balance,
            balance_after=account.balance,
            idempotency_key=f"opening-balance-{account.id}",
        ))
        db.commit()
        mark_account_active(account.id)
        return {"access_token": create_token(user.id), "token_type": "bearer"}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@app.post("/api/auth/demo")
async def demo_session():
    """Always-on paper demo login so the mobile/web app can trade without manual signup."""
    stamp = uuid4().hex[:10]

    def create_demo():
        return _create_paper_account(
            email=f"demo{stamp}@aurum.local",
            password="Demo123!",
            name="Demo Trader",
        )

    try:
        return await asyncio.wait_for(asyncio.to_thread(create_demo), timeout=12)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=503, detail="Demo login timed out; retry shortly")
    except Exception:
        logger.exception("Demo login failed")
        raise HTTPException(status_code=503, detail="Demo login unavailable; retry shortly")


@app.post("/api/auth/register")
def register(request: AuthRequest):
    if os.getenv("ALLOW_PUBLIC_REGISTRATION", "true").lower() not in {"1", "true", "yes"}:
        raise HTTPException(status_code=403, detail="Public registration is disabled")
    db = db_session()
    if db.query(User).filter(User.email == request.email.lower()).first():
        db.close()
        raise HTTPException(status_code=409, detail="Email already registered")
    db.close()
    return _create_paper_account(
        email=request.email,
        password=request.password,
        name=request.name,
    )


@app.post("/api/auth/login")
def login(request: AuthRequest):
    db = db_session()
    user = db.query(User).filter(User.email == request.email.lower()).first()
    if not user or not verify_password(request.password, user.password_hash):
        db.close()
        raise HTTPException(status_code=401, detail="Invalid email or password")
    db.close()
    return {"access_token": create_token(user.id), "token_type": "bearer"}


@app.post("/api/account/events-ticket")
def create_account_events_ticket(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    ticket = jwt.encode(
        {
            "sub": str(user.id),
            "scope": "account-events",
            "exp": datetime.now(timezone.utc) + timedelta(seconds=30),
        },
        JWT_SECRET,
        algorithm="HS256",
    )
    return {"ticket": ticket}


@app.get("/api/account")
def account(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    positions = db.query(Position).filter(Position.account_id == acct.id, Position.status == "OPEN").all()
    current = quote()
    bid = Decimal(current["bid"])
    ask = Decimal(current["ask"])
    floating = Decimal("0")
    used_margin = Decimal("0")
    for position in positions:
        floating += position_mark_to_market(
            position,
            bid,
            ask,
            include_exit_slippage=False,
            apply_bot_multiplier=True,
        )
        used_margin += position.volume * CONTRACT_SIZE * mid_price * MARGIN_RATE
    equity = acct.balance + floating
    free_margin = equity - used_margin
    margin_level = (equity / used_margin * Decimal("100")) if used_margin else None
    result = {
        "accountId": acct.id,
        "accountType": "PAPER",
        "currency": acct.currency,
        "balance": str(acct.balance),
        "createdAt": user.created_at.isoformat(),
        "email": user.email,
        "equity": str(equity),
        "floatingPnl": str(floating),
        "realizedPnl": str(acct.realized_pnl),
        "role": user.role,
        "usedMargin": str(used_margin),
        "freeMargin": str(free_margin),
        "marginLevel": str(margin_level) if margin_level is not None else None,
        "openPositions": len(positions),
    }
    mark_account_active(acct.id)
    db.close()
    return result


@app.get("/api/account/transactions")
def account_transactions(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        rows = db.query(LedgerEntry).filter(
            LedgerEntry.account_id == acct.id,
        ).order_by(LedgerEntry.created_at.desc(), LedgerEntry.id.desc()).limit(250).all()
        return [{
            "id": entry.id,
            "type": entry.transaction_type,
            "amount": str(entry.amount),
            "balanceAfter": str(entry.balance_after),
            "createdAt": entry.created_at.isoformat(),
        } for entry in rows]
    finally:
        db.close()


@app.get("/api/account/reconciliation")
def account_reconciliation(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        ledger_total = db.query(
            func.coalesce(func.sum(LedgerEntry.amount), Decimal("0")),
        ).filter(LedgerEntry.account_id == acct.id).scalar()
        difference = money_value(acct.balance - (ledger_total or Decimal("0")))
        return {
            "accountId": acct.id,
            "balance": str(acct.balance),
            "ledgerBalance": str(money_value(ledger_total or Decimal("0"))),
            "difference": str(difference),
            "reconciled": difference == 0,
        }
    finally:
        db.close()


@app.post("/api/account/transactions")
def create_account_transaction(
    request: AccountTransactionRequest,
    authorization: str | None = Header(default=None),
):
    user = current_user(authorization)
    amount = money_value(request.amount)
    if amount <= 0:
        raise HTTPException(status_code=422, detail="Amount must be at least 0.01")
    db = db_session()
    try:
        account = db.query(TradingAccount).filter(
            TradingAccount.user_id == user.id,
        ).with_for_update().one()
        existing = db.query(LedgerEntry).filter(
            LedgerEntry.idempotency_key == request.idempotency_key,
        ).first()
        if existing:
            raise HTTPException(status_code=409, detail="Operation already processed")

        signed_amount = amount if request.transaction_type == "TOP_UP" else -amount
        next_balance = money_value(account.balance + signed_amount)
        if next_balance < 0:
            raise HTTPException(status_code=422, detail="Insufficient account balance")

        if signed_amount < 0:
            positions = db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "OPEN",
            ).all()
            used_margin = sum(
                (position.volume * CONTRACT_SIZE * mid_price * MARGIN_RATE for position in positions),
                Decimal("0"),
            )
            risk_reserve = sum(
                (position_stop_risk(position) for position in positions),
                Decimal("0"),
            )
            quote_data = quote()
            floating = sum(
                (
                    position_mark_to_market(
                        position,
                        Decimal(quote_data["bid"]),
                        Decimal(quote_data["ask"]),
                        apply_bot_multiplier=True,
                    )
                    for position in positions
                ),
                Decimal("0"),
            )
            if next_balance + floating < max(used_margin, risk_reserve):
                raise HTTPException(
                    status_code=422,
                    detail="Deduction would breach open-position margin or loss protection",
                )

        labels = {
            "TOP_UP": "SIMULATED TOP-UP",
            "DEDUCTION": "SIMULATED DEDUCTION",
            "WITHDRAWAL": "SIMULATED WITHDRAWAL",
        }
        account.balance = next_balance
        entry = LedgerEntry(
            account_id=account.id,
            transaction_type=labels[request.transaction_type],
            amount=signed_amount,
            balance_after=next_balance,
            idempotency_key=request.idempotency_key,
        )
        db.add(entry)
        db.add(AccountAuditEntry(
            account_id=account.id,
            action=labels[request.transaction_type],
            idempotency_key=request.idempotency_key,
            details=json.dumps({
                "amount": str(signed_amount),
                "balanceAfter": str(next_balance),
                "reason": request.reason.strip(),
            }, sort_keys=True),
        ))
        account_id = account.id
        db.commit()
        db.refresh(entry)
        result = {
            "id": entry.id,
            "status": "completed",
            "type": entry.transaction_type,
            "amount": str(entry.amount),
            "balanceAfter": str(entry.balance_after),
            "createdAt": entry.created_at.isoformat(),
        }
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Operation already processed")
    finally:
        db.close()
    notify_account_changed(account_id)
    return result


@app.get("/api/bot/status")
def bot_status(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        mark_account_active(account.id)
        bot = db.query(BotInstance).filter(BotInstance.account_id == account.id).one()
        start_of_day = utc_now_naive().replace(hour=0, minute=0, second=0, microsecond=0)
        closed_today_count, closed_today_pnl = db.query(
            func.count(Position.id),
            func.coalesce(func.sum(Position.realized_pnl), Decimal("0")),
        ).filter(
            Position.account_id == account.id,
            Position.execution_source == "BOT",
            Position.status == "CLOSED",
            Position.closed_at >= start_of_day,
        ).one()
        return {
            "enabled": bot.enabled,
            "status": "RUNNING" if bot.enabled else "STOPPED",
            "mode": "PAPER",
            "strategy": bot.strategy,
            "statusMessage": bot.status_message,
            "lastTradeAt": bot.last_trade_at.isoformat() if bot.last_trade_at else None,
            "tradesToday": closed_today_count,
            "dailyPnl": str(closed_today_pnl),
            "openPositions": db.query(Position).filter(
                Position.account_id == account.id,
                Position.execution_source == "BOT",
                Position.status == "OPEN",
            ).count(),
            "logicVersion": BOT_LOGIC_VERSION,
            "holdMinSeconds": BOT_MIN_HOLD_SECONDS,
            "holdMaxSeconds": BOT_MAX_HOLD_SECONDS,
            "maxOpenPositions": BOT_MAX_OPEN_POSITIONS,
        }
    finally:
        db.close()


@app.post("/api/bot/control")
def bot_control(request: BotControlRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        bot = db.query(BotInstance).filter(BotInstance.account_id == account.id).one()
        bot.enabled = request.enabled
        bot.status_message = "Running in paper mode" if request.enabled else "Paused by account owner"
        db.commit()
        return {"enabled": bot.enabled, "status": "RUNNING" if bot.enabled else "STOPPED"}
    finally:
        db.close()


@app.post("/api/bot/hard-reset")
def bot_hard_reset(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        account_id = account.id
    finally:
        db.close()
    summary = hard_reset_open_positions(account_id=account_id)
    return {
        "status": "reset",
        "closed": summary["closed"],
        "logicVersion": BOT_LOGIC_VERSION,
    }


@app.post("/api/wallet/topup")
def topup(request: LedgerRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        acct = db.query(TradingAccount).filter(
            TradingAccount.user_id == user.id,
        ).with_for_update().one()
        if db.query(LedgerEntry).filter(LedgerEntry.idempotency_key == request.idempotency_key).first():
            raise HTTPException(status_code=409, detail="Operation already processed")
        amount = money_value(request.amount)
        if amount <= 0:
            raise HTTPException(status_code=422, detail="Top-up must be at least 0.01")
        acct.balance = money_value(acct.balance + amount)
        db.add(LedgerEntry(
            account_id=acct.id,
            transaction_type="SIMULATED TOP-UP",
            amount=amount,
            balance_after=acct.balance,
            idempotency_key=request.idempotency_key,
        ))
        db.commit()
        account_id = acct.id
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Operation already processed")
    finally:
        db.close()
    notify_account_changed(account_id)
    return {"status": "completed", "transactionType": "SIMULATED TOP-UP"}


@app.get("/api/market/quote")
async def market_quote(symbol: str = "XAUUSD"):
    symbol = symbol.upper()
    if symbol not in MARKET_SPECS:
        raise HTTPException(status_code=404, detail="Unknown symbol")
    return quote_for(symbol)


@app.get("/api/market/quotes")
async def market_quotes():
    return all_quotes()


@app.get("/api/positions")
def positions(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        mark_account_active(acct.id)
        rows = db.query(Position).filter(Position.account_id == acct.id, Position.status == "OPEN").all()
        current = quote()
        bid = Decimal(current["bid"])
        ask = Decimal(current["ask"])
        result = []
        for position in rows:
            floating = position_mark_to_market(
                position,
                bid,
                ask,
                include_exit_slippage=False,
                apply_bot_multiplier=True,
            )
            result.append({
                "id": position.id,
                "symbol": position.symbol,
                "direction": position.direction,
                "volume": str(position.volume),
                "entryPrice": str(position.entry_price),
                "currentPrice": str(bid if position.direction == "BUY" else ask),
                "stopLoss": str(position.stop_loss) if position.stop_loss is not None else None,
                "takeProfit": str(position.take_profit) if position.take_profit is not None else None,
                "commission": str(position.commission),
                "executionSource": position.execution_source,
                "floatingPnl": str(floating),
                "openedAt": position.opened_at.isoformat(),
            })
        return result
    finally:
        db.close()


@app.post("/api/trading/orders")
def open_order(request: TradeRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        acct = db.query(TradingAccount).filter(
            TradingAccount.user_id == user.id,
        ).with_for_update().one()
        current = quote()
        mid = Decimal(current["mid"])
        existing_positions = db.query(Position).filter(
            Position.account_id == acct.id,
            Position.status == "OPEN",
        ).all()
        used_margin = sum(
            (item.volume * CONTRACT_SIZE * mid * MARGIN_RATE for item in existing_positions),
            Decimal("0"),
        )
        floating = sum(
            (
                position_mark_to_market(
                    item,
                    Decimal(current["bid"]),
                    Decimal(current["ask"]),
                    apply_bot_multiplier=True,
                )
                for item in existing_positions
            ),
            Decimal("0"),
        )
        required_margin = request.volume * CONTRACT_SIZE * mid * MARGIN_RATE
        free_margin = acct.balance + floating - used_margin
        if free_margin < required_margin:
            raise HTTPException(status_code=422, detail="Insufficient free margin")
        execution = Decimal(current["ask"]) + SLIPPAGE if request.direction == "BUY" else Decimal(current["bid"]) - SLIPPAGE
        commission = COMMISSION_PER_LOT * request.volume
        stop_loss = request.stop_loss
        if stop_loss is None:
            stop_loss = (
                execution - BOT_STOP_DISTANCE
                if request.direction == "BUY"
                else execution + BOT_STOP_DISTANCE
            )
        elif (
            (request.direction == "BUY" and stop_loss >= execution)
            or (request.direction == "SELL" and stop_loss <= execution)
        ):
            raise HTTPException(status_code=422, detail="Stop loss must be beyond the entry price")
        if request.take_profit is not None and (
            (request.direction == "BUY" and request.take_profit <= execution)
            or (request.direction == "SELL" and request.take_profit >= execution)
        ):
            raise HTTPException(status_code=422, detail="Take profit must be beyond the entry price")
        new_stop_risk = (
            abs(execution - stop_loss) + SLIPPAGE
        ) * request.volume * CONTRACT_SIZE + commission
        existing_stop_risk = sum(
            (position_stop_risk(item) for item in existing_positions),
            Decimal("0"),
        )
        if existing_stop_risk + new_stop_risk > acct.balance + floating:
            raise HTTPException(status_code=422, detail="Order exceeds account loss protection")
        position = Position(
            account_id=acct.id,
            symbol="XAUUSD",
            direction=request.direction,
            volume=request.volume,
            entry_price=execution,
            stop_loss=stop_loss,
            take_profit=request.take_profit,
            commission=commission,
        )
        db.add(position)
        db.commit()
        db.refresh(position)
        result = {
            "id": position.id,
            "direction": position.direction,
            "executionPrice": str(execution),
            "commission": str(commission),
        }
        account_id = acct.id
    finally:
        db.close()
    notify_account_changed(account_id)
    return result


def pending_order_response(order: PendingOrder) -> dict:
    return {
        "id": order.id,
        "symbol": order.symbol,
        "direction": order.direction,
        "orderType": f"{order.direction}_LIMIT",
        "volume": str(order.volume),
        "limitPrice": str(order.limit_price),
        "status": order.status,
        "createdAt": order.created_at.isoformat(),
    }


@app.get("/api/pending-orders")
def list_pending_orders(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    orders = db.query(PendingOrder).filter(
        PendingOrder.account_id == account.id,
        PendingOrder.status == "PENDING",
    ).order_by(PendingOrder.created_at.desc(), PendingOrder.id.desc()).all()
    result = [pending_order_response(order) for order in orders]
    db.close()
    return result


@app.post("/api/pending-orders")
def place_pending_order(
    request: PendingOrderRequest,
    authorization: str | None = Header(default=None),
):
    user = current_user(authorization)
    current = quote()
    bid = Decimal(current["bid"])
    ask = Decimal(current["ask"])
    if request.direction == "BUY" and request.limit_price >= ask:
        raise HTTPException(status_code=422, detail="A Buy Limit price must be below the current Ask.")
    if request.direction == "SELL" and request.limit_price <= bid:
        raise HTTPException(status_code=422, detail="A Sell Limit price must be above the current Bid.")

    db = db_session()
    account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    order = PendingOrder(
        account_id=account.id,
        direction=request.direction,
        volume=request.volume,
        limit_price=request.limit_price,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    result = pending_order_response(order)
    db.close()
    return result


@app.delete("/api/pending-orders/{order_id}")
def cancel_pending_order(order_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    order = db.query(PendingOrder).filter(
        PendingOrder.id == order_id,
        PendingOrder.account_id == account.id,
    ).first()
    if order is None:
        db.close()
        raise HTTPException(status_code=404, detail="Pending order not found")
    if order.status != "PENDING":
        db.close()
        raise HTTPException(status_code=409, detail="Pending order is no longer active")
    order.status = "CANCELLED"
    db.commit()
    db.close()
    return {"id": order_id, "status": "CANCELLED"}


def process_pending_orders() -> None:
    db = db_session()
    try:
        current = quote()
        bid = Decimal(current["bid"])
        ask = Decimal(current["ask"])
        orders = db.query(PendingOrder).filter(PendingOrder.status == "PENDING").all()
        for order in orders:
            triggered = (
                ask <= order.limit_price
                if order.direction == "BUY"
                else bid >= order.limit_price
            )
            if not triggered:
                continue
            execution = (
                min(order.limit_price, ask + SLIPPAGE)
                if order.direction == "BUY"
                else max(order.limit_price, bid - SLIPPAGE)
            )
            position = Position(
                account_id=order.account_id,
                symbol=order.symbol,
                direction=order.direction,
                volume=order.volume,
                entry_price=execution,
                commission=COMMISSION_PER_LOT * order.volume,
                execution_source="MANUAL",
            )
            db.add(position)
            db.flush()
            order.status = "EXECUTED"
            order.execution_price = execution
            order.position_id = position.id
            order.executed_at = utc_now_naive()
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Pending order execution cycle failed")
    finally:
        db.close()


@app.post("/api/positions/{position_id}/close")
def close_position(position_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        acct = db.query(TradingAccount).filter(
            TradingAccount.user_id == user.id,
        ).with_for_update().one()
        position = db.query(Position).filter(
            Position.id == position_id,
            Position.account_id == acct.id,
        ).with_for_update().first()
        if not position or position.status != "OPEN":
            raise HTTPException(status_code=404, detail="Position not found")
        pnl = create_virtual_close(db, acct, position, "manual close")
        exit_price = position.exit_price
        db.commit()
        account_id = acct.id
    finally:
        db.close()
    notify_account_changed(account_id)
    return {"status": "closed", "exitPrice": str(exit_price), "netPnl": str(pnl)}


@app.get("/api/history")
def history(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        mark_account_active(acct.id)
        rows = (
            db.query(Position)
            .filter(Position.account_id == acct.id, Position.status == "CLOSED")
            .order_by(Position.closed_at.desc())
            .limit(100)
            .all()
        )
        return [{
            "id": row.id,
            "symbol": row.symbol,
            "direction": row.direction,
            "volume": str(row.volume),
            "entryPrice": str(row.entry_price),
            "exitPrice": str(row.exit_price),
            "commission": str(row.commission),
            "netPnl": str(row.realized_pnl),
            "openedAt": row.opened_at.isoformat() if row.opened_at else None,
            "closedAt": row.closed_at.isoformat() if row.closed_at else None,
        } for row in rows]
    finally:
        db.close()


@app.get("/api/admin/accounts")
def admin_accounts(authorization: str | None = Header(default=None)):
    require_admin(authorization)
    db = db_session()
    try:
        rows = db.query(TradingAccount, User).join(User, TradingAccount.user_id == User.id).order_by(TradingAccount.id).all()
        return [{
            "accountId": account.id,
            "userId": user.id,
            "email": user.email,
            "name": user.name,
            "currency": account.currency,
            "balance": str(account.balance),
            "realizedPnl": str(account.realized_pnl),
        } for account, user in rows]
    finally:
        db.close()


@app.get("/api/admin/accounts/{account_id}/history")
def admin_account_history(account_id: int, authorization: str | None = Header(default=None)):
    require_admin(authorization)
    db = db_session()
    try:
        account = db.get(TradingAccount, account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Account not found")
        positions = db.query(Position).filter(
            Position.account_id == account_id,
        ).order_by(Position.opened_at.desc(), Position.id.desc()).all()
        ledger = db.query(LedgerEntry).filter(
            LedgerEntry.account_id == account_id,
        ).order_by(LedgerEntry.created_at.desc(), LedgerEntry.id.desc()).limit(100).all()
        audit_entries = db.query(AdminAuditEntry).filter(
            AdminAuditEntry.account_id == account_id,
        ).order_by(AdminAuditEntry.created_at.desc(), AdminAuditEntry.id.desc()).limit(100).all()
        return {
            "positions": [{
                "id": position.id,
                "symbol": position.symbol,
                "status": position.status,
                **admin_position_snapshot(position),
            } for position in positions],
            "ledger": [{
                "id": entry.id,
                "type": entry.transaction_type,
                "amount": str(entry.amount),
                "balanceAfter": str(entry.balance_after),
                "createdAt": entry.created_at.isoformat(),
            } for entry in ledger],
            "auditTrail": [{
                "id": entry.id,
                "adminUserId": entry.admin_user_id,
                "entityType": entry.entity_type,
                "entityId": entry.entity_id,
                "action": entry.action,
                "reason": entry.reason,
                "before": json.loads(entry.before_json) if entry.before_json else None,
                "after": json.loads(entry.after_json),
                "createdAt": entry.created_at.isoformat(),
            } for entry in audit_entries],
        }
    finally:
        db.close()


@app.post("/api/admin/accounts/{account_id}/balance-adjustments")
def admin_adjust_balance(
    account_id: int,
    request: BalanceAdjustmentRequest,
    authorization: str | None = Header(default=None),
):
    admin = require_admin(authorization)
    amount = money_value(request.amount)
    reason = request.reason.strip()
    if amount <= 0:
        raise HTTPException(status_code=422, detail="Adjustment must be at least 0.01")
    if not reason:
        raise HTTPException(status_code=422, detail="A reason is required")

    db = db_session()
    try:
        account = db.get(TradingAccount, account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Account not found")
        signed_amount = amount if request.direction == "ADD" else -amount
        next_balance = money_value(account.balance + signed_amount)
        if next_balance < 0:
            raise HTTPException(status_code=422, detail="Adjustment cannot make the balance negative")

        before = {"balance": str(account.balance)}
        account.balance = next_balance
        transaction_type = f"ADMIN BALANCE {request.direction}"
        db.add(LedgerEntry(
            account_id=account.id,
            transaction_type=transaction_type,
            amount=signed_amount,
            balance_after=next_balance,
            idempotency_key=f"admin-balance-{uuid4().hex}",
        ))
        db.add(create_admin_audit(
            admin,
            account.id,
            "balance",
            account.id,
            "BALANCE_ADJUSTMENT",
            reason,
            before,
            {"balance": str(next_balance), "amount": str(signed_amount), "type": transaction_type},
        ))
        db.commit()
        return {"accountId": account.id, "balance": str(account.balance), "adjustment": str(signed_amount)}
    finally:
        db.close()


@app.patch("/api/admin/positions/{position_id}")
def admin_edit_history(
    position_id: int,
    request: HistoryEditRequest,
    authorization: str | None = Header(default=None),
):
    admin = require_admin(authorization)
    reason = request.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="A reason is required")
    opened_at = normalize_datetime(request.opened_at)
    closed_at = normalize_datetime(request.closed_at)
    if closed_at <= opened_at:
        raise HTTPException(status_code=422, detail="Close time must be after open time")

    volume = request.volume.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    entry_price = request.entry_price.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)
    exit_price = request.exit_price.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)
    commission = money_value(request.commission)
    net_pnl = money_value(request.net_pnl)
    if volume <= 0:
        raise HTTPException(status_code=422, detail="Volume must be at least 0.01")

    db = db_session()
    try:
        position = db.get(Position, position_id)
        if not position or position.status != "CLOSED" or position.closed_at is None:
            raise HTTPException(status_code=404, detail="Closed position not found")
        account = db.get(TradingAccount, position.account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Account not found")

        before = admin_position_snapshot(position)
        pnl_delta = net_pnl - position.realized_pnl
        next_balance = money_value(account.balance + pnl_delta)
        if next_balance < 0:
            raise HTTPException(status_code=422, detail="History correction cannot make the balance negative")

        position.direction = request.direction
        position.volume = volume
        position.entry_price = entry_price
        position.exit_price = exit_price
        position.commission = commission
        position.realized_pnl = net_pnl
        position.opened_at = opened_at
        position.closed_at = closed_at
        account.balance = next_balance
        account.realized_pnl += pnl_delta

        if pnl_delta:
            db.add(LedgerEntry(
                account_id=account.id,
                transaction_type="ADMIN HISTORY CORRECTION",
                amount=pnl_delta,
                balance_after=next_balance,
                idempotency_key=f"admin-history-{uuid4().hex}",
            ))
        after = admin_position_snapshot(position)
        db.add(create_admin_audit(
            admin,
            account.id,
            "position",
            position.id,
            "HISTORY_EDIT",
            reason,
            before,
            after,
        ))
        db.commit()
        return {
            "position": {"id": position.id, "symbol": position.symbol, "status": position.status, **after},
            "balance": str(account.balance),
        }
    finally:
        db.close()


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    quote_subscribers.append(queue)
    try:
        snapshot = latest_quote_payload or build_quote_payload()
        await websocket.send_json(snapshot)
        while True:
            payload = await queue.get()
            await websocket.send_json(payload)
    except WebSocketDisconnect:
        return
    finally:
        if queue in quote_subscribers:
            quote_subscribers.remove(queue)


async def demo_feed() -> None:
    """In-memory market ticks only — never touch the DB here or charts freeze."""
    while True:
        try:
            tick_market_books()
            await publish_quote_payload(build_quote_payload())
        except Exception:
            logger.exception("Market tick publish failed")
        await asyncio.sleep(DEMO_TICK_INTERVAL_SECONDS)


def _run_db_worker(job_name: str, fn) -> None:
    """Run background DB work on a private executor so HTTP auth stays responsive."""
    with _db_worker_lock:
        fn()


async def pending_orders_worker() -> None:
    loop = asyncio.get_running_loop()
    while True:
        try:
            await asyncio.wait_for(
                loop.run_in_executor(_db_worker_executor, _run_db_worker, "pending", process_pending_orders),
                timeout=8,
            )
        except asyncio.TimeoutError:
            logger.warning("Pending-order cycle timed out; continuing market feed")
        except Exception:
            logger.exception("Pending-order worker failed")
        await asyncio.sleep(PENDING_ORDER_INTERVAL_SECONDS)


async def bot_worker() -> None:
    loop = asyncio.get_running_loop()
    while True:
        try:
            await asyncio.wait_for(
                loop.run_in_executor(_db_worker_executor, _run_db_worker, "bot", process_bot_cycle),
                timeout=8,
            )
        except asyncio.TimeoutError:
            logger.warning("Bot cycle timed out; continuing market feed")
        except Exception:
            logger.exception("Bot worker failed")
        # Slower than market ticks so we don't pin Supabase session slots.
        await asyncio.sleep(BOT_TICK_INTERVAL_SECONDS)
