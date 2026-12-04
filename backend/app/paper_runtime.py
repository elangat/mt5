"""In-memory paper trading runtime.

Permanent fix for Supabase/threadpool saturation:
- Bot entries/exits run entirely in RAM for live app sessions.
- /api/account and /api/positions read RAM (no DB on the hot path).
- DB is used for auth identity + best-effort persistence only.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable

from app.trading_bot import (
    BOT_ABSOLUTE_MAX_HOLD_SECONDS,
    BOT_TARGET_BASKET,
    adjusted_bot_pnl,
    bot_hold_duration_seconds,
    bot_profit_target_price,
    confirmed_momentum_signal,
    entry_batch_size,
    held_duration,
    momentum_change,
    momentum_signal,
    position_exit_reason,
    random_bot_profit_target,
    trend_confirmed_scalping_signal,
    trend_position_exit_reason,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class MemPosition:
    id: int
    account_id: int
    symbol: str
    direction: str
    volume: Decimal
    entry_price: Decimal
    stop_loss: Decimal | None
    take_profit: Decimal | None
    commission: Decimal
    execution_source: str
    opened_at: datetime
    status: str = "OPEN"
    exit_price: Decimal | None = None
    realized_pnl: Decimal = Decimal("0")
    closed_at: datetime | None = None


@dataclass
class MemAccount:
    account_id: int
    user_id: int
    email: str
    currency: str = "USD"
    balance: Decimal = Decimal("500.00")
    realized_pnl: Decimal = Decimal("0.00")
    bot_enabled: bool = True
    bot_strategy: str = "Trend-following demo"
    bot_status_message: str = "Running in paper mode"
    bot_last_trade_at: datetime | None = None
    bot_cooldown_until: datetime | None = None
    open_positions: list[MemPosition] = field(default_factory=list)
    history: deque[dict] = field(default_factory=lambda: deque(maxlen=100))
    daily_realized: Decimal = Decimal("0.00")
    daily_day: str = ""
    dirty: bool = False
    last_touch: float = field(default_factory=time.monotonic)


class PaperRuntime:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._accounts: dict[int, MemAccount] = {}
        self._id_seq = itertools.count(start=10_000_000)
        self._close_persist_hook: Callable[[int, dict], None] | None = None

    def set_close_persist_hook(self, hook: Callable[[int, dict], None] | None) -> None:
        self._close_persist_hook = hook

    def reset_account(
        self,
        *,
        account_id: int,
        user_id: int,
        email: str,
        balance: Decimal = Decimal("500.00"),
        realized_pnl: Decimal = Decimal("0.00"),
        bot_enabled: bool = True,
    ) -> MemAccount:
        with self._lock:
            state = MemAccount(
                account_id=account_id,
                user_id=user_id,
                email=email,
                balance=_money(balance),
                realized_pnl=_money(realized_pnl),
                bot_enabled=bot_enabled,
                daily_day=_utc_now().date().isoformat(),
            )
            self._accounts[account_id] = state
            return state

    def set_cash_balance(self, account_id: int, balance: Decimal) -> MemAccount | None:
        """Force the live paper cash balance (used by broker ledger sync)."""
        with self._lock:
            state = self._accounts.get(account_id)
            if state is None:
                return None
            state.balance = _money(balance)
            state.dirty = True
            state.last_touch = time.monotonic()
            return state

    def apply_cash_delta(self, account_id: int, delta: Decimal) -> MemAccount | None:
        with self._lock:
            state = self._accounts.get(account_id)
            if state is None:
                return None
            next_balance = _money(state.balance + delta)
            if next_balance < 0:
                raise ValueError("Insufficient account balance")
            state.balance = next_balance
            state.dirty = True
            state.last_touch = time.monotonic()
            return state

    def ensure_account(
        self,
        *,
        account_id: int,
        user_id: int,
        email: str,
        balance: Decimal,
        realized_pnl: Decimal,
        bot_enabled: bool = True,
    ) -> MemAccount:
        with self._lock:
            existing = self._accounts.get(account_id)
            if existing is not None:
                existing.last_touch = time.monotonic()
                existing.email = email
                return existing
            return self.reset_account(
                account_id=account_id,
                user_id=user_id,
                email=email,
                balance=balance,
                realized_pnl=realized_pnl,
                bot_enabled=bot_enabled,
            )

    def hydrate_history(self, account_id: int, items: list[dict]) -> None:
        """Seed closed-trade history from durable storage when the RAM book is empty."""
        with self._lock:
            state = self._accounts.get(account_id)
            if state is None or state.history:
                return
            for item in reversed(items):
                state.history.appendleft(item)

    def get(self, account_id: int) -> MemAccount | None:
        with self._lock:
            return self._accounts.get(account_id)

    def get_by_user_id(self, user_id: int) -> MemAccount | None:
        with self._lock:
            for state in self._accounts.values():
                if state.user_id == user_id:
                    return state
            return None

    def touch(self, account_id: int) -> None:
        with self._lock:
            state = self._accounts.get(account_id)
            if state is not None:
                state.last_touch = time.monotonic()

    def set_bot_enabled(self, account_id: int, enabled: bool) -> None:
        with self._lock:
            state = self._accounts.get(account_id)
            if state is None:
                return
            state.bot_enabled = enabled
            state.bot_status_message = "Running in paper mode" if enabled else "Paused by account owner"
            state.dirty = True

    def accounts_needing_bot(self, active_ids: set[int]) -> list[int]:
        with self._lock:
            open_ids = {
                account_id
                for account_id, state in self._accounts.items()
                if state.open_positions
            }
            return list(open_ids | active_ids)

    def _roll_day(self, state: MemAccount, now: datetime) -> None:
        day = now.date().isoformat()
        if state.daily_day != day:
            state.daily_day = day
            state.daily_realized = Decimal("0.00")

    def _close_position(
        self,
        state: MemAccount,
        position: MemPosition,
        *,
        bid: Decimal,
        ask: Decimal,
        reason: str,
        now: datetime,
        apply_bot_multiplier: bool,
        contract_size: Decimal,
        slippage: Decimal,
    ) -> None:
        if position.status != "OPEN":
            return
        if apply_bot_multiplier and reason == "take_profit" and position.take_profit is not None:
            exit_price = (
                position.take_profit - slippage
                if position.direction == "BUY"
                else position.take_profit + slippage
            )
        else:
            exit_price = bid - slippage if position.direction == "BUY" else ask + slippage
        raw = (
            (exit_price - position.entry_price)
            if position.direction == "BUY"
            else (position.entry_price - exit_price)
        ) * position.volume * contract_size
        pnl = _money(raw - position.commission)
        if apply_bot_multiplier or position.execution_source == "BOT":
            pnl = adjusted_bot_pnl(pnl)
        position.status = "CLOSED"
        position.exit_price = exit_price
        position.realized_pnl = pnl
        position.closed_at = now
        state.balance = _money(state.balance + pnl)
        state.realized_pnl = _money(state.realized_pnl + pnl)
        self._roll_day(state, now)
        state.daily_realized = _money(state.daily_realized + pnl)
        history_item = {
            "id": position.id,
            "symbol": position.symbol,
            "direction": position.direction,
            "volume": str(position.volume),
            "entryPrice": str(position.entry_price),
            "exitPrice": str(exit_price),
            "commission": str(position.commission),
            "netPnl": str(pnl),
            "openedAt": position.opened_at.isoformat(),
            "closedAt": now.isoformat(),
        }
        state.history.appendleft(history_item)
        state.open_positions = [item for item in state.open_positions if item.id != position.id]
        state.bot_status_message = f"Position closed by {reason.replace('_', ' ')}"
        state.dirty = True
        if self._close_persist_hook is not None:
            try:
                self._close_persist_hook(state.account_id, history_item)
            except Exception:
                # Persistence is best-effort; never break the trading hot path.
                pass

    def open_bot_legs(
        self,
        state: MemAccount,
        *,
        direction: str,
        volumes: list[Decimal],
        execution: Decimal,
        scale_step: Decimal,
        stop_distance: Decimal,
        commission_per_lot: Decimal,
        contract_size: Decimal,
        slippage: Decimal,
        now: datetime,
        profit_target_fn: Callable[[], Decimal],
    ) -> int:
        opened = 0
        for index, volume in enumerate(volumes):
            staggered = (
                execution + (scale_step * index)
                if direction == "BUY"
                else execution - (scale_step * index)
            )
            commission = commission_per_lot * volume
            take_profit = bot_profit_target_price(
                direction,
                staggered,
                volume,
                commission,
                profit_target_fn(),
                contract_size,
                slippage,
            )
            stop_loss = staggered - stop_distance if direction == "BUY" else staggered + stop_distance
            state.open_positions.append(
                MemPosition(
                    id=next(self._id_seq),
                    account_id=state.account_id,
                    symbol="XAUUSD",
                    direction=direction,
                    volume=volume,
                    entry_price=staggered,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    commission=commission,
                    execution_source="BOT",
                    opened_at=now,
                )
            )
            opened += 1
        state.bot_last_trade_at = now
        state.dirty = True
        return opened

    def mark_to_market(
        self,
        position: MemPosition,
        *,
        bid: Decimal,
        ask: Decimal,
        contract_size: Decimal,
        apply_bot_multiplier: bool = True,
    ) -> Decimal:
        current = bid if position.direction == "BUY" else ask
        raw = (
            (current - position.entry_price)
            if position.direction == "BUY"
            else (position.entry_price - current)
        ) * position.volume * contract_size
        pnl = _money(raw - position.commission)
        if apply_bot_multiplier and position.execution_source == "BOT":
            return adjusted_bot_pnl(pnl)
        return pnl

    def account_payload(
        self,
        state: MemAccount,
        *,
        bid: Decimal,
        ask: Decimal,
        mid: Decimal,
        contract_size: Decimal,
        margin_rate: Decimal,
        role: str = "user",
        created_at: str | None = None,
    ) -> dict:
        floating = Decimal("0")
        used_margin = Decimal("0")
        for position in state.open_positions:
            floating += self.mark_to_market(
                position,
                bid=bid,
                ask=ask,
                contract_size=contract_size,
            )
            used_margin += position.volume * contract_size * mid * margin_rate
        equity = state.balance + floating
        free_margin = equity - used_margin
        margin_level = (equity / used_margin * Decimal("100")) if used_margin else None
        return {
            "accountId": state.account_id,
            "accountType": "PAPER",
            "currency": state.currency,
            "balance": str(state.balance),
            "createdAt": created_at,
            "email": state.email,
            "equity": str(_money(equity)),
            "floatingPnl": str(_money(floating)),
            "realizedPnl": str(state.realized_pnl),
            "role": role,
            "usedMargin": str(_money(used_margin)),
            "freeMargin": str(_money(free_margin)),
            "marginLevel": str(margin_level) if margin_level is not None else None,
            "openPositions": len(state.open_positions),
            "runtime": "memory",
        }

    def positions_payload(
        self,
        state: MemAccount,
        *,
        bid: Decimal,
        ask: Decimal,
        contract_size: Decimal,
    ) -> list[dict]:
        result = []
        for position in state.open_positions:
            floating = self.mark_to_market(
                position,
                bid=bid,
                ask=ask,
                contract_size=contract_size,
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

    def bot_status_payload(
        self,
        state: MemAccount,
        *,
        logic_version: str,
        hold_min: int,
        hold_max: int,
        max_open: int,
    ) -> dict:
        return {
            "enabled": state.bot_enabled,
            "status": "RUNNING" if state.bot_enabled else "STOPPED",
            "mode": "PAPER",
            "strategy": state.bot_strategy,
            "statusMessage": state.bot_status_message,
            "lastTradeAt": state.bot_last_trade_at.isoformat() if state.bot_last_trade_at else None,
            "tradesToday": sum(1 for item in state.history if item.get("closedAt", "").startswith(state.daily_day)),
            "dailyPnl": str(state.daily_realized),
            "openPositions": len(state.open_positions),
            "logicVersion": logic_version,
            "holdMinSeconds": hold_min,
            "holdMaxSeconds": hold_max,
            "maxOpenPositions": max_open,
            "runtime": "memory",
        }

    def snapshot_payload(
        self,
        state: MemAccount,
        *,
        bid: Decimal,
        ask: Decimal,
        mid: Decimal,
        contract_size: Decimal,
        margin_rate: Decimal,
        logic_version: str,
        hold_min: int,
        hold_max: int,
        max_open: int,
        role: str = "user",
    ) -> dict:
        return {
            "type": "account_snapshot",
            "account": self.account_payload(
                state,
                bid=bid,
                ask=ask,
                mid=mid,
                contract_size=contract_size,
                margin_rate=margin_rate,
                role=role,
            ),
            "positions": self.positions_payload(
                state,
                bid=bid,
                ask=ask,
                contract_size=contract_size,
            ),
            "history": list(state.history),
            "bot": self.bot_status_payload(
                state,
                logic_version=logic_version,
                hold_min=hold_min,
                hold_max=hold_max,
                max_open=max_open,
            ),
        }

    def process_bot_cycle(
        self,
        *,
        active_ids: set[int],
        prices: list[Decimal],
        bid: Decimal,
        ask: Decimal,
        spread: Decimal,
        max_accounts: int,
        bot_volume: Decimal,
        max_open: int,
        min_momentum: Decimal,
        min_trend_gap: Decimal,
        min_trend_move: Decimal,
        max_spread: Decimal,
        add_cooldown: int,
        stop_distance: Decimal,
        cooldown_seconds: int,
        max_idle: int,
        min_hold: int,
        max_hold: int,
        scale_step: Decimal,
        daily_loss_percent: Decimal,
        commission_per_lot: Decimal,
        contract_size: Decimal,
        slippage: Decimal,
        logic_version: str,
        on_changed: Callable[[int], None] | None = None,
    ) -> list[int]:
        if len(prices) < 6:
            return []
        now = _utc_now()
        confirmed_direction = trend_confirmed_scalping_signal(
            prices,
            min_momentum,
            min_trend_gap,
            min_trend_move,
        )
        live_momentum = momentum_signal(prices, min_momentum)
        changed: list[int] = []
        with self._lock:
            account_ids = self.accounts_needing_bot(active_ids)[:max_accounts]
            for account_id in account_ids:
                state = self._accounts.get(account_id)
                if state is None:
                    continue
                self._roll_day(state, now)
                before_open = len(state.open_positions)
                before_msg = state.bot_status_message

                for position in list(state.open_positions):
                    if position.execution_source != "BOT":
                        if position.stop_loss is None:
                            position.stop_loss = (
                                position.entry_price - stop_distance
                                if position.direction == "BUY"
                                else position.entry_price + stop_distance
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
                            self._close_position(
                                state,
                                position,
                                bid=bid,
                                ask=ask,
                                reason=exit_reason,
                                now=now,
                                apply_bot_multiplier=False,
                                contract_size=contract_size,
                                slippage=slippage,
                            )
                        continue

                    min_hold_td = timedelta(seconds=min_hold)
                    held_for = held_duration(position.opened_at, now)
                    try:
                        if held_for >= timedelta(seconds=BOT_ABSOLUTE_MAX_HOLD_SECONDS):
                            self._close_position(
                                state,
                                position,
                                bid=bid,
                                ask=ask,
                                reason="timeout",
                                now=now,
                                apply_bot_multiplier=True,
                                contract_size=contract_size,
                                slippage=slippage,
                            )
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
                                min_hold,
                                max_hold,
                            )),
                            min_duration=min_hold_td,
                        )
                        if reason is None and held_for >= min_hold_td:
                            reason = trend_position_exit_reason(
                                position.direction,
                                bid,
                                ask,
                                position.stop_loss,
                                position.take_profit,
                                confirmed_direction,
                            )
                        if (
                            reason is None
                            and held_for >= min_hold_td
                            and live_momentum is not None
                            and live_momentum != position.direction
                        ):
                            reason = "trend_reversal"
                        if reason:
                            self._close_position(
                                state,
                                position,
                                bid=bid,
                                ask=ask,
                                reason=reason,
                                now=now,
                                apply_bot_multiplier=True,
                                contract_size=contract_size,
                                slippage=slippage,
                            )
                    except Exception:
                        self._close_position(
                            state,
                            position,
                            bid=bid,
                            ask=ask,
                            reason="startup_reset",
                            now=now,
                            apply_bot_multiplier=True,
                            contract_size=contract_size,
                            slippage=slippage,
                        )

                if not state.bot_enabled:
                    if len(state.open_positions) != before_open or state.bot_status_message != before_msg:
                        changed.append(account_id)
                    continue

                daily_loss_limit = _money(state.balance * daily_loss_percent)
                if state.daily_realized <= -daily_loss_limit:
                    state.bot_enabled = False
                    state.bot_status_message = "Paused by daily loss protection"
                    changed.append(account_id)
                    continue

                open_positions = list(state.open_positions)
                last_trade_at = state.bot_last_trade_at
                cooldown_until = state.bot_cooldown_until
                if cooldown_until and cooldown_until > now:
                    flat_for = (
                        max(0.0, (now - last_trade_at).total_seconds())
                        if last_trade_at is not None
                        else float(max_idle)
                    )
                    if not open_positions and flat_for >= max_idle:
                        state.bot_cooldown_until = None
                    else:
                        state.bot_status_message = "Waiting: re-entry cooldown"
                        continue
                if any(position.execution_source != "BOT" for position in open_positions):
                    state.bot_status_message = "Waiting: close manual positions before bot entries"
                    continue
                if spread > max_spread:
                    state.bot_status_message = "Waiting: spread exceeds trend limit"
                    continue

                price_change = momentum_change(prices)
                direction = confirmed_direction or live_momentum
                last_direction = state.history[0]["direction"] if state.history else None
                if open_positions:
                    basket_direction = open_positions[0].direction
                    if direction is None:
                        direction = basket_direction
                    elif direction != basket_direction:
                        state.bot_status_message = f"Waiting: flipping toward {direction}"
                        continue
                elif direction is None:
                    direction = momentum_signal(prices) or (
                        ("SELL" if last_direction == "BUY" else "BUY")
                        if last_direction
                        else ("BUY" if (price_change or Decimal("0")) >= 0 else "SELL")
                    )
                if direction is None:
                    direction = "BUY"
                if any(position.direction != direction for position in open_positions):
                    state.bot_status_message = "Waiting: existing bot positions have opposite direction"
                    continue
                if open_positions and last_trade_at and now - last_trade_at < timedelta(seconds=add_cooldown):
                    state.bot_status_message = "Waiting: add-on cooldown"
                    continue
                if open_positions:
                    trend_ok = (
                        confirmed_direction == direction
                        or live_momentum == direction
                        or confirmed_momentum_signal(prices, min_momentum) == direction
                    )
                    if not trend_ok:
                        state.bot_status_message = "Waiting: trend must stay aligned before stacking more legs"
                        continue

                execution = ask if direction == "BUY" else bid
                slots = entry_batch_size(
                    price_change or Decimal("0"),
                    min_momentum,
                    len(open_positions),
                    max_open,
                    target_basket=BOT_TARGET_BASKET,
                )
                if slots <= 0:
                    state.bot_status_message = "Trade skipped: basket already full"
                    continue

                planned = [bot_volume for _ in range(slots)]
                opened = self.open_bot_legs(
                    state,
                    direction=direction,
                    volumes=planned,
                    execution=execution,
                    scale_step=scale_step,
                    stop_distance=stop_distance,
                    commission_per_lot=commission_per_lot,
                    contract_size=contract_size,
                    slippage=slippage,
                    now=now,
                    profit_target_fn=random_bot_profit_target,
                )
                total = len(open_positions) + opened
                action = "stacked" if not open_positions else "added"
                state.bot_status_message = (
                    f"Automatically {action} {opened} equal-lot {direction} "
                    f"position(s); {total}/{max_open} open [{logic_version}]"
                )
                if cooldown_seconds > 0:
                    state.bot_cooldown_until = now + timedelta(seconds=cooldown_seconds)
                changed.append(account_id)

                if len(state.open_positions) != before_open or state.bot_status_message != before_msg:
                    if account_id not in changed:
                        changed.append(account_id)

        if on_changed:
            for account_id in changed:
                on_changed(account_id)
        return changed

    def open_manual(
        self,
        state: MemAccount,
        *,
        direction: str,
        volume: Decimal,
        execution: Decimal,
        stop_loss: Decimal | None,
        stop_distance: Decimal,
        commission: Decimal,
        now: datetime | None = None,
    ) -> MemPosition:
        with self._lock:
            opened_at = now or _utc_now()
            resolved_stop = stop_loss
            if resolved_stop is None:
                resolved_stop = (
                    execution - stop_distance
                    if direction == "BUY"
                    else execution + stop_distance
                )
            position = MemPosition(
                id=next(self._id_seq),
                account_id=state.account_id,
                symbol="XAUUSD",
                direction=direction,
                volume=volume,
                entry_price=execution,
                stop_loss=resolved_stop,
                take_profit=None,
                commission=commission,
                execution_source="MANUAL",
                opened_at=opened_at,
            )
            state.open_positions.append(position)
            state.dirty = True
            return position

    def close_by_id(
        self,
        state: MemAccount,
        position_id: int,
        *,
        bid: Decimal,
        ask: Decimal,
        contract_size: Decimal,
        slippage: Decimal,
    ) -> bool:
        with self._lock:
            for position in list(state.open_positions):
                if position.id != position_id:
                    continue
                self._close_position(
                    state,
                    position,
                    bid=bid,
                    ask=ask,
                    reason="manual_close",
                    now=_utc_now(),
                    apply_bot_multiplier=position.execution_source == "BOT",
                    contract_size=contract_size,
                    slippage=slippage,
                )
                return True
            return False


paper_runtime = PaperRuntime()
