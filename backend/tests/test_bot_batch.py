from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app import main
from app.paper_runtime import paper_runtime


def test_bot_stacks_equal_lots_then_flips_quickly(monkeypatch):
    account_id = 9001
    user_id = 9001
    paper_runtime.reset_account(
        account_id=account_id,
        user_id=user_id,
        email="bot-batch-test@example.test",
        balance=Decimal("10000"),
        realized_pnl=Decimal("0"),
        bot_enabled=True,
    )
    monkeypatch.setattr(main, "mid_price", Decimal("3573.30"))
    monkeypatch.setattr("app.paper_runtime.random_bot_profit_target", lambda: Decimal("1.00"))
    main.mark_account_active(account_id)

    def set_rising_prices(end_price):
        main.recent_prices.clear()
        main.recent_prices.extend(
            end_price - Decimal("2.90") + Decimal(index) / Decimal("10")
            for index in range(30)
        )

    main.recent_prices.clear()
    set_rising_prices(Decimal("3573.30"))

    try:
        normal_quote = main.quote
        monkeypatch.setattr(
            main,
            "quote",
            lambda: {**normal_quote(), "spread": "0.50"},
        )
        main.process_bot_cycle()
        state = paper_runtime.get(account_id)
        assert state is not None
        assert state.bot_status_message == "Waiting: spread exceeds trend limit"
        assert len(state.open_positions) == 0

        monkeypatch.setattr(main, "quote", normal_quote)
        main.process_bot_cycle()
        state = paper_runtime.get(account_id)
        assert state is not None
        positions = sorted(state.open_positions, key=lambda item: item.id)
        assert len(positions) == 3
        assert {position.direction for position in positions} == {"BUY"}
        assert [position.volume for position in positions] == [Decimal("0.01")] * 3
        assert len({position.entry_price for position in positions}) == 3

        for position in positions:
            position.take_profit = position.entry_price + Decimal("0.50")
            position.opened_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
                seconds=main.BOT_MIN_HOLD_SECONDS + 1
            )

        main.mid_price = Decimal("3582.00")
        main.recent_prices.clear()
        main.recent_prices.extend(
            main.mid_price + Decimal("2.90") - Decimal(index) / Decimal("10")
            for index in range(30)
        )
        main.process_bot_cycle()
        state = paper_runtime.get(account_id)
        assert state is not None
        assert len(state.history) >= 3
        # Same cycle may immediately flip into a fresh opposite basket after TP exits.
        assert all(position.direction == "SELL" for position in state.open_positions) or len(state.open_positions) == 0

        paper_runtime.reset_account(
            account_id=account_id,
            user_id=user_id,
            email="bot-batch-test@example.test",
            balance=Decimal("10000"),
            bot_enabled=True,
        )
        main.mark_account_active(account_id)
        state = paper_runtime.get(account_id)
        assert state is not None
        expired = paper_runtime.open_manual(
            state,
            direction="BUY",
            volume=Decimal("0.01"),
            execution=Decimal("3582.00"),
            stop_loss=Decimal("3500.00"),
            stop_distance=main.BOT_STOP_DISTANCE,
            commission=Decimal("0.01"),
        )
        expired.execution_source = "BOT"
        expired.take_profit = Decimal("3600.00")
        expired.opened_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=16)

        main.process_bot_cycle()
        state = paper_runtime.get(account_id)
        assert state is not None
        assert all(item.id != expired.id for item in state.open_positions)
        assert any(item["id"] == expired.id for item in state.history)
    finally:
        main.recent_prices.clear()
        paper_runtime.reset_account(
            account_id=account_id,
            user_id=user_id,
            email="bot-batch-test@example.test",
        )
