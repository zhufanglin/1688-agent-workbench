"""Conservative, durable A5 reservation ledger. Reservations are not invoices.

This single-host trial shares a fixed CNY 5 / one-image allowance across callers.
Prices are operator-verified per-request ceilings, NOT per-token prices.
Never refund automatically: a failed/unknown request may have been billed.
"""
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path
from uuid import uuid4


class BudgetBlocked(ValueError):
    pass


class BudgetGuard:
    LIMIT = 5_000_000

    def __init__(self, path: Path, prices: dict, *, enforce_limits: bool = True):
        self.enforce_limits = enforce_limits
        self.path = Path(path)
        self.prices = dict(prices)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS reservations (id TEXT PRIMARY KEY, kind TEXT NOT NULL, model TEXT NOT NULL, context TEXT NOT NULL, units INTEGER NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)')

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def reserve(self, kind: str, model: str, context: str) -> str:
        if kind not in {'text', 'image'}:
            raise BudgetBlocked('不支持的计费类型，已停止调用。')
        try:
            unpriced = (not self.enforce_limits and kind=='text' and model=='glm-5-3-flash-260828'
                        and f'{kind}:{model}' not in self.prices)
            price = Decimal('0') if unpriced else Decimal(str(self.prices.get(f'{kind}:{model}')))
            if not price.is_finite() or (price <= 0 and not unpriced) or price > 5:
                raise InvalidOperation
            units = int((price * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
        except (InvalidOperation, ValueError, TypeError):
            raise BudgetBlocked('尚未核验该模型的人民币单次费用上限，已阻止付费调用。') from None
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            total, images = db.execute("SELECT COALESCE(SUM(units),0), COALESCE(SUM(kind='image'),0) FROM reservations").fetchone()
            if self.enforce_limits and (total + units > self.LIMIT or (kind == 'image' and images >= 1)):
                raise BudgetBlocked('本轮 ¥5 预留预算或 1 张图片限额已用尽，已停止调用。')
            reservation = str(uuid4())
            db.execute('INSERT INTO reservations(id,kind,model,context,units) VALUES(?,?,?,?,?)', (reservation, kind, model, context, units))
        return reservation

    def status(self):
        with self._connect() as db:
            unpriced = db.execute('SELECT COUNT(*) FROM reservations WHERE units=0').fetchone()[0]
            total, images = db.execute("SELECT COALESCE(SUM(units),0), COALESCE(SUM(kind='image'),0) FROM reservations").fetchone()
        return {'currency': 'CNY', 'limits_enforced': self.enforce_limits, 'limit_cny': '5.000000' if self.enforce_limits else None, 'reserved_cny': f'{Decimal(total) / 1_000_000:.6f}',
                'remaining_cny': f'{Decimal(max(0, self.LIMIT-total)) / 1_000_000:.6f}' if self.enforce_limits else None,
                'image_requests': images, 'image_limit': 1 if self.enforce_limits else None, 'is_invoice_total': False,
                'unpriced_requests':unpriced,'cost_complete':unpriced==0}

    def has_image_reservation(self, context):
        with self._connect() as db:
            return db.execute("SELECT 1 FROM reservations WHERE kind='image' AND context=? LIMIT 1", (context,)).fetchone() is not None
