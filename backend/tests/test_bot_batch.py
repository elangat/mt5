from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.models import Base, BotInstance, Position, TradingAccount, User


def test_bot_opens_small_initial_batch_then_scales_one_at_a_time(monkeypatch):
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
    monkeypatch.setattr(main, "BOT_TARGET_DISTANCE", Decimal("5.00"))

    def set_rising_prices(end_price):
        main.recent_prices.clear()
        main.recent_prices.extend(
            end_price - Decimal("0.70") + Decimal(index) / Decimal("10")
            for index in range(8)
        )

    main.recent_prices.clear()
    set_rising_prices(Decimal("3573.30"))

    try:
        main.process_bot_cycle()
        db = test_sessions()
        positions = db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).order_by(Position.id).all()
        assert len(positions) == 2
        assert {position.direction for position in positions} == {"BUY"}
        assert [position.volume for position in positions] == [Decimal("0.01"), Decimal("0.01")]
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
        ).count() == 2
        db.close()

        main.mid_price = Decimal("3574.50")
        set_rising_prices(main.mid_price)
        for expected_count in (3, 4, 5):
            db = test_sessions()
            bot = db.query(BotInstance).filter(BotInstance.account_id == account_id).one()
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
            assert [position.volume for position in positions] == [
                Decimal("0.01"),
                Decimal("0.01"),
                *(
                    Decimal(volume)
                    for volume in ("0.02", "0.03", "0.04")[:expected_count - 2]
                ),
            ]
            main.mid_price += Decimal("0.60")
            set_rising_prices(main.mid_price)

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
        ).count() == 5
        db.close()

        main.recent_prices.clear()
        main.recent_prices.extend([main.mid_price] * 8)
        main.process_bot_cycle()
        db = test_sessions()
        closed_positions = db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "CLOSED",
        ).all()
        assert len(closed_positions) == 5
        assert all(position.realized_pnl > 0 for position in closed_positions)
        assert db.query(Position).filter(
            Position.account_id == account_id,
            Position.status == "OPEN",
        ).count() == 0
        db.close()
    finally:
        main.recent_prices.clear()
        engine.dispose()
