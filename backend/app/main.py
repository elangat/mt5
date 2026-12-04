import asyncio
import concurrent.futures
import hashlib
import hmac
import itertools
import json
import logging
import os
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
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
from app.paper_runtime import paper_runtime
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
# Default paper lot size for automatic bot entries.
BOT_VOLUME = Decimal(os.getenv("BOT_VOLUME", "0.01"))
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
BOT_LOGIC_VERSION = "live-pips-instant-v8.1-memory"
if BOT_COOLDOWN_SECONDS > BOT_MAX_IDLE_SECONDS:
    raise ValueError("Bot re-entry cooldown cannot exceed the maximum idle window")
BOT_DAILY_LOSS_PERCENT = Decimal(os.getenv("BOT_DAILY_LOSS_PERCENT", "0.01"))
# Retail terminal cadence (~5–6 prints/sec) so Buy/Sell colors and M1 candles feel live.
DEMO_TICK_INTERVAL_SECONDS = float(os.getenv("DEMO_TICK_INTERVAL_SECONDS", "0.18"))
# Memory bot can tick faster — it no longer contends with Supabase on every cycle.
BOT_TICK_INTERVAL_SECONDS = float(os.getenv("BOT_TICK_INTERVAL_SECONDS", "0.55"))
LIVE_XAU_SYMBOL = os.getenv("LIVE_XAU_SYMBOL", "PAXGUSDT")
LIVE_XAU_URL = os.getenv(
    "LIVE_XAU_URL",
    f"https://api.binance.com/api/v3/ticker/bookTicker?symbol={LIVE_XAU_SYMBOL}",
)
LIVE_XAU_REFRESH_SECONDS = float(os.getenv("LIVE_XAU_REFRESH_SECONDS", "5.0"))
PENDING_ORDER_INTERVAL_SECONDS = float(os.getenv("PENDING_ORDER_INTERVAL_SECONDS", "1.5"))
BOT_ACTIVE_ACCOUNT_TTL_SECONDS = float(os.getenv("BOT_ACTIVE_ACCOUNT_TTL_SECONDS", "300"))
BOT_MAX_ACCOUNTS_PER_CYCLE = min(max(int(os.getenv("BOT_MAX_ACCOUNTS_PER_CYCLE", "20")), 1), 40)
DEMO_ACCOUNT_POOL_SIZE = min(max(int(os.getenv("DEMO_ACCOUNT_POOL_SIZE", "24")), 4), 64)
# Dedicated workers so bot/pending DB cycles cannot exhaust uvicorn's default threadpool
# (that starvation made /api/auth/demo and /api/account hang while /api/health stayed up).
_db_worker_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="db-worker")
_db_lookup_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="db-lookup")
_db_worker_lock = threading.Lock()
MARGIN_RATE = Decimal(os.getenv("XAUUSD_MARGIN_RATE", "0.01"))
quote_subscribers: list[asyncio.Queue] = []
latest_quote_payload: dict | None = None
account_event_subscribers: dict[int, set[asyncio.Queue]] = {}
account_event_loop: asyncio.AbstractEventLoop | None = None
# Accounts that recently opened the app — bot only trades these (+ open baskets).
active_trading_accounts: dict[int, float] = {}
# JWT sessions resolved without Supabase on the hot path.
_session_users: dict[int, "SessionUser"] = {}
_ephemeral_id_seq = itertools.count(start=5_000_000)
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
live_xau_anchor: Decimal | None = None
live_xau_fetched_at = 0.0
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
    # Tight gold spread; 0.01-lot marks move about a cent per pip on the live counter.
    "XAUUSD": {"mid": mid_price, "spread": Decimal("0.02"), "digits": 2, "pip": Decimal("0.01"), "tick": Decimal("0.01")},
}
market_books: dict[str, dict] = {
    symbol: {
        "mid": spec["mid"],
        "bid": spec["mid"] - spec["spread"] / 2,
        "ask": spec["mid"] + spec["spread"] / 2,
        "day_open": spec["mid"],
        "day_high": spec["mid"],
        "day_low": spec["mid"],
        "direction": 1,
        "bid_tone": "up",
        "ask_tone": "up",
        "tick_tone": "up",
        "history": deque([spec["mid"]] * 90, maxlen=180),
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


class SetBalanceRequest(BaseModel):
    balance: Decimal = Field(ge=0, max_digits=20, decimal_places=2)
    reason: str = Field(default="Broker ledger sync", max_length=500)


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


@dataclass
class SessionUser:
    id: int
    email: str
    name: str
    role: str = "user"
    active: bool = True
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.created_at is None:
            self.created_at = utc_now_naive()


def cache_session_user(user: User | SessionUser) -> SessionUser:
    cached = SessionUser(
        id=user.id,
        email=user.email,
        name=getattr(user, "name", "Demo Trader"),
        role=getattr(user, "role", "user") or "user",
        active=bool(getattr(user, "active", True)),
        created_at=getattr(user, "created_at", None) or utc_now_naive(),
    )
    _session_users[cached.id] = cached
    return cached


def _load_user_from_db(user_id: int) -> User | None:
    db = db_session()
    try:
        user = db.get(User, user_id)
        if user is None:
            return None
        db.expunge(user)
        return user
    finally:
        db.close()


def current_user(authorization: str | None) -> SessionUser:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        payload = jwt.decode(authorization[7:], JWT_SECRET, algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    cached = _session_users.get(user_id)
    if cached is not None and cached.active:
        return cached

    state = paper_runtime.get_by_user_id(user_id)
    if state is not None:
        return cache_session_user(SessionUser(
            id=user_id,
            email=state.email,
            name="Demo Trader",
            role="user",
            active=True,
        ))

    try:
        user = _db_lookup_executor.submit(_load_user_from_db, user_id).result(timeout=2.5)
    except Exception:
        user = None
    if not user or not user.active:
        raise HTTPException(status_code=401, detail="Account unavailable")
    return cache_session_user(user)


def require_admin(authorization: str | None) -> SessionUser:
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
    digits = int(spec["digits"])
    pip = spec["pip"]
    bid = _quantize_price(Decimal(book.get("bid", mid - spec["spread"] / 2)), digits)
    ask = _quantize_price(Decimal(book.get("ask", mid + spec["spread"] / 2)), digits)
    if ask <= bid:
        ask = _quantize_price(bid + pip, digits)
    spread = ask - bid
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
        "bidTone": book.get("bid_tone", "up"),
        "askTone": book.get("ask_tone", "up"),
        "tickTone": book.get("tick_tone", "up"),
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


def fetch_live_xau_mid(force: bool = False) -> Decimal | None:
    """Pull a live gold mid (PAXG/USDT proxy) so XAUUSD tracks real market movement."""
    global live_xau_anchor, live_xau_fetched_at
    now = time.time()
    if not force and live_xau_anchor is not None and (now - live_xau_fetched_at) < LIVE_XAU_REFRESH_SECONDS:
        return live_xau_anchor
    try:
        import httpx

        response = httpx.get(LIVE_XAU_URL, timeout=2.5)
        response.raise_for_status()
        payload = response.json()
        bid = Decimal(str(payload.get("bidPrice") or payload.get("price")))
        ask = Decimal(str(payload.get("askPrice") or payload.get("price") or bid))
        mid = _quantize_price((bid + ask) / Decimal("2"), 2)
        if mid > 0:
            live_xau_anchor = mid
            live_xau_fetched_at = now
            MARKET_SPECS["XAUUSD"]["mid"] = mid
            return mid
    except Exception:
        logger.debug("Live XAU anchor unavailable; continuing with local book", exc_info=True)
    return live_xau_anchor


def tick_market_books() -> None:
    """Advance books like a retail terminal: frequent 1-pip prints + independent bid/ask tones."""
    global mid_price
    live_gold = fetch_live_xau_mid()
    for symbol, spec in MARKET_SPECS.items():
        book = market_books[symbol]
        pip = spec["pip"]
        digits = int(spec["digits"])
        half_spread = spec["spread"] / Decimal("2")
        roll = random.random()
        if symbol == "XAUUSD":
            # Real MT5 gold tape: nearly every print moves 1 pip; rare 2–3 pip bursts.
            if roll < 0.06:
                steps = 0
            elif roll < 0.82:
                steps = 1
            elif roll < 0.95:
                steps = 2
            else:
                steps = 3
            flip_chance = 0.055
        else:
            if roll < 0.14:
                steps = 0
            elif roll < 0.86:
                steps = 1
            elif roll < 0.97:
                steps = 2
            else:
                steps = 3
            flip_chance = 0.04
        if random.random() < flip_chance:
            book["direction"] *= -1
        delta = pip * steps * book["direction"]
        if symbol == "XAUUSD" and live_gold is not None:
            gap = live_gold - book["mid"]
            # Drift toward live gold at most 1–2 pips/tick so candles never jump.
            raw_pull = gap * Decimal("0.004")
            max_pull = pip * (Decimal("2") if abs(gap) > pip * 40 else Decimal("1"))
            if raw_pull > max_pull:
                pull = max_pull
            elif raw_pull < -max_pull:
                pull = -max_pull
            else:
                pull = raw_pull
            # Wide band — hard clamps caused visible snaps when the live anchor refreshed.
            floor = live_gold * Decimal("0.985")
            ceiling = live_gold * Decimal("1.015")
        else:
            pull = (spec["mid"] - book["mid"]) * Decimal("0.0025")
            floor = spec["mid"] * Decimal("0.5")
            ceiling = spec["mid"] * Decimal("1.5")
        next_mid = _quantize_price(min(ceiling, max(floor, book["mid"] + delta + pull)), digits)
        prev_bid = Decimal(book.get("bid", next_mid - half_spread))
        prev_ask = Decimal(book.get("ask", next_mid + half_spread))
        # Independent bid/ask micro-moves so SELL/BUY can flash different colors on the same print.
        # Bias toward a real 1-pip change on at least one side every tick (MT5 retail feel).
        bid_roll = random.random()
        ask_roll = random.random()
        if bid_roll < 0.42:
            bid_jitter = pip * book["direction"]
        elif bid_roll < 0.58:
            bid_jitter = -pip * book["direction"]
        else:
            bid_jitter = Decimal("0")
        if ask_roll < 0.42:
            ask_jitter = pip * book["direction"]
        elif ask_roll < 0.58:
            ask_jitter = -pip * book["direction"]
        else:
            ask_jitter = Decimal("0")
        if bid_jitter == 0 and ask_jitter == 0 and steps == 0:
            # Flat mid still needs a button flash — nudge one side.
            if random.random() < 0.5:
                bid_jitter = pip * book["direction"]
            else:
                ask_jitter = pip * book["direction"]
        next_bid = _quantize_price(next_mid - half_spread + bid_jitter, digits)
        next_ask = _quantize_price(next_mid + half_spread + ask_jitter, digits)
        if next_ask <= next_bid:
            next_ask = _quantize_price(next_bid + pip, digits)
        if next_bid > prev_bid:
            book["bid_tone"] = "up"
        elif next_bid < prev_bid:
            book["bid_tone"] = "down"
        elif steps > 0 or bid_jitter != 0:
            book["bid_tone"] = "up" if book["direction"] > 0 else "down"
        if next_ask > prev_ask:
            book["ask_tone"] = "up"
        elif next_ask < prev_ask:
            book["ask_tone"] = "down"
        elif steps > 0 or ask_jitter != 0:
            book["ask_tone"] = "up" if book["direction"] > 0 else "down"
        if next_mid > book["mid"]:
            book["tick_tone"] = "up"
        elif next_mid < book["mid"]:
            book["tick_tone"] = "down"
        else:
            book["tick_tone"] = "up" if book["direction"] > 0 else "down"
        book["mid"] = next_mid
        book["bid"] = next_bid
        book["ask"] = next_ask
        book["day_high"] = max(book["day_high"], next_ask)
        book["day_low"] = min(book["day_low"], next_bid)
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


def _memory_snapshot_for(account_id: int) -> dict | None:
    state = paper_runtime.get(account_id)
    if state is None:
        return None
    current = quote()
    return paper_runtime.snapshot_payload(
        state,
        bid=Decimal(current["bid"]),
        ask=Decimal(current["ask"]),
        mid=Decimal(current["mid"]),
        contract_size=CONTRACT_SIZE,
        margin_rate=MARGIN_RATE,
        logic_version=BOT_LOGIC_VERSION,
        hold_min=BOT_MIN_HOLD_SECONDS,
        hold_max=BOT_MAX_HOLD_SECONDS,
        max_open=BOT_MAX_OPEN_POSITIONS,
    )


def notify_account_changed(account_id: int) -> None:
    loop = account_event_loop
    if loop is None or loop.is_closed():
        return
    snapshot = _memory_snapshot_for(account_id) or {"type": "account_updated"}

    def publish() -> None:
        for queue in account_event_subscribers.get(account_id, set()):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(snapshot)
            except asyncio.QueueFull:
                logger.warning("Account event queue is full for account %s", account_id)

    loop.call_soon_threadsafe(publish)


def closed_position_history_item(position: Position) -> dict:
    return {
        "id": position.id,
        "symbol": position.symbol,
        "direction": position.direction,
        "volume": str(position.volume),
        "entryPrice": str(position.entry_price),
        "exitPrice": str(position.exit_price) if position.exit_price is not None else None,
        "commission": str(position.commission),
        "netPnl": str(position.realized_pnl),
        "openedAt": position.opened_at.isoformat() if position.opened_at else None,
        "closedAt": position.closed_at.isoformat() if position.closed_at else None,
    }


def load_closed_history(account_id: int, *, limit: int = 100) -> list[dict]:
    """Durable closed positions for History tab (survives process restarts)."""
    if account_id >= 5_000_000:
        return []
    db = db_session()
    try:
        rows = (
            db.query(Position)
            .filter(Position.account_id == account_id, Position.status == "CLOSED")
            .order_by(Position.closed_at.desc(), Position.id.desc())
            .limit(limit)
            .all()
        )
        return [closed_position_history_item(row) for row in rows]
    except Exception:
        logger.exception("Failed loading closed history for account %s", account_id)
        return []
    finally:
        db.close()


def persist_closed_history_item(account_id: int, item: dict) -> None:
    """Best-effort write of a memory close into simulated_positions so History survives restarts.

    Does not mutate TradingAccount.balance — the memory book is the live source of truth.
    """
    if account_id >= 5_000_000:
        return
    try:
        position_id = int(item["id"])
    except (KeyError, TypeError, ValueError):
        return
    db = db_session()
    try:
        existing = db.get(Position, position_id)
        if existing is not None:
            existing.status = "CLOSED"
            existing.exit_price = Decimal(str(item.get("exitPrice") or existing.exit_price or "0"))
            existing.realized_pnl = Decimal(str(item.get("netPnl") or existing.realized_pnl or "0"))
            existing.commission = Decimal(str(item.get("commission") or existing.commission or "0"))
            if item.get("closedAt"):
                existing.closed_at = datetime.fromisoformat(item["closedAt"])
            db.commit()
            return
        opened_at = datetime.fromisoformat(item["openedAt"]) if item.get("openedAt") else utc_now_naive()
        closed_at = datetime.fromisoformat(item["closedAt"]) if item.get("closedAt") else utc_now_naive()
        db.add(Position(
            id=position_id,
            account_id=account_id,
            symbol=str(item.get("symbol") or "XAUUSD"),
            direction=str(item.get("direction") or "BUY"),
            volume=Decimal(str(item.get("volume") or "0.01")),
            entry_price=Decimal(str(item.get("entryPrice") or "0")),
            exit_price=Decimal(str(item.get("exitPrice") or "0")),
            status="CLOSED",
            execution_source="BOT" if position_id >= 10_000_000 else "MANUAL",
            realized_pnl=Decimal(str(item.get("netPnl") or "0")),
            commission=Decimal(str(item.get("commission") or "0")),
            opened_at=opened_at,
            closed_at=closed_at,
        ))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed persisting closed history item %s for account %s", item.get("id"), account_id)
    finally:
        db.close()


def schedule_persist_closed(account_id: int, item: dict | None) -> None:
    if not item:
        return
    try:
        _db_worker_executor.submit(persist_closed_history_item, account_id, item)
    except Exception:
        logger.exception("Could not schedule closed-history persistence")


# Persist every memory close (manual + bot) so History survives deploys/restarts.
paper_runtime.set_close_persist_hook(schedule_persist_closed)


def ensure_memory_account(
    account: TradingAccount,
    user: User,
    *,
    bot_enabled: bool = True,
    reset: bool = False,
):
    if reset:
        state = paper_runtime.reset_account(
            account_id=account.id,
            user_id=user.id,
            email=user.email,
            balance=account.balance,
            realized_pnl=account.realized_pnl,
            bot_enabled=bot_enabled,
        )
    else:
        state = paper_runtime.ensure_account(
            account_id=account.id,
            user_id=user.id,
            email=user.email,
            balance=account.balance,
            realized_pnl=account.realized_pnl,
            bot_enabled=bot_enabled,
        )
    if not state.history:
        paper_runtime.hydrate_history(state.account_id, load_closed_history(state.account_id))
    return state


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
    # Memory runtime pushes snapshots directly via notify_account_changed.
    # Keep this loop as a lightweight heartbeat so subscribers reconnect cleanly.
    while True:
        await asyncio.sleep(5)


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
    """Memory-first bot cycle — no Supabase queries on the trading hot path."""
    if len(recent_prices) < 6:
        return
    current = quote()
    try:
        paper_runtime.process_bot_cycle(
            active_ids=live_active_account_ids(),
            prices=list(recent_prices),
            bid=Decimal(current["bid"]),
            ask=Decimal(current["ask"]),
            spread=Decimal(current["spread"]),
            max_accounts=BOT_MAX_ACCOUNTS_PER_CYCLE,
            bot_volume=BOT_VOLUME,
            max_open=BOT_MAX_OPEN_POSITIONS,
            min_momentum=BOT_MIN_MOMENTUM,
            min_trend_gap=BOT_MIN_TREND_GAP,
            min_trend_move=BOT_MIN_TREND_MOVE,
            max_spread=BOT_MAX_SPREAD,
            add_cooldown=BOT_ADD_COOLDOWN_SECONDS,
            stop_distance=BOT_STOP_DISTANCE,
            cooldown_seconds=BOT_COOLDOWN_SECONDS,
            max_idle=BOT_MAX_IDLE_SECONDS,
            min_hold=BOT_MIN_HOLD_SECONDS,
            max_hold=BOT_MAX_HOLD_SECONDS,
            scale_step=BOT_SCALE_PRICE_STEP,
            daily_loss_percent=BOT_DAILY_LOSS_PERCENT,
            commission_per_lot=COMMISSION_PER_LOT,
            contract_size=CONTRACT_SIZE,
            slippage=SLIPPAGE,
            logic_version=BOT_LOGIC_VERSION,
            on_changed=notify_account_changed,
        )
    except Exception:
        logger.exception("Automatic paper-trading cycle failed")


async def bootstrap_database_workers() -> None:
    # Retries cover brief Supabase pool saturation during Render rolling restarts.
    last_error: Exception | None = None
    for attempt in range(1, 9):
        try:
            await asyncio.to_thread(init_db)
            await asyncio.to_thread(ensure_bot_instances)
            # Opening-balance backfill is optional and can wait — never block trading startup.
            try:
                await asyncio.wait_for(asyncio.to_thread(backfill_ledger_opening_balances), timeout=8)
            except Exception:
                logger.warning("Ledger backfill skipped/timed out; continuing with memory runtime")
            # Paper trading is memory-first; DB open tickets are cleared best-effort only.
            try:
                reset_summary = await asyncio.wait_for(asyncio.to_thread(hard_reset_open_positions), timeout=8)
                logger.warning(
                    "Startup hard reset closed %s open position(s) across %s account(s)",
                    reset_summary["closed"],
                    reset_summary["accounts"],
                )
            except Exception:
                logger.warning("Startup DB position reset skipped/timed out; memory runtime stays authoritative")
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


def _activate_paper_session(user: User | SessionUser, account: TradingAccount, *, reset_memory: bool = False) -> dict:
    ensure_memory_account(account, user, bot_enabled=True, reset=reset_memory)
    cache_session_user(user)
    mark_account_active(account.id)
    return {"access_token": create_token(user.id), "token_type": "bearer"}


def _create_ephemeral_demo_session() -> dict:
    """DB-free demo session so Trade keeps working when Supabase is saturated."""
    user_id = next(_ephemeral_id_seq)
    email = f"live{user_id}@aurum.local"
    user = SessionUser(id=user_id, email=email, name="Demo Trader", role="user", active=True)
    cache_session_user(user)
    paper_runtime.reset_account(
        account_id=user_id,
        user_id=user_id,
        email=email,
        balance=Decimal("500.00"),
        realized_pnl=Decimal("0.00"),
        bot_enabled=True,
    )
    mark_account_active(user_id)
    return {"access_token": create_token(user_id), "token_type": "bearer"}


def _create_paper_account(*, email: str, password: str, name: str, reset_memory: bool = True) -> dict:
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
            if reset_memory:
                account.balance = Decimal("500.00")
                account.realized_pnl = Decimal("0.00")
            db.commit()
            return _activate_paper_session(existing, account, reset_memory=reset_memory)

        user = User(
            email=email.lower(),
            password_hash=password_hash(password),
            name=name,
            role="user",
        )
        db.add(user)
        db.flush()
        account = TradingAccount(user_id=user.id, balance=Decimal("500"), realized_pnl=Decimal("0"))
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
        return _activate_paper_session(user, account, reset_memory=True)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _acquire_demo_session() -> dict:
    """Reuse a fixed pool of demo identities so login does not create unbounded DB rows."""
    db = db_session()
    try:
        active_ids = live_active_account_ids()
        rows = (
            db.query(User, TradingAccount, BotInstance)
            .join(TradingAccount, TradingAccount.user_id == User.id)
            .outerjoin(BotInstance, BotInstance.account_id == TradingAccount.id)
            .filter(User.email.like("demo%@aurum.local"))
            .order_by(TradingAccount.id.asc())
            .limit(DEMO_ACCOUNT_POOL_SIZE)
            .all()
        )
        for user, account, bot in rows:
            if account.id in active_ids:
                continue
            if bot is None:
                db.add(BotInstance(account_id=account.id, enabled=True))
            else:
                bot.enabled = True
                bot.cooldown_until = None
                bot.status_message = "Running in paper mode"
            account.balance = Decimal("500.00")
            account.realized_pnl = Decimal("0.00")
            db.commit()
            return _activate_paper_session(user, account, reset_memory=True)

        if len(rows) >= DEMO_ACCOUNT_POOL_SIZE:
            # Pool is busy — soft-reuse the first pool row.
            user, account, bot = rows[0]
            if bot is None:
                db.add(BotInstance(account_id=account.id, enabled=True))
            else:
                bot.enabled = True
                bot.cooldown_until = None
            account.balance = Decimal("500.00")
            account.realized_pnl = Decimal("0.00")
            db.commit()
            return _activate_paper_session(user, account, reset_memory=True)
    finally:
        db.close()

    stamp = uuid4().hex[:10]
    return _create_paper_account(
        email=f"demo{stamp}@aurum.local",
        password="Demo123!",
        name="Demo Trader",
        reset_memory=True,
    )


@app.post("/api/auth/demo")
async def demo_session():
    """Paper demo login — pool first, otherwise a DB-free memory session."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_acquire_demo_session), timeout=3)
    except Exception as error:
        logger.warning("Demo pool unavailable (%s); using ephemeral memory session", error)
        return _create_ephemeral_demo_session()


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
    try:
        user = db.query(User).filter(User.email == request.email.lower()).first()
        if not user or not verify_password(request.password, user.password_hash):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        bot = db.query(BotInstance).filter(BotInstance.account_id == account.id).first()
        ensure_memory_account(
            account,
            user,
            bot_enabled=True if bot is None else bool(bot.enabled),
            reset=False,
        )
        mark_account_active(account.id)
        return {"access_token": create_token(user.id), "token_type": "bearer"}
    finally:
        db.close()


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


def _memory_state_for_user(user: User | SessionUser):
    state = paper_runtime.get_by_user_id(user.id)
    if state is not None:
        paper_runtime.touch(state.account_id)
        return state
    # Ephemeral memory users never exist in Supabase.
    if user.id >= 5_000_000:
        return paper_runtime.reset_account(
            account_id=user.id,
            user_id=user.id,
            email=user.email,
            bot_enabled=True,
        )
    try:
        def load():
            db = db_session()
            try:
                acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
                bot = db.query(BotInstance).filter(BotInstance.account_id == acct.id).first()
                return ensure_memory_account(
                    acct,
                    user,
                    bot_enabled=True if bot is None else bool(bot.enabled),
                )
            finally:
                db.close()

        return _db_lookup_executor.submit(load).result(timeout=2.5)
    except Exception:
        # Last resort: create an in-memory book for this JWT so Trade still works.
        return paper_runtime.reset_account(
            account_id=user.id,
            user_id=user.id,
            email=user.email,
            bot_enabled=True,
        )


@app.get("/api/account")
def account(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    state = _memory_state_for_user(user)
    mark_account_active(state.account_id)
    current = quote()
    return paper_runtime.account_payload(
        state,
        bid=Decimal(current["bid"]),
        ask=Decimal(current["ask"]),
        mid=Decimal(current["mid"]),
        contract_size=CONTRACT_SIZE,
        margin_rate=MARGIN_RATE,
        role=user.role,
        created_at=user.created_at.isoformat() if getattr(user, "created_at", None) else None,
    )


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
        # Keep the live paper book (what the trading app displays) in sync with ledger cash.
        paper_runtime.set_cash_balance(account_id, next_balance)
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


@app.post("/api/account/set-balance")
def set_account_balance(
    request: SetBalanceRequest,
    authorization: str | None = Header(default=None),
):
    """Force live trading cash to an absolute balance (broker → trading sync)."""
    user = current_user(authorization)
    target = money_value(request.balance)
    state = _memory_state_for_user(user)
    mark_account_active(state.account_id)

    db = db_session()
    try:
        account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).with_for_update().one()
        current = money_value(account.balance)
        delta = money_value(target - current)
        account.balance = target
        if delta != 0:
            key = f"set-balance-{account.id}-{uuid4().hex}"
            db.add(LedgerEntry(
                account_id=account.id,
                transaction_type="BROKER BALANCE SYNC",
                amount=delta,
                balance_after=target,
                idempotency_key=key,
            ))
            db.add(AccountAuditEntry(
                account_id=account.id,
                action="BROKER BALANCE SYNC",
                idempotency_key=key,
                details=json.dumps({
                    "from": str(current),
                    "to": str(target),
                    "amount": str(delta),
                    "reason": request.reason.strip(),
                }, sort_keys=True),
            ))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    paper_runtime.set_cash_balance(state.account_id, target)
    notify_account_changed(state.account_id)
    current_quote = quote()
    return paper_runtime.account_payload(
        paper_runtime.get(state.account_id) or state,
        bid=Decimal(current_quote["bid"]),
        ask=Decimal(current_quote["ask"]),
        mid=Decimal(current_quote["mid"]),
        contract_size=CONTRACT_SIZE,
        margin_rate=MARGIN_RATE,
        role=user.role,
        created_at=user.created_at.isoformat() if getattr(user, "created_at", None) else None,
    )


@app.get("/api/bot/status")
def bot_status(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    state = _memory_state_for_user(user)
    mark_account_active(state.account_id)
    return paper_runtime.bot_status_payload(
        state,
        logic_version=BOT_LOGIC_VERSION,
        hold_min=BOT_MIN_HOLD_SECONDS,
        hold_max=BOT_MAX_HOLD_SECONDS,
        max_open=BOT_MAX_OPEN_POSITIONS,
    )


@app.post("/api/bot/control")
def bot_control(request: BotControlRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    state = _memory_state_for_user(user)
    paper_runtime.set_bot_enabled(state.account_id, request.enabled)
    db = db_session()
    try:
        bot = db.query(BotInstance).filter(BotInstance.account_id == state.account_id).first()
        if bot is not None:
            bot.enabled = request.enabled
            bot.status_message = "Running in paper mode" if request.enabled else "Paused by account owner"
            db.commit()
    finally:
        db.close()
    notify_account_changed(state.account_id)
    return {"enabled": request.enabled, "status": "RUNNING" if request.enabled else "STOPPED"}


@app.post("/api/bot/hard-reset")
def bot_hard_reset(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    state = _memory_state_for_user(user)
    closed = len(state.open_positions)
    paper_runtime.reset_account(
        account_id=state.account_id,
        user_id=user.id,
        email=user.email,
        balance=Decimal("500.00"),
        realized_pnl=Decimal("0.00"),
        bot_enabled=True,
    )
    mark_account_active(state.account_id)
    notify_account_changed(state.account_id)
    return {
        "status": "reset",
        "closed": closed,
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
    state = _memory_state_for_user(user)
    mark_account_active(state.account_id)
    current = quote()
    return paper_runtime.positions_payload(
        state,
        bid=Decimal(current["bid"]),
        ask=Decimal(current["ask"]),
        contract_size=CONTRACT_SIZE,
    )


@app.post("/api/trading/orders")
def open_order(request: TradeRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    state = _memory_state_for_user(user)
    mark_account_active(state.account_id)
    current = quote()
    mid = Decimal(current["mid"])
    bid = Decimal(current["bid"])
    ask = Decimal(current["ask"])
    used_margin = sum(
        (item.volume * CONTRACT_SIZE * mid * MARGIN_RATE for item in state.open_positions),
        Decimal("0"),
    )
    floating = sum(
        (
            paper_runtime.mark_to_market(
                item,
                bid=bid,
                ask=ask,
                contract_size=CONTRACT_SIZE,
            )
            for item in state.open_positions
        ),
        Decimal("0"),
    )
    required_margin = request.volume * CONTRACT_SIZE * mid * MARGIN_RATE
    free_margin = state.balance + floating - used_margin
    if free_margin < required_margin:
        raise HTTPException(status_code=422, detail="Insufficient free margin")
    execution = ask + SLIPPAGE if request.direction == "BUY" else bid - SLIPPAGE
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
    position = paper_runtime.open_manual(
        state,
        direction=request.direction,
        volume=request.volume,
        execution=execution,
        stop_loss=stop_loss,
        stop_distance=BOT_STOP_DISTANCE,
        commission=commission,
    )
    if request.take_profit is not None:
        position.take_profit = request.take_profit
    notify_account_changed(state.account_id)
    return {
        "id": position.id,
        "direction": position.direction,
        "executionPrice": str(execution),
        "commission": str(commission),
    }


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
    state = _memory_state_for_user(user)
    mark_account_active(state.account_id)
    current = quote()
    before = next((item for item in state.open_positions if item.id == position_id), None)
    if before is None:
        raise HTTPException(status_code=404, detail="Position not found")
    closed = paper_runtime.close_by_id(
        state,
        position_id,
        bid=Decimal(current["bid"]),
        ask=Decimal(current["ask"]),
        contract_size=CONTRACT_SIZE,
        slippage=SLIPPAGE,
    )
    if not closed:
        raise HTTPException(status_code=404, detail="Position not found")
    history_item = state.history[0] if state.history else None
    schedule_persist_closed(state.account_id, history_item)
    notify_account_changed(state.account_id)
    return {
        "status": "closed",
        "exitPrice": history_item["exitPrice"] if history_item else None,
        "netPnl": history_item["netPnl"] if history_item else "0.00",
        "historyItem": history_item,
    }


@app.get("/api/history")
def history(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    state = _memory_state_for_user(user)
    mark_account_active(state.account_id)
    if not state.history:
        paper_runtime.hydrate_history(state.account_id, load_closed_history(state.account_id))
    return list(state.history)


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
    # Keep a few prints buffered so Buy/Sell flashes aren't starved under load.
    queue: asyncio.Queue = asyncio.Queue(maxsize=4)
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


@app.websocket("/ws/account")
async def account_events_socket(websocket: WebSocket, ticket: str = ""):
    """Push in-memory account/position snapshots to the Trade tab."""
    await websocket.accept()
    account_id: int | None = None
    queue: asyncio.Queue | None = None
    try:
        payload = jwt.decode(ticket, JWT_SECRET, algorithms=["HS256"])
        if payload.get("scope") != "account-events":
            await websocket.close(code=4403)
            return
        user_id = int(payload["sub"])
        state = paper_runtime.get_by_user_id(user_id)
        if state is None:
            cached = _session_users.get(user_id)
            if cached is not None:
                state = _memory_state_for_user(cached)
        if state is None:
            await websocket.close(code=4404)
            return
        account_id = state.account_id
        mark_account_active(account_id)
        queue = asyncio.Queue(maxsize=4)
        account_event_subscribers.setdefault(account_id, set()).add(queue)
        snapshot = _memory_snapshot_for(account_id)
        if snapshot is not None:
            await websocket.send_json(snapshot)
        while True:
            message = await queue.get()
            await websocket.send_json(message)
    except WebSocketDisconnect:
        return
    except Exception:
        logger.exception("Account event socket failed")
        try:
            await websocket.close(code=1011)
        except Exception:
            return
    finally:
        if account_id is not None and queue is not None:
            subscribers = account_event_subscribers.get(account_id)
            if subscribers and queue in subscribers:
                subscribers.remove(queue)
            if subscribers is not None and not subscribers:
                account_event_subscribers.pop(account_id, None)


async def demo_feed() -> None:
    """In-memory market ticks only — never touch the DB here or charts freeze."""
    global mid_price
    # Seed XAU from live gold once so the first paint is market-aligned.
    await asyncio.to_thread(fetch_live_xau_mid, True)
    if live_xau_anchor is not None:
        market_books["XAUUSD"]["mid"] = live_xau_anchor
        market_books["XAUUSD"]["day_open"] = live_xau_anchor
        market_books["XAUUSD"]["day_high"] = live_xau_anchor
        market_books["XAUUSD"]["day_low"] = live_xau_anchor
        mid_price = live_xau_anchor
    while True:
        try:
            await asyncio.to_thread(tick_market_books)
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

