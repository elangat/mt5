from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy.orm import sessionmaker

from app import main
from app.database import create_database_engine
from app.models import Base, Position, TradingAccount, User


def test_account_and_history_include_history_dashboard_fields(tmp_path, monkeypatch):
    engine = create_database_engine(f"sqlite:///{tmp_path / 'history.db'}")
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, autoflush=False)
    db = test_session()
    created_at = datetime(2026, 11, 10, 18, 41, 14)
    opened_at = datetime(2026, 11, 10, 18, 53, 3)
    closed_at = datetime(2026, 11, 10, 19, 0, 9)

    user = User(
        email="history@example.test",
        password_hash="unused",
        name="History Tester",
        created_at=created_at,
    )
    db.add(user)
    db.flush()
    account = TradingAccount(
        user_id=user.id,
        balance=Decimal("9987.22"),
        realized_pnl=Decimal("-12.78"),
    )
    db.add(account)
    db.flush()
    db.add(Position(
        account_id=account.id,
        symbol="XAUUSD",
        direction="BUY",
        volume=Decimal("0.04"),
        entry_price=Decimal("4029.73000"),
        exit_price=Decimal("4026.66000"),
        status="CLOSED",
        realized_pnl=Decimal("-12.78"),
        commission=Decimal("0.04"),
        opened_at=opened_at,
        closed_at=closed_at,
    ))
    db.commit()
    user_id = user.id
    db.close()

    monkeypatch.setattr(
        main,
        "current_user",
        lambda _authorization: SimpleNamespace(
            id=user_id,
            created_at=created_at,
            email="history@example.test",
            role="user",
        ),
    )
    monkeypatch.setattr(main, "db_session", test_session)

    account_data = main.account("Bearer test-token")
    history_data = main.history("Bearer test-token")

    assert account_data["createdAt"] == created_at.isoformat()
    assert account_data["email"] == "history@example.test"
    assert account_data["role"] == "user"
    assert history_data == [{
        "id": 1,
        "symbol": "XAUUSD",
        "direction": "BUY",
        "volume": "0.04",
        "entryPrice": "4029.73000",
        "exitPrice": "4026.66000",
        "commission": "0.04",
        "netPnl": "-12.78",
        "openedAt": opened_at.isoformat(),
        "closedAt": closed_at.isoformat(),
    }]
    engine.dispose()
