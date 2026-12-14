"""Audit trail for every tool call and agent execution (success, denial or failure)."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Session


class Base(DeclarativeBase):
    pass


class AuditRecord(Base):
    __tablename__ = "agent_execution_audit"
    id = Column(String(36), primary_key=True)
    parent_id = Column(String(36), nullable=True)       # agent execution that triggered a tool call
    ts = Column(DateTime(timezone=True), nullable=False)
    user_id = Column(String(64), nullable=False)
    role = Column(String(64), nullable=False)
    action = Column(String(16), nullable=False)          # tool | agent
    name = Column(String(64), nullable=False)
    company_code = Column(String(8))
    fiscal_year = Column(Integer)
    period = Column(Integer)
    inputs = Column(Text)
    status = Column(String(16), nullable=False)          # ok | denied | invalid | error
    error_code = Column(String(64))
    duration_ms = Column(Integer)
    result_digest = Column(String(64))                   # SHA-256 of the result payload
    rules_version = Column(String(64))
    source_system = Column(String(64))
    data_label = Column(String(16))


class ReviewRecord(Base):
    """A person's review note on an exception. Recording one changes nothing in SAP."""
    __tablename__ = "exception_review"
    id = Column(String(36), primary_key=True)
    ts = Column(DateTime(timezone=True), nullable=False)
    company_code = Column(String(8), nullable=False)
    fiscal_year = Column(Integer, nullable=False)
    period = Column(Integer, nullable=False)
    exception_id = Column(String(40), nullable=False)
    decision = Column(String(24), nullable=False)        # explained | follow_up
    note = Column(Text)
    user_id = Column(String(64), nullable=False)
    role = Column(String(64), nullable=False)


class ExchangeRate(Base):
    """Maintained rate: 1 unit of `currency` = `rate` units of the reporting currency, for one fiscal period and rate type."""
    __tablename__ = "exchange_rate_period"
    currency = Column(String(3), primary_key=True)
    fiscal_year = Column(Integer, primary_key=True)
    period = Column(Integer, primary_key=True)
    rate_type = Column(String(8), primary_key=True)      # closing | average
    rate = Column(String(24), nullable=False)            # decimal string
    updated_by = Column(String(64), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class AuditStore:
    def __init__(self, url: str | None = None):
        url = url or os.environ.get("DATABASE_URL", "sqlite:///./finance_agents.db")
        kwargs = {}
        if url.startswith("sqlite"):
            from sqlalchemy.pool import StaticPool
            kwargs = {"connect_args": {"check_same_thread": False}}
            if ":memory:" in url:
                kwargs["poolclass"] = StaticPool
        self.engine = create_engine(url, **kwargs)
        Base.metadata.create_all(self.engine)

    def record(self, **fields) -> str:
        rid = fields.pop("id", None) or str(uuid.uuid4())
        result = fields.pop("result", None)
        if result is not None:
            fields["result_digest"] = hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()
        if isinstance(fields.get("inputs"), dict):
            fields["inputs"] = json.dumps(fields["inputs"], sort_keys=True, default=str)
        with Session(self.engine) as s:
            s.add(AuditRecord(id=rid, ts=datetime.now(timezone.utc), **fields))
            s.commit()
        return rid

    # ---- exchange rates to the reporting currency
    def exchange_rates(self) -> dict:
        import json as _json
        from pathlib import Path
        cfg = _json.loads((Path(__file__).parent / "rules" / "exchange_rates.json").read_text())
        with Session(self.engine) as s:
            rows = s.scalars(select(ExchangeRate)).all()
            if not rows:
                now = datetime.now(timezone.utc)
                for cur, types in cfg["rates"].items():
                    for rate_type, periods in types.items():
                        for period, rate in periods.items():
                            s.add(ExchangeRate(currency=cur, fiscal_year=cfg["fiscal_year"], period=int(period), rate_type=rate_type,
                                               rate=rate, updated_by="default (synthetic)", updated_at=now))
                s.commit()
                rows = s.scalars(select(ExchangeRate)).all()
            rows = sorted(rows, key=lambda r: (r.currency, r.fiscal_year, r.period, r.rate_type))
            return {"reporting_currency": cfg["reporting_currency"], "rate_types": cfg["rate_types"], "policy": cfg["policy"],
                    "rates": [{"currency": r.currency, "fiscal_year": r.fiscal_year, "period": r.period, "rate_type": r.rate_type,
                               "rate": r.rate, "updated_by": r.updated_by, "updated_at": r.updated_at.isoformat()} for r in rows]}

    def set_exchange_rate(self, currency: str, fiscal_year: int, period: int, rate_type: str, rate: str, user_id: str) -> dict:
        self.exchange_rates()                                # make sure defaults are seeded
        with Session(self.engine) as s:
            key = (currency, fiscal_year, period, rate_type)
            row = s.get(ExchangeRate, key)
            if row is None:
                row = ExchangeRate(currency=currency, fiscal_year=fiscal_year, period=period, rate_type=rate_type)
                s.add(row)
            row.rate, row.updated_by, row.updated_at = rate, user_id, datetime.now(timezone.utc)
            s.commit()
        return self.exchange_rates()

    def add_review(self, **fields) -> dict:
        rec = ReviewRecord(id=str(uuid.uuid4()), ts=datetime.now(timezone.utc), **fields)
        with Session(self.engine) as s:
            s.add(rec)
            s.commit()
            return self._review(rec)

    @staticmethod
    def _review(r: "ReviewRecord") -> dict:
        return {"id": r.id, "ts": r.ts.isoformat(), "company_code": r.company_code, "fiscal_year": r.fiscal_year,
                "period": r.period, "exception_id": r.exception_id, "decision": r.decision, "note": r.note,
                "user_id": r.user_id, "role": r.role}

    def reviews(self, company_code: str, fiscal_year: int, period: int) -> list[dict]:
        with Session(self.engine) as s:
            rows = s.scalars(select(ReviewRecord).where(ReviewRecord.company_code == company_code,
                                                         ReviewRecord.fiscal_year == fiscal_year,
                                                         ReviewRecord.period == period).order_by(ReviewRecord.ts)).all()
            return [self._review(r) for r in rows]

    def recent(self, limit: int = 100) -> list[dict]:
        with Session(self.engine) as s:
            rows = s.scalars(select(AuditRecord).order_by(AuditRecord.ts.desc()).limit(limit)).all()
            return [{c.name: (getattr(r, c.name).isoformat() if c.name == "ts" else getattr(r, c.name))
                     for c in AuditRecord.__table__.columns} for r in rows]
