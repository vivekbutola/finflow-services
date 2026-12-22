from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Record
from app.db.session import get_db
from app.dependencies import fetch, identity

router = APIRouter()


@router.post("/notifications/sync")
async def sync(user=Depends(identity), db: AsyncSession = Depends(get_db)):
    owner, token = user
    payload = await fetch(token, "transactions", page_size=100)
    for tx in payload["items"]:
        outgoing = tx["initiated_by_user_id"] == str(owner)
        data = {"status": tx["status"], "amount": tx["amount"], "currency": tx["currency"],
                "direction": "Sent" if outgoing else "Received", "updated_at": tx["updated_at"]}
        stmt = insert(Record).values(owner=owner, id=UUID(tx["id"]), data=data, is_read=False)
        # Only a newer source timestamp may replace a read notification.
        await db.execute(stmt.on_conflict_do_update(
            index_elements=[Record.owner, Record.id],
            set_={"data": data, "is_read": False},
            where=Record.data["updated_at"].as_string() < tx["updated_at"]))
    await db.commit()
    return {"checked": len(payload["items"])}


@router.get("/notifications")
async def inbox(user=Depends(identity), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Record).where(Record.owner == user[0])
                            .order_by(Record.data["updated_at"].as_string().desc()).limit(100))
    return [dict(row.data, id=row.id, is_read=row.is_read) for row in rows]


@router.patch("/notifications/{item_id}/read")
async def read(item_id: UUID, user=Depends(identity), db: AsyncSession = Depends(get_db)):
    row = await db.get(Record, (user[0], item_id))
    if row is None:
        raise HTTPException(404, "Notification not found")
    row.is_read = True
    await db.commit()
    return {"is_read": True}
