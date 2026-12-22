from datetime import date
from decimal import Decimal
from uuid import uuid4
from pydantic import BaseModel
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Record
from app.db.session import get_db
from app.dependencies import fetch, identity

router = APIRouter()


class Period(BaseModel):
    start: date
    end: date


@router.post("/reports/statements", status_code=201)
async def generate(period: Period, user=Depends(identity), db: AsyncSession = Depends(get_db)):
    if not 0 <= (period.end - period.start).days <= 365:
        raise HTTPException(422, "Select 1 to 366 days")
    dates = period.model_dump(mode="json")
    entries = await fetch(user[1], "wallet/ledger", **dates)
    totals = {"CREDIT": Decimal(0), "DEBIT": Decimal(0)}
    for entry in entries:
        totals[entry["entry_type"]] += Decimal(entry["amount"])
    data = dict(dates, currency="INR", credits=str(totals["CREDIT"]),
                debits=str(totals["DEBIT"]), entries=entries)
    key = uuid4()
    db.add(Record(id=key, owner=user[0], data=data))
    await db.commit()
    return dict(data, id=key)


@router.get("/reports/statements")
async def history(user=Depends(identity), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Record).where(Record.owner == user[0])
                            .order_by(Record.created_at.desc()).limit(20))
    return [dict(id=row.id, start=row.data["start"], end=row.data["end"],
                 created_at=row.created_at) for row in rows]


@router.get("/reports/statements/{report_id}")
async def statement(report_id: UUID, user=Depends(identity), db: AsyncSession = Depends(get_db)):
    row = await db.get(Record, (user[0], report_id))
    if not row:
        raise HTTPException(404, "Statement not found")
    return dict(row.data, id=row.id)
