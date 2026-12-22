from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Record
from app.db.session import get_db
from app.dependencies import fetch, identity

router = APIRouter()


@router.post("/audit/transactions/{transaction_id}/sync")
async def sync(transaction_id: UUID, user=Depends(identity), db: AsyncSession = Depends(get_db)):
    owner, token = user
    events = await fetch(token, f"transactions/{transaction_id}/events")
    for event in events:
        data = {"transaction_id": str(transaction_id), "action": event["action"],
                "timestamp": event["timestamp"]}
        await db.execute(insert(Record).values(owner=owner, id=UUID(event["id"]), data=data)
                         .on_conflict_do_nothing())
    await db.commit()
    return {"checked": len(events)}


@router.get("/audit/transactions/{transaction_id}")
async def timeline(transaction_id: UUID, user=Depends(identity), db: AsyncSession = Depends(get_db)):
    stmt = select(Record).where(Record.owner == user[0],
                                Record.data["transaction_id"].as_string() == str(transaction_id))
    rows = await db.scalars(stmt.order_by(Record.data["timestamp"].as_string(), Record.id))
    return [dict(row.data, id=row.id) for row in rows]
