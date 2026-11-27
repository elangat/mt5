import asyncio
import hashlib
import hmac
import logging
import os
import random
from collections import deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

import jwt
from fastapi import FastAPI, Header, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import SessionLocal, init_db
from app.models import BotInstance, LedgerEntry, Position, TradingAccount, User
from app.trading_bot import (
    confirmed_momentum_signal,
    entry_batch_size,
    momentum_change,
    momentum_signal,
    next_scale_volume,
    position_exit_reason,
    should_take_profit_on_momentum_fade,
)

JWT_SECRET = os.getenv("JWT_SECRET", "development-only-change-me")
CONTRACT_SIZE = Decimal(os.getenv("XAUUSD_CONTRACT_SIZE", "100"))
SLIPPAGE = Decimal(os.getenv("XAUUSD_SLIPPAGE", "0.10"))
COMMISSION_PER_LOT = Decimal(os.getenv("XAUUSD_COMMISSION", "1.00"))
BOT_VOLUME = Decimal(os.getenv("BOT_VOLUME", "0.01"))
BOT_MAX_OPEN_POSITIONS = min(max(int(os.getenv("BOT_MAX_OPEN_POSITIONS", "5")), 1), 5)
BOT_MIN_MOMENTUM = Decimal(os.getenv("BOT_MIN_MOMENTUM", "0.05"))
BOT_ADD_COOLDOWN_SECONDS = int(os.getenv("BOT_ADD_COOLDOWN_SECONDS", "8"))
BOT_STOP_DISTANCE = Decimal(os.getenv("BOT_STOP_DISTANCE", "0.80"))
BOT_TARGET_DISTANCE = Decimal(os.getenv("BOT_TARGET_DISTANCE", "1.20"))
BOT_COOLDOWN_SECONDS = int(os.getenv("BOT_COOLDOWN_SECONDS", "20"))
BOT_MAX_DURATION_SECONDS = int(os.getenv("BOT_MAX_DURATION_SECONDS", "30"))
BOT_DAILY_LOSS_PERCENT = Decimal(os.getenv("BOT_DAILY_LOSS_PERCENT", "0.01"))
MARGIN_RATE = Decimal(os.getenv("XAUUSD_MARGIN_RATE", "0.01"))
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,https://localhost,capacitor://localhost",
    ).split(",")
    if origin.strip()
]

app = FastAPI(title="Aurum Simulator", version="0.1.0")
logger = logging.getLogger("aurum.paper_bot")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

mid_price = Decimal("3573.48")
recent_prices: deque[Decimal] = deque(maxlen=30)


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


class LedgerRequest(BaseModel):
    amount: Decimal = Field(gt=0)
    idempotency_key: str


class BotControlRequest(BaseModel):
    enabled: bool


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
    user = db.get(User, user_id)
    db.close()
    if not user or not user.active:
        raise HTTPException(status_code=401, detail="Account unavailable")
    return user


def quote() -> dict:
    spread = Decimal("0.35")
    bid = mid_price - spread / 2
    ask = mid_price + spread / 2
    return {
        "symbol": "XAUUSD",
        "bid": str(bid),
        "ask": str(ask),
        "mid": str(mid_price),
        "spread": str(spread),
        "provider": "DEMONSTRATION",
        "mode": "DEMONSTRATION DATA",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "marketTimestamp": datetime.now(timezone.utc).isoformat(),
        "connected": True,
    }


def money_value(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def position_mark_to_market(position: Position, bid: Decimal, ask: Decimal) -> Decimal:
    exit_price = bid - SLIPPAGE if position.direction == "BUY" else ask + SLIPPAGE
    raw_pnl = (
        (exit_price - position.entry_price)
        if position.direction == "BUY"
        else (position.entry_price - exit_price)
    ) * position.volume * CONTRACT_SIZE
    return money_value(raw_pnl - position.commission)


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
    current = quote()
    bid = Decimal(current["bid"])
    ask = Decimal(current["ask"])
    exit_price = bid - SLIPPAGE if position.direction == "BUY" else ask + SLIPPAGE
    raw_pnl = (
        (exit_price - position.entry_price)
        if position.direction == "BUY"
        else (position.entry_price - exit_price)
    ) * position.volume * CONTRACT_SIZE
    pnl = money_value(raw_pnl - position.commission)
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
        bot.cooldown_until = utc_now_naive() + timedelta(seconds=BOT_COOLDOWN_SECONDS)
        if bot.enabled:
            bot.status_message = f"Position closed by {reason.replace('_', ' ')}"
    return pnl


def ensure_bot_instances() -> None:
    db = db_session()
    try:
        for account in db.query(TradingAccount).all():
            bot = db.query(BotInstance).filter(BotInstance.account_id == account.id).first()
            if bot is None:
                db.add(BotInstance(account_id=account.id, enabled=True))
        db.commit()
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
    current_signal = momentum_signal(prices, BOT_MIN_MOMENTUM)
    confirmed_direction = confirmed_momentum_signal(prices, BOT_MIN_MOMENTUM)
    db = db_session()
    try:
        instances = db.query(BotInstance).all()
        for bot in instances:
            account = db.get(TradingAccount, bot.account_id)
            if account is None:
                continue
            open_positions = db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "OPEN",
            ).all()
            for position in open_positions:
                if position.execution_source != "BOT":
                    continue
                reason = position_exit_reason(
                    position.direction,
                    bid,
                    ask,
                    position.stop_loss,
                    position.take_profit,
                    position.opened_at,
                    now,
                    timedelta(seconds=BOT_MAX_DURATION_SECONDS),
                )
                if reason is None and should_take_profit_on_momentum_fade(
                    position.direction,
                    current_signal,
                    position_mark_to_market(position, bid, ask),
                ):
                    reason = "momentum_faded"
                if reason:
                    create_virtual_close(db, account, position, reason, bot)

            if not bot.enabled:
                continue
            start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            closed_today = db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "CLOSED",
                Position.closed_at >= start_of_day,
            ).all()
            daily_pnl = sum((position.realized_pnl for position in closed_today), Decimal("0"))
            daily_loss_limit = money_value(account.balance * BOT_DAILY_LOSS_PERCENT)
            if daily_pnl <= -daily_loss_limit:
                bot.enabled = False
                bot.status_message = "Paused by daily loss protection"
                continue

            open_positions = db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "OPEN",
            ).all()

            if bot.cooldown_until and bot.cooldown_until > now:
                continue
            if any(position.execution_source != "BOT" for position in open_positions):
                continue
            price_change = momentum_change(prices)
            direction = confirmed_direction
            if direction is None:
                continue
            if any(position.direction != direction for position in open_positions):
                continue
            if open_positions and bot.last_trade_at and now - bot.last_trade_at < timedelta(seconds=BOT_ADD_COOLDOWN_SECONDS):
                continue
            if open_positions and sum(
                (position_mark_to_market(position, bid, ask) for position in open_positions),
                Decimal("0"),
            ) <= 0:
                continue

            execution = ask + SLIPPAGE if direction == "BUY" else bid - SLIPPAGE
            batch_size = entry_batch_size(
                price_change or Decimal("0"),
                BOT_MIN_MOMENTUM,
                len(open_positions),
                BOT_MAX_OPEN_POSITIONS,
            )
            risk_budget = money_value(account.balance * BOT_DAILY_LOSS_PERCENT)
            current_risk = sum((position_stop_risk(position) for position in open_positions), Decimal("0"))
            current_margin = sum(
                (position.volume * CONTRACT_SIZE * mid_price * MARGIN_RATE for position in open_positions),
                Decimal("0"),
            )
            margin_per_lot = CONTRACT_SIZE * mid_price * MARGIN_RATE
            last_bot_position = None
            if open_positions:
                last_bot_position = db.query(Position.volume).filter(
                    Position.account_id == account.id,
                    Position.execution_source == "BOT",
                ).order_by(Position.id.desc()).first()
            last_bot_volume = last_bot_position[0] if last_bot_position else None
            planned_volumes: list[Decimal] = []
            risk_limit_reached = False
            margin_limit_reached = False
            scale_volume_limit_reached = False
            for _ in range(batch_size):
                if open_positions:
                    volume = next_scale_volume(
                        BOT_VOLUME,
                        [position.volume for position in open_positions],
                        last_bot_volume,
                    )
                    if volume is None:
                        scale_volume_limit_reached = True
                        break
                else:
                    volume = BOT_VOLUME
                candidate_risk = (
                    (BOT_STOP_DISTANCE + SLIPPAGE) * volume * CONTRACT_SIZE
                    + COMMISSION_PER_LOT * volume
                )
                candidate_margin = volume * margin_per_lot
                if current_risk + sum(
                    (
                        (BOT_STOP_DISTANCE + SLIPPAGE) * planned_volume * CONTRACT_SIZE
                        + COMMISSION_PER_LOT * planned_volume
                        for planned_volume in planned_volumes
                    ),
                    Decimal("0"),
                ) + candidate_risk > risk_budget:
                    risk_limit_reached = True
                    break
                if current_margin + sum(
                    (planned_volume * margin_per_lot for planned_volume in planned_volumes),
                    Decimal("0"),
                ) + candidate_margin > account.balance:
                    margin_limit_reached = True
                    break
                planned_volumes.append(volume)
            if not planned_volumes:
                if risk_limit_reached:
                    bot.status_message = "Trade skipped: virtual risk limit"
                elif scale_volume_limit_reached:
                    bot.status_message = "Trade skipped: maximum scale-in volume reached"
                elif margin_limit_reached:
                    bot.status_message = "Trade skipped: insufficient virtual balance"
                else:
                    bot.status_message = "Trade skipped: no eligible entry"
                continue
            batch_size = len(planned_volumes)
            stop_loss = execution - BOT_STOP_DISTANCE if direction == "BUY" else execution + BOT_STOP_DISTANCE
            take_profit = execution + BOT_TARGET_DISTANCE if direction == "BUY" else execution - BOT_TARGET_DISTANCE
            for volume in planned_volumes:
                db.add(Position(
                    account_id=account.id,
                    symbol="XAUUSD",
                    direction=direction,
                    volume=volume,
                    entry_price=execution,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    commission=COMMISSION_PER_LOT * volume,
                    execution_source="BOT",
                ))
            bot.last_trade_at = now
            total_positions = len(open_positions) + batch_size
            action = "opened initial" if not open_positions else "added"
            bot.status_message = f"Automatically {action} {batch_size} {direction} position(s); {total_positions}/5 open"
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Automatic paper-trading cycle failed")
    finally:
        db.close()


@app.on_event("startup")
async def startup() -> None:
    init_db()
    ensure_bot_instances()
    app.state.background_tasks = [
        asyncio.create_task(demo_feed()),
        asyncio.create_task(bot_worker()),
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
def health():
    return {"status": "ok", "mode": "DEMONSTRATION DATA"}


@app.post("/api/auth/register")
def register(request: AuthRequest):
    db = db_session()
    if db.query(User).filter(User.email == request.email.lower()).first():
        db.close()
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(
        email=request.email.lower(),
        password_hash=password_hash(request.password),
        name=request.name,
        role="user",
    )
    db.add(user)
    db.flush()
    account = TradingAccount(user_id=user.id, balance=Decimal("10000"), realized_pnl=Decimal("0"))
    db.add(account)
    db.flush()
    db.add(BotInstance(account_id=account.id, enabled=True))
    db.commit()
    user_id = user.id
    db.close()
    return {"access_token": create_token(user_id), "token_type": "bearer"}


@app.post("/api/auth/login")
def login(request: AuthRequest):
    db = db_session()
    user = db.query(User).filter(User.email == request.email.lower()).first()
    if not user or not verify_password(request.password, user.password_hash):
        db.close()
        raise HTTPException(status_code=401, detail="Invalid email or password")
    db.close()
    return {"access_token": create_token(user.id), "token_type": "bearer"}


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
        exit_price = bid - SLIPPAGE if position.direction == "BUY" else ask + SLIPPAGE
        if position.direction == "BUY":
            floating += (exit_price - position.entry_price) * position.volume * CONTRACT_SIZE
        else:
            floating += (position.entry_price - exit_price) * position.volume * CONTRACT_SIZE
        floating -= position.commission
        used_margin += position.volume * CONTRACT_SIZE * mid_price * MARGIN_RATE
    equity = acct.balance + floating
    free_margin = equity - used_margin
    margin_level = (equity / used_margin * Decimal("100")) if used_margin else None
    result = {
        "accountId": acct.id,
        "accountType": "PAPER",
        "currency": acct.currency,
        "balance": str(acct.balance),
        "equity": str(equity),
        "floatingPnl": str(floating),
        "realizedPnl": str(acct.realized_pnl),
        "usedMargin": str(used_margin),
        "freeMargin": str(free_margin),
        "marginLevel": str(margin_level) if margin_level is not None else None,
        "openPositions": len(positions),
    }
    db.close()
    return result


@app.get("/api/bot/status")
def bot_status(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    try:
        account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
        bot = db.query(BotInstance).filter(BotInstance.account_id == account.id).one()
        start_of_day = utc_now_naive().replace(hour=0, minute=0, second=0, microsecond=0)
        closed_today = db.query(Position).filter(
            Position.account_id == account.id,
            Position.status == "CLOSED",
            Position.closed_at >= start_of_day,
        ).all()
        return {
            "enabled": bot.enabled,
            "status": "RUNNING" if bot.enabled else "STOPPED",
            "mode": "PAPER",
            "strategy": bot.strategy,
            "statusMessage": bot.status_message,
            "lastTradeAt": bot.last_trade_at.isoformat() if bot.last_trade_at else None,
            "tradesToday": len(closed_today),
            "dailyPnl": str(sum((position.realized_pnl for position in closed_today), Decimal("0"))),
            "openPositions": db.query(Position).filter(
                Position.account_id == account.id,
                Position.status == "OPEN",
            ).count(),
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


@app.post("/api/wallet/topup")
def topup(request: LedgerRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    if db.query(LedgerEntry).filter(LedgerEntry.idempotency_key == request.idempotency_key).first():
        db.close()
        raise HTTPException(status_code=409, detail="Operation already processed")
    acct.balance += request.amount
    db.add(LedgerEntry(
        account_id=acct.id,
        transaction_type="SIMULATED TOP-UP",
        amount=request.amount,
        balance_after=acct.balance,
        idempotency_key=request.idempotency_key,
    ))
    db.commit()
    db.close()
    return {"status": "completed", "transactionType": "SIMULATED TOP-UP"}


@app.get("/api/market/quote")
def market_quote():
    return quote()


@app.get("/api/positions")
def positions(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    rows = db.query(Position).filter(Position.account_id == acct.id, Position.status == "OPEN").all()
    current = quote()
    bid = Decimal(current["bid"])
    ask = Decimal(current["ask"])
    result = []
    for position in rows:
        mark = bid - SLIPPAGE if position.direction == "BUY" else ask + SLIPPAGE
        floating = ((mark - position.entry_price) if position.direction == "BUY" else (position.entry_price - mark))
        floating *= position.volume * CONTRACT_SIZE
        floating -= position.commission
        result.append({
            "id": position.id,
            "symbol": position.symbol,
            "direction": position.direction,
            "volume": str(position.volume),
            "entryPrice": str(position.entry_price),
            "currentPrice": str(bid if position.direction == "BUY" else ask),
            "stopLoss": str(position.stop_loss) if position.stop_loss is not None else None,
            "takeProfit": str(position.take_profit) if position.take_profit is not None else None,
            "floatingPnl": str(floating),
            "openedAt": position.opened_at.isoformat(),
        })
    db.close()
    return result


@app.post("/api/trading/orders")
def open_order(request: TradeRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    current = quote()
    mid = Decimal(current["mid"])
    execution = Decimal(current["ask"]) + SLIPPAGE if request.direction == "BUY" else Decimal(current["bid"]) - SLIPPAGE
    commission = COMMISSION_PER_LOT * request.volume
    position = Position(
        account_id=acct.id,
        symbol="XAUUSD",
        direction=request.direction,
        volume=request.volume,
        entry_price=execution,
        stop_loss=request.stop_loss,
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
    db.close()
    return result


@app.post("/api/positions/{position_id}/close")
def close_position(position_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    position = db.get(Position, position_id)
    if not position or position.account_id != acct.id or position.status != "OPEN":
        db.close()
        raise HTTPException(status_code=404, detail="Position not found")
    pnl = create_virtual_close(db, acct, position, "manual close")
    exit_price = position.exit_price
    db.commit()
    db.close()
    return {"status": "closed", "exitPrice": str(exit_price), "netPnl": str(pnl)}


@app.get("/api/history")
def history(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    db = db_session()
    acct = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    rows = db.query(Position).filter(Position.account_id == acct.id, Position.status == "CLOSED").order_by(Position.closed_at.desc()).all()
    result = [{
        "id": row.id,
        "symbol": row.symbol,
        "direction": row.direction,
        "volume": str(row.volume),
        "entryPrice": str(row.entry_price),
        "exitPrice": str(row.exit_price),
        "netPnl": str(row.realized_pnl),
        "closedAt": row.closed_at.isoformat() if row.closed_at else None,
    } for row in rows]
    db.close()
    return result


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.send_json(quote())
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        return


async def demo_feed() -> None:
    global mid_price
    while True:
        change = Decimal(str(random.uniform(-0.18, 0.18)))
        mid_price = max(Decimal("3000"), mid_price + change)
        recent_prices.append(mid_price)
        await asyncio.sleep(1)


async def bot_worker() -> None:
    while True:
        process_bot_cycle()
        await asyncio.sleep(1)
