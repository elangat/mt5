from app.database import SessionLocal, init_db
from app.models import TradingAccount, User


def seed_demo() -> None:
    init_db()
    db = SessionLocal()
    if not db.query(User).first():
        user = User(email="demo@aurum.local", password_hash="unused", name="Demo Trader", role="user")
        db.add(user)
        db.flush()
        db.add(TradingAccount(user_id=user.id, balance="21857.83", realized_pnl="0"))
        db.commit()
    db.close()
