from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.models import Base, BotInstance, Position, TradingAccount, User


def test_bot_waits_for_acceptable_spread_then_scales_profitable_entries(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_sessions = sessionmaker(bind=engine, autoflush=False)
    db = test_sessions()
    user = User(email="bot-batch-test@example.test", password_hash="test", name="Bot test")
    db.add(user)
    db.flush()
    account = TradingAccount(user_id=user.id, balance=Decimal("10000"), realized_pnl=Decimal("0"))
    db.add(account)
    db.flush()
    db.add(BotInstance(account_id=account.id, enabled=True))
    db.commit()
    account_id = account.id
    db.close()

    monkeypatch.setattr(main, "db_session", test_sessions)
    monkeypatch.setattr(main, "mid_price", Decimal("3573.30"))
    monkeypatch.setattr(main, "random_bot_profit_target", lambda: Decimal("20.00"))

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
        db = test_sessions()
        bot = db.query(BotInstance).filter(BotInstance.account_id == account_id).one()
        assert bot.status_message == "Waiting: spread exceeds trend limit"
        assert db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).count() == 0
        db.close()

        monkeypatch.setattr(main, "quote", normal_quote)
        main.process_bot_cycle()
        db = test_sessions()
        positions = db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).order_by(Position.id).all()
        assert len(positions) == 1
        assert {position.direction for position in positions} == {"BUY"}
        assert [position.volume for position in positions] == [Decimal("0.01")]
        db.close()

        db = test_sessions()
        bot = db.query(BotInstance).filter(BotInstance.account_id == account_id).one()
        bot.last_trade_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            seconds=main.BOT_ADD_COOLDOWN_SECONDS + 1
        )
        db.commit()
        db.close()
        main.process_bot_cycle()
        db = test_sessions()
        assert db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).count() == 1
        db.close()

        monkeypatch.setattr(main, "random_bot_profit_target", lambda: Decimal("500.00"))
        expected_volumes = [
            Decimal(volume) for volume in ("0.01", "0.02", "0.03", "0.04", "0.05")
        ]
        for expected_count in range(2, 6):
            main.mid_price = Decimal("3573.30") + Decimal(expected_count) * Decimal("0.35")
            set_rising_prices(main.mid_price)
            db = test_sessions()
            bot = db.query(BotInstance).filter(BotInstance.account_id == account_id).one()
            bot.cooldown_until = None
            bot.last_trade_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
                seconds=main.BOT_ADD_COOLDOWN_SECONDS + 1
            )
            db.commit()
            db.close()

            main.process_bot_cycle()
            db = test_sessions()
            positions = db.query(Position).filter(
                Position.account_id == account_id,
                Position.status == "OPEN",
            ).order_by(Position.id).all()
            db.close()
            assert len(positions) == expected_count
            assert [position.volume for position in positions] == expected_volumes[:expected_count]
            assert len({position.entry_price for position in positions}) == expected_count

        db = test_sessions()
        bot = db.query(BotInstance).filter(BotInstance.account_id == account_id).one()
        bot.cooldown_until = None
        bot.last_trade_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
            seconds=main.BOT_ADD_COOLDOWN_SECONDS + 1
        )
        db.commit()
        db.close()
        main.process_bot_cycle()
        db = test_sessions()
        assert db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).count() == 5
        db.close()

        monkeypatch.setattr(main, "random_bot_profit_target", lambda: Decimal("20.00"))
        db = test_sessions()
        for position in db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).all():
            # Force nearby take-profits so the trend-exit cycle credits the target path.
            position.take_profit = position.entry_price + Decimal("0.50")
        db.commit()
        db.close()

        main.mid_price = Decimal("3582.00")
        main.recent_prices.clear()
        main.recent_prices.extend(
            main.mid_price + Decimal("2.90") - Decimal(index) / Decimal("10")
            for index in range(30)
        )
        main.process_bot_cycle()
        db = test_sessions()
        closed_positions = db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "CLOSED",
        ).all()
        assert len(closed_positions) == 5
        assert all(position.realized_pnl > 0 for position in closed_positions)
        assert all(position.take_profit is not None for position in closed_positions)
        assert db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).count() == 0
        db.close()

        db = test_sessions()
        expired_position = Position(
            account_id=account_id,
            symbol="XAUUSD",
            direction="BUY",
            volume=Decimal("0.01"),
            entry_price=Decimal("3582.00"),
            stop_loss=Decimal("3500.00"),
            take_profit=Decimal("3600.00"),
            commission=Decimal("0.01"),
            execution_source="BOT",
            opened_at=datetime.now(timezone.utc).replace(tzinfo=None)
            - timedelta(seconds=main.BOT_MAX_HOLD_SECONDS + 1),
        )
        db.add(expired_position)
        db.commit()
        expired_position_id = expired_position.id
        db.close()

        main.process_bot_cycle()
        db = test_sessions()
        expired_position = db.get(Position, expired_position_id)
        assert expired_position.status == "CLOSED"
        assert expired_position.closed_at is not None
        db.close()
    finally:
        main.recent_prices.clear()
        engine.dispose()
