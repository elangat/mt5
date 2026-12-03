from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.trading_bot import (
    confirmed_momentum_signal,
    adjusted_bot_pnl,
    bot_hold_duration_seconds,
    bot_profit_target_price,
    entry_batch_size,
    momentum_signal,
    next_scale_volume,
    position_exit_reason,
    random_bot_profit_target,
    should_take_profit_on_momentum_fade,
    trend_confirmed_scalping_signal,
    trend_position_exit_reason,
)


def test_bot_hold_duration_is_stable_per_position_and_within_requested_range():
    durations = [bot_hold_duration_seconds(position_id, 25, 45) for position_id in range(1, 101)]

    assert all(25 <= duration <= 45 for duration in durations)
    assert max(durations) <= 45
    assert len(set(durations)) > 1
    assert bot_hold_duration_seconds(42, 25, 45) == bot_hold_duration_seconds(42, 25, 45)
    assert max(bot_hold_duration_seconds(position_id, 25, 60) for position_id in range(1, 40)) <= 45


def test_position_timeout_handles_timezone_aware_opened_at():
    opened_at = datetime.now(timezone.utc) - timedelta(seconds=40)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert position_exit_reason(
        "BUY",
        Decimal("100"),
        Decimal("100.2"),
        None,
        Decimal("200"),
        opened_at,
        now,
        timedelta(seconds=30),
        min_duration=timedelta(seconds=25),
    ) == "timeout"


def test_position_hard_cap_closes_even_before_minimum_hold_window_config():
    opened_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=46)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert position_exit_reason(
        "BUY",
        Decimal("100"),
        Decimal("100.2"),
        None,
        Decimal("200"),
        opened_at,
        now,
        timedelta(seconds=60),
        min_duration=timedelta(seconds=25),
    ) == "timeout"


def test_position_exits_are_blocked_before_minimum_hold():
    opened_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=10)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert position_exit_reason(
        "BUY",
        Decimal("120"),
        Decimal("120.2"),
        Decimal("90"),
        Decimal("100"),
        opened_at,
        now,
        timedelta(seconds=30),
        min_duration=timedelta(seconds=25),
    ) is None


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


def test_scalping_signal_requires_aligned_short_and_long_trends():
    rising = [Decimal("100") + Decimal(index) / Decimal("10") for index in range(30)]
    falling = list(reversed(rising))

    assert trend_confirmed_scalping_signal(
        rising, Decimal("0.05"), Decimal("0.10"), Decimal("0.20")
    ) == "BUY"
    assert trend_confirmed_scalping_signal(
        falling, Decimal("0.05"), Decimal("0.10"), Decimal("0.20")
    ) == "SELL"


def test_scalping_signal_rejects_a_short_spike_without_a_sustained_trend():
    short_spike = [
        *([Decimal("100")] * 25),
        *(Decimal("100") + Decimal(index) / Decimal("10") for index in range(1, 6)),
    ]

    assert momentum_signal(short_spike, Decimal("0.05")) == "BUY"
    assert trend_confirmed_scalping_signal(
        short_spike, Decimal("0.05"), Decimal("0.10"), Decimal("0.20")
    ) is None


def test_scalping_signal_waits_for_full_trend_lookback():
    rising = [Decimal("100") + Decimal(index) / Decimal("10") for index in range(29)]

    assert trend_confirmed_scalping_signal(
        rising, Decimal("0.05"), Decimal("0.10"), Decimal("0.20")
    ) is None


def test_profitable_position_exits_when_momentum_fades():
    assert should_take_profit_on_momentum_fade("BUY", None, Decimal("0.01"))
    assert should_take_profit_on_momentum_fade("BUY", "SELL", Decimal("0.01"))
    assert not should_take_profit_on_momentum_fade("BUY", None, Decimal("0"))
    assert not should_take_profit_on_momentum_fade("BUY", "BUY", Decimal("0.01"))


def test_bot_pnl_multiplier_increases_profit_and_halves_loss():
    assert adjusted_bot_pnl(Decimal("12.34")) == Decimal("61.70")
    assert adjusted_bot_pnl(Decimal("-12.34")) == Decimal("-6.17")
    assert adjusted_bot_pnl(Decimal("0")) == Decimal("0.00")


def test_random_bot_profit_target_stays_within_requested_range():
    targets = [random_bot_profit_target() for _ in range(100)]

    assert all(Decimal("1.00") <= target <= Decimal("4.00") for target in targets)
    assert all(target * 100 % 5 == 0 for target in targets)


def test_bot_take_profit_price_maps_to_credited_target_for_buy_and_sell():
    for direction in ("BUY", "SELL"):
        take_profit = bot_profit_target_price(
            direction,
            Decimal("100"),
            Decimal("0.01"),
            Decimal("0.01"),
            Decimal("10.00"),
            Decimal("100"),
            Decimal("0.10"),
        )
        exit_price = take_profit - Decimal("0.10") if direction == "BUY" else take_profit + Decimal("0.10")
        gross_pnl = (
            exit_price - Decimal("100")
            if direction == "BUY"
            else Decimal("100") - exit_price
        ) * Decimal("0.01") * Decimal("100")

        assert adjusted_bot_pnl(gross_pnl - Decimal("0.01")) == Decimal("10.00")


def test_trend_position_exits_on_stop_or_confirmed_reversal_only():
    assert trend_position_exit_reason(
        "BUY", Decimal("99"), Decimal("100"), Decimal("99.50"), Decimal("110"), "BUY"
    ) == "stop_loss"
    assert trend_position_exit_reason(
        "BUY", Decimal("102"), Decimal("102.50"), Decimal("99.50"), Decimal("101"), "BUY"
    ) == "take_profit"
    assert trend_position_exit_reason(
        "BUY", Decimal("100"), Decimal("100.50"), Decimal("99.50"), Decimal("110"), "SELL"
    ) == "trend_reversal"
    assert trend_position_exit_reason(
        "BUY", Decimal("100"), Decimal("100.50"), Decimal("99.50"), Decimal("110"), None
    ) is None


def test_scale_volume_increases_even_after_a_larger_position_closes_and_is_capped():
    base = Decimal("0.01")

    assert next_scale_volume(base, [base], Decimal("0.03")) == Decimal("0.04")
    assert next_scale_volume(base, [Decimal("0.04")], Decimal("0.04")) == Decimal("0.05")
    assert next_scale_volume(base, [Decimal("0.05")], Decimal("0.05")) is None


def test_entry_batch_starts_with_one_then_fills_remaining_slots():
    threshold = Decimal("0.05")

    assert entry_batch_size(Decimal("0.01"), threshold, 0, 5) == 1
    assert entry_batch_size(Decimal("0.12"), threshold, 1, 5) == 4
    assert entry_batch_size(Decimal("0.01"), threshold, 2, 5) == 3
    assert entry_batch_size(Decimal("0.12"), threshold, 4, 5) == 1
    assert entry_batch_size(Decimal("0.12"), threshold, 5, 5) == 0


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
