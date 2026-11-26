from decimal import Decimal


def buy_pnl(entry: Decimal, exit_price: Decimal, lots: Decimal, contract_size: Decimal, commission: Decimal) -> Decimal:
    return (exit_price - entry) * contract_size * lots - commission


def sell_pnl(entry: Decimal, exit_price: Decimal, lots: Decimal, contract_size: Decimal, commission: Decimal) -> Decimal:
    return (entry - exit_price) * contract_size * lots - commission


def test_buy_pnl():
    assert buy_pnl(Decimal("3573.48"), Decimal("3574.48"), Decimal("0.10"), Decimal("100"), Decimal("1")) == Decimal("9")


def test_sell_pnl():
    assert sell_pnl(Decimal("3573.48"), Decimal("3572.48"), Decimal("0.10"), Decimal("100"), Decimal("1")) == Decimal("9")
