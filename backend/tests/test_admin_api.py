from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app import main
from app.database import create_database_engine
from app.models import AdminAuditEntry, Base, LedgerEntry, Position, TradingAccount, User


@pytest.fixture
def admin_environment(tmp_path, monkeypatch):
    engine = create_database_engine(f"sqlite:///{tmp_path / 'admin.db'}")
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, autoflush=False)
    db = test_session()
    admin = User(email="admin@example.test", password_hash="unused", name="Admin", role="admin")
    customer = User(email="customer@example.test", password_hash="unused", name="Customer")
    db.add_all([admin, customer])
    db.flush()
    account = TradingAccount(
        user_id=customer.id,
        balance=Decimal("1010.00"),
        realized_pnl=Decimal("10.00"),
    )
    db.add(account)
    db.flush()
    position = Position(
        account_id=account.id,
        symbol="XAUUSD",
        direction="BUY",
        volume=Decimal("0.04"),
        entry_price=Decimal("4029.73000"),
        exit_price=Decimal("4032.73000"),
        status="CLOSED",
        realized_pnl=Decimal("10.00"),
        commission=Decimal("0.04"),
        opened_at=datetime(2026, 11, 10, 18, 53, 3),
        closed_at=datetime(2026, 11, 10, 19, 0, 9),
    )
    db.add(position)
    db.commit()
    admin_id = admin.id
    account_id = account.id
    position_id = position.id
    db.close()

    monkeypatch.setattr(main, "db_session", test_session)
    monkeypatch.setattr(
        main,
        "current_user",
        lambda _authorization: SimpleNamespace(id=admin_id, role="admin"),
    )
    yield engine, test_session, account_id, position_id, admin_id, monkeypatch
    engine.dispose()


def test_balance_adjustment_updates_account_ledger_and_audit(admin_environment):
    _engine, test_session, account_id, _position_id, _admin_id, _monkeypatch = admin_environment

    result = main.admin_adjust_balance(
        account_id,
        main.BalanceAdjustmentRequest(
            direction="SUBTRACT",
            amount=Decimal("25.50"),
            reason="Correct demo funding",
        ),
        "Bearer admin-token",
    )

    db = test_session()
    account = db.get(TradingAccount, account_id)
    ledger_entry = db.query(LedgerEntry).filter(LedgerEntry.account_id == account_id).one()
    audit_entry = db.query(AdminAuditEntry).filter(AdminAuditEntry.account_id == account_id).one()
    assert result == {"accountId": account_id, "balance": "984.50", "adjustment": "-25.50"}
    assert account.balance == Decimal("984.50")
    assert account.realized_pnl == Decimal("10.00")
    assert ledger_entry.transaction_type == "ADMIN BALANCE SUBTRACT"
    assert ledger_entry.amount == Decimal("-25.50")
    assert audit_entry.action == "BALANCE_ADJUSTMENT"
    assert audit_entry.reason == "Correct demo funding"
    db.close()


def test_balance_adjustment_cannot_make_account_negative(admin_environment):
    _engine, test_session, account_id, _position_id, _admin_id, _monkeypatch = admin_environment

    with pytest.raises(HTTPException) as error:
        main.admin_adjust_balance(
            account_id,
            main.BalanceAdjustmentRequest(
                direction="SUBTRACT",
                amount=Decimal("1010.01"),
                reason="Test lower balance limit",
            ),
            "Bearer admin-token",
        )

    db = test_session()
    account = db.get(TradingAccount, account_id)
    assert error.value.status_code == 422
    assert account.balance == Decimal("1010.00")
    assert db.query(LedgerEntry).count() == 0
    db.close()


def test_history_edit_reconciles_balance_and_records_audit(admin_environment):
    _engine, test_session, account_id, position_id, _admin_id, _monkeypatch = admin_environment

    result = main.admin_edit_history(
        position_id,
        main.HistoryEditRequest(
            direction="SELL",
            volume=Decimal("0.05"),
            entry_price=Decimal("4029.80"),
            exit_price=Decimal("4026.60"),
            commission=Decimal("0.05"),
            net_pnl=Decimal("-4.25"),
            opened_at=datetime(2026, 11, 10, 18, 53, 3),
            closed_at=datetime(2026, 11, 10, 19, 0, 9),
            reason="Correct execution details",
        ),
        "Bearer admin-token",
    )

    db = test_session()
    account = db.get(TradingAccount, account_id)
    position = db.get(Position, position_id)
    ledger_entry = db.query(LedgerEntry).filter(LedgerEntry.account_id == account_id).one()
    audit_entry = db.query(AdminAuditEntry).filter(AdminAuditEntry.account_id == account_id).one()
    assert result["balance"] == "995.75"
    assert position.direction == "SELL"
    assert position.realized_pnl == Decimal("-4.25")
    assert account.balance == Decimal("995.75")
    assert account.realized_pnl == Decimal("-4.25")
    assert ledger_entry.transaction_type == "ADMIN HISTORY CORRECTION"
    assert ledger_entry.amount == Decimal("-14.25")
    assert audit_entry.action == "HISTORY_EDIT"
    assert audit_entry.reason == "Correct execution details"
    db.close()


def test_admin_routes_reject_regular_users(admin_environment):
    _engine, _test_session, _account_id, _position_id, _admin_id, monkeypatch = admin_environment
    monkeypatch.setattr(
        main,
        "current_user",
        lambda _authorization: SimpleNamespace(id=2, role="user"),
    )

    with pytest.raises(HTTPException) as error:
        main.admin_accounts("Bearer user-token")

    assert error.value.status_code == 403
