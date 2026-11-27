from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app import main
from app.database import create_database_engine
from app.models import Base, PendingOrder, Position, TradingAccount, User


@pytest.fixture
def pending_order_environment(tmp_path, monkeypatch):
    engine = create_database_engine(f"sqlite:///{tmp_path / 'pending-orders.db'}")
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, autoflush=False)
    db = test_session()
    user = User(email="trader@example.test", password_hash="unused", name="Trader")
    db.add(user)
    db.flush()
    account = TradingAccount(user_id=user.id)
    db.add(account)
    db.commit()
    account_id = account.id
    user_id = user.id
    db.close()

    current_quote = {"bid": "100.00", "ask": "100.20"}
    monkeypatch.setattr(main, "db_session", test_session)
    monkeypatch.setattr(main, "quote", lambda: current_quote.copy())
    monkeypatch.setattr(main, "current_user", lambda _authorization: SimpleNamespace(id=user_id))
    yield test_session, account_id, current_quote
    engine.dispose()


def test_buy_limit_waits_then_executes_at_no_worse_than_limit(pending_order_environment):
    test_session, account_id, current_quote = pending_order_environment
    response = main.place_pending_order(
        main.PendingOrderRequest(
            direction="BUY",
            volume=Decimal("0.10"),
            limit_price=Decimal("99.50"),
        ),
        "Bearer user-token",
    )
    assert response["status"] == "PENDING"
    assert main.list_pending_orders("Bearer user-token")[0]["id"] == response["id"]
    db = test_session()
    assert db.query(Position).filter(Position.account_id == account_id).count() == 0
    db.close()

    current_quote.update(bid="99.30", ask="99.50")
    main.process_pending_orders()

    db = test_session()
    order = db.get(PendingOrder, response["id"])
    position = db.query(Position).filter(Position.account_id == account_id).one()
    assert order.status == "EXECUTED"
    assert order.position_id == position.id
    assert position.entry_price == Decimal("99.50")
    assert position.direction == "BUY"
    db.close()


def test_sell_limit_executes_when_bid_reaches_price(pending_order_environment):
    test_session, account_id, current_quote = pending_order_environment
    response = main.place_pending_order(
        main.PendingOrderRequest(
            direction="SELL",
            volume=Decimal("0.10"),
            limit_price=Decimal("100.50"),
        ),
        "Bearer user-token",
    )

    current_quote.update(bid="100.50", ask="100.70")
    main.process_pending_orders()

    db = test_session()
    order = db.get(PendingOrder, response["id"])
    position = db.query(Position).filter(Position.account_id == account_id).one()
    assert order.status == "EXECUTED"
    assert order.execution_price == Decimal("100.50")
    assert position.direction == "SELL"
    db.close()


@pytest.mark.parametrize(
    ("direction", "limit_price"),
    [("BUY", "100.20"), ("SELL", "100.00")],
)
def test_limit_order_must_be_on_the_pending_side_of_market(
    pending_order_environment,
    direction,
    limit_price,
):
    with pytest.raises(HTTPException) as error:
        main.place_pending_order(
            main.PendingOrderRequest(
                direction=direction,
                volume=Decimal("0.10"),
                limit_price=Decimal(limit_price),
            ),
            "Bearer user-token",
        )

    assert error.value.status_code == 422


def test_pending_order_can_be_cancelled(pending_order_environment):
    _test_session, _account_id, _current_quote = pending_order_environment
    response = main.place_pending_order(
        main.PendingOrderRequest(
            direction="SELL",
            volume=Decimal("0.10"),
            limit_price=Decimal("100.50"),
        ),
        "Bearer user-token",
    )

    assert main.cancel_pending_order(response["id"], "Bearer user-token") == {
        "id": response["id"],
        "status": "CANCELLED",
    }
    assert main.list_pending_orders("Bearer user-token") == []
