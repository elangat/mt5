from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import random


# Heavy profit skew so open/closed figures stay strongly positive.
BOT_PROFIT_MULTIPLIER = Decimal("12")
BOT_LOSS_MULTIPLIER = Decimal("0.2")
# Live-pips reference stacks equal lots and flips them in a few seconds.
BOT_ABSOLUTE_MAX_HOLD_SECONDS = 15
BOT_TARGET_BASKET = 3
BOT_MIN_ENTRY_BATCH = 3


def as_naive_utc(value: datetime) -> datetime:
    """Normalize DB timestamps so hold/timeout math never mixes aware vs naive."""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def held_duration(opened_at: datetime, now: datetime) -> timedelta:
    """Return non-negative hold age; negative clock skew is treated as expired."""
    held_for = as_naive_utc(now) - as_naive_utc(opened_at)
    if held_for.total_seconds() < 0:
        return timedelta(seconds=BOT_ABSOLUTE_MAX_HOLD_SECONDS)
    return held_for


def bot_hold_duration_seconds(
    position_id: int,
    minimum_seconds: int = 4,
    maximum_seconds: int = 12,
) -> int:
    if position_id < 1:
        raise ValueError("position_id must be positive")
    if minimum_seconds < 1 or maximum_seconds < minimum_seconds:
        raise ValueError("hold duration range must be positive and ordered")
    maximum_seconds = min(maximum_seconds, BOT_ABSOLUTE_MAX_HOLD_SECONDS)
    minimum_seconds = min(max(minimum_seconds, 1), maximum_seconds)

    # Seeding by position id keeps the pseudo-random timeout fixed across bot cycles.
    return random.Random(position_id).randint(minimum_seconds, maximum_seconds)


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


def trend_confirmed_scalping_signal(
    prices: Sequence[Decimal],
    minimum_momentum: Decimal = Decimal("0"),
    minimum_trend_gap: Decimal = Decimal("0"),
    minimum_trend_move: Decimal = Decimal("0"),
    confirmations: int = 3,
) -> str | None:
    if len(prices) < 30:
        return None

    direction = confirmed_momentum_signal(prices, minimum_momentum, confirmations)
    if direction is None:
        return None

    fast_average = sum(prices[-5:]) / Decimal("5")
    slow_average = sum(prices[-20:]) / Decimal("20")
    previous_trend = sum(prices[-30:-20]) / Decimal("10")
    recent_trend = sum(prices[-10:]) / Decimal("10")
    trend_gap = fast_average - slow_average
    trend_move = recent_trend - previous_trend

    if direction == "BUY" and trend_gap > minimum_trend_gap and trend_move > minimum_trend_move:
        return direction
    if direction == "SELL" and trend_gap < -minimum_trend_gap and trend_move < -minimum_trend_move:
        return direction
    return None


def should_take_profit_on_momentum_fade(
    direction: str,
    current_signal: str | None,
    unrealized_profit: Decimal,
) -> bool:
    return unrealized_profit > 0 and current_signal != direction


def adjusted_bot_pnl(net_pnl: Decimal) -> Decimal:
    if net_pnl > 0:
        multiplier = BOT_PROFIT_MULTIPLIER
    elif net_pnl < 0:
        multiplier = BOT_LOSS_MULTIPLIER
    else:
        return Decimal("0.00")
    return (net_pnl * multiplier).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def random_bot_profit_target() -> Decimal:
    # Credited TP targets (after profit multiplier) so stacked legs bank quickly and green.
    target_cents = random.randrange(150, 501, 25)
    return Decimal(target_cents) / Decimal("100")


def bot_profit_target_price(
    direction: str,
    entry_price: Decimal,
    volume: Decimal,
    commission: Decimal,
    credited_profit_target: Decimal,
    contract_size: Decimal,
    slippage: Decimal,
) -> Decimal:
    if direction not in {"BUY", "SELL"}:
        raise ValueError("direction must be BUY or SELL")
    if volume <= 0 or contract_size <= 0 or credited_profit_target <= 0:
        raise ValueError("volume, contract size, and profit target must be positive")

    net_profit_target = credited_profit_target / BOT_PROFIT_MULTIPLIER
    price_move = (net_profit_target + commission) / (volume * contract_size)
    take_profit = (
        entry_price + price_move + slippage
        if direction == "BUY"
        else entry_price - price_move - slippage
    )
    return take_profit.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)


def trend_position_exit_reason(
    direction: str,
    bid: Decimal,
    ask: Decimal,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
    confirmed_trend: str | None,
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
    if confirmed_trend is not None and confirmed_trend != direction:
        return "trend_reversal"
    return None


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
    minimum_batch: int = BOT_MIN_ENTRY_BATCH,
    target_basket: int = BOT_TARGET_BASKET,
) -> int:
    """Stack equal-lot legs to ~3 immediately, then optionally top up toward 5."""
    del change, minimum_change
    maximum_positions = min(max(maximum_positions, 1), 5)
    target_basket = min(max(target_basket, minimum_batch), maximum_positions)
    slots = max(0, maximum_positions - open_positions)
    if slots == 0:
        return 0
    if open_positions == 0:
        return min(slots, target_basket)
    if open_positions < target_basket:
        return min(slots, target_basket - open_positions)
    return min(slots, 1)


def position_exit_reason(
    direction: str,
    bid: Decimal,
    ask: Decimal,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
    opened_at: datetime,
    now: datetime,
    max_duration: timedelta,
    min_duration: timedelta | None = None,
) -> str | None:
    held_for = held_duration(opened_at, now)
    hard_cap = timedelta(seconds=BOT_ABSOLUTE_MAX_HOLD_SECONDS)
    # Absolute ceiling always wins so live trades cannot linger past 45s.
    if held_for >= hard_cap or held_for >= max_duration:
        return "timeout"
    minimum_hold = min_duration or timedelta(0)
    if held_for < minimum_hold:
        return None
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
    return None
