from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.trading_bot import (
    confirmed_momentum_signal,
    entry_batch_size,
    momentum_signal,
    next_scale_volume,
    position_exit_reason,
    should_take_profit_on_momentum_fade,
)


def test_momentum_signal_waits_until_it_has_enough_ticks():
    assert momentum_signal([Decimal("1"), Decimal("2"), Decimal("3"), Decimal("4"), Decimal("5")]) is None


def test_momentum_signal_returns_direction_from_recent_average():
    rising = [Decimal(value) for value in ("1", "1", "1", "2", "2", "2")]
    falling = list(reversed(rising))
    flat = [Decimal("5")] * 6

    assert momentum_signal(rising) == "BUY"
    assert momentum_signal(falling) == "SELL"
    assert momentum_signal(flat) is None


def test_momentum_signal_ignores_moves_below_batch_entry_threshold():
    weak_move = [Decimal(value) for value in ("100", "100", "100", "100.03", "100.03", "100.03")]

    assert momentum_signal(weak_move, Decimal("0.05")) is None


def test_confirmed_signal_requires_three_consecutive_momentum_windows():
    rising = [Decimal("100") + Decimal(index) / Decimal("10") for index in range(8)]
    choppy = [Decimal(value) for value in ("100", "100", "100", "100.2", "100.2", "100.2", "100", "100")]

    assert confirmed_momentum_signal(rising, Decimal("0.05")) == "BUY"
    assert confirmed_momentum_signal(rising[:7], Decimal("0.05")) is None
    assert confirmed_momentum_signal(choppy, Decimal("0.05")) is None


def test_profitable_position_exits_when_momentum_fades():
    assert should_take_profit_on_momentum_fade("BUY", None, Decimal("0.01"))
    assert should_take_profit_on_momentum_fade("BUY", "SELL", Decimal("0.01"))
    assert not should_take_profit_on_momentum_fade("BUY", None, Decimal("0"))
    assert not should_take_profit_on_momentum_fade("BUY", "BUY", Decimal("0.01"))


def test_scale_volume_increases_even_after_a_larger_position_closes_and_is_capped():
    base = Decimal("0.01")

    assert next_scale_volume(base, [base], Decimal("0.03")) == Decimal("0.04")
    assert next_scale_volume(base, [Decimal("0.04")], Decimal("0.04")) == Decimal("0.05")
    assert next_scale_volume(base, [Decimal("0.05")], Decimal("0.05")) is None


def test_entry_batch_starts_small_and_scales_one_at_a_time():
    threshold = Decimal("0.05")

    assert entry_batch_size(Decimal("0.08"), threshold, 0, 5) == 1
    assert entry_batch_size(Decimal("0.12"), threshold, 0, 5) == 2
    assert entry_batch_size(Decimal("0.12"), threshold, 2, 5) == 1
    assert entry_batch_size(Decimal("0.12"), threshold, 4, 5) == 1
    assert entry_batch_size(Decimal("0.12"), threshold, 5, 5) == 0
    assert entry_batch_size(Decimal("0.04"), threshold, 0, 5) == 0


def test_buy_stop_uses_bid_and_sell_target_uses_ask():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    max_duration = timedelta(seconds=45)

    buy_stop = position_exit_reason(
        "BUY", Decimal("99"), Decimal("100"), Decimal("99.50"), Decimal("110"),
        now - timedelta(seconds=1), now, max_duration,
    )
    sell_target = position_exit_reason(
        "SELL", Decimal("90"), Decimal("90.50"), Decimal("101"), Decimal("90.75"),
        now - timedelta(seconds=1), now, max_duration,
    )

    assert buy_stop == "stop_loss"
    assert sell_target == "take_profit"


def test_open_position_times_out_when_no_price_target_is_reached():
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    result = position_exit_reason(
        "BUY", Decimal("100"), Decimal("100.35"), None, None,
        now - timedelta(seconds=46), now, timedelta(seconds=45),
    )

    assert result == "timeout"
