from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.models import Base, BotInstance, Position, TradingAccount, User


def test_bot_stacks_equal_lots_then_flips_quickly(monkeypatch):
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
    monkeypatch.setattr(main, "random_bot_profit_target", lambda: Decimal("1.00"))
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
        assert len(positions) == 3
        assert {position.direction for position in positions} == {"BUY"}
        assert [position.volume for position in positions] == [Decimal("0.50")] * 3
        assert len({position.entry_price for position in positions}) == 3
        db.close()

        db = test_sessions()
        for position in db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).all():
            position.take_profit = position.entry_price + Decimal("0.50")
            position.opened_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
                seconds=main.BOT_MIN_HOLD_SECONDS + 1
            )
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
        assert db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "CLOSED",
        ).count() == 3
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
            volume=Decimal("0.50"),
            entry_price=Decimal("3582.00"),
            stop_loss=Decimal("3500.00"),
            take_profit=Decimal("3600.00"),
            commission=Decimal("0.50"),
            execution_source="BOT",
            opened_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=16),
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
