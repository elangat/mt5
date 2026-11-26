from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal


def momentum_change(prices: Sequence[Decimal]) -> Decimal | None:
    if len(prices) < 6:
        return None
    previous_fast = sum(prices[-6:-3]) / Decimal("3")
    current_fast = sum(prices[-3:]) / Decimal("3")
    return current_fast - previous_fast


def momentum_signal(
    prices: Sequence[Decimal],
    minimum_change: Decimal = Decimal("0"),
) -> str | None:
    change = momentum_change(prices)
    if change is None:
        return None
    if change > minimum_change:
        return "BUY"
    if change < -minimum_change:
        return "SELL"
    return None


def confirmed_momentum_signal(
    prices: Sequence[Decimal],
    minimum_change: Decimal = Decimal("0"),
    confirmations: int = 3,
) -> str | None:
    if confirmations < 1:
        raise ValueError("confirmations must be positive")
    if len(prices) < confirmations + 5:
        return None

    signals = [
        momentum_signal(prices[end - 6:end], minimum_change)
        for end in range(len(prices) - confirmations + 1, len(prices) + 1)
    ]
    direction = signals[0]
    if direction is None or any(signal != direction for signal in signals[1:]):
        return None
    return direction


def should_take_profit_on_momentum_fade(
    direction: str,
    current_signal: str | None,
    unrealized_profit: Decimal,
) -> bool:
    return unrealized_profit > 0 and current_signal != direction


def next_scale_volume(
    base_volume: Decimal,
    open_volumes: Sequence[Decimal],
    last_bot_volume: Decimal | None,
    maximum_multiplier: int = 5,
) -> Decimal | None:
    if not open_volumes:
        return None
    largest_volume = max(open_volumes)
    if last_bot_volume is not None:
        largest_volume = max(largest_volume, last_bot_volume)
    next_volume = largest_volume + base_volume
    return next_volume if next_volume <= base_volume * maximum_multiplier else None


def entry_batch_size(
    change: Decimal,
    minimum_change: Decimal,
    open_positions: int,
    maximum_positions: int,
) -> int:
    if abs(change) <= minimum_change:
        return 0
    slots = max(0, min(maximum_positions, 5) - open_positions)
    if slots == 0:
        return 0
    if open_positions:
        return 1
    initial_batch = 2 if abs(change) >= minimum_change * 2 else 1
    return min(initial_batch, slots)


def position_exit_reason(
    direction: str,
    bid: Decimal,
    ask: Decimal,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
    opened_at: datetime,
    now: datetime,
    max_duration: timedelta,
) -> str | None:
    exit_price = bid if direction == "BUY" else ask
    if stop_loss is not None and (
        (direction == "BUY" and exit_price <= stop_loss)
        or (direction == "SELL" and exit_price >= stop_loss)
    ):
        return "stop_loss"
    if take_profit is not None and (
        (direction == "BUY" and exit_price >= take_profit)
        or (direction == "SELL" and exit_price <= take_profit)
    ):
        return "take_profit"
    if now - opened_at >= max_duration:
        return "timeout"
    return None
