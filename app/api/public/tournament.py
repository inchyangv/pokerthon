"""Public tournament standings: eliminated players with their place, and who is still alive."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_session
from app.models.account import Account
from app.models.hand import HandAction
from app.models.table import SeatStatus, Table, TableSeat, TableStatus

router = APIRouter(prefix="/v1/public/tournament", tags=["tournament"])


@router.get("/standings")
async def standings(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Final places so far (1 = champion) plus the players still in, by chips."""
    rows = (await session.execute(
        select(HandAction)
        .where(HandAction.action_type.in_(["PLAYER_ELIMINATED", "TOURNAMENT_WINNER"]))
        .order_by(HandAction.id)
    )).scalars().all()

    names = {
        a.id: a.nickname
        for a in (await session.execute(
            select(Account).where(Account.id.in_({r.actor_account_id for r in rows if r.actor_account_id}))
        )).scalars().all()
    } if rows else {}

    placed = []
    for r in rows:
        place = json.loads(r.payload_json).get("place") if r.payload_json else None
        if place is not None:
            placed.append({
                "place": place,
                "nickname": names.get(r.actor_account_id),
                "hand_id": r.hand_id,
                "at": r.created_at.isoformat() if r.created_at else None,
            })
    placed.sort(key=lambda p: p["place"])

    alive_rows = (await session.execute(
        select(Account.nickname, Account.wallet_balance, Table.table_no)
        .join(TableSeat, TableSeat.account_id == Account.id)
        .join(Table, Table.id == TableSeat.table_id)
        .where(
            Table.status.in_([TableStatus.OPEN, TableStatus.PAUSED]),
            TableSeat.seat_status.in_([SeatStatus.SEATED, SeatStatus.LEAVING_AFTER_HAND]),
        )
        .order_by(Account.wallet_balance.desc(), Account.nickname)
    )).all()
    champion = next((p["nickname"] for p in placed if p["place"] == 1), None)
    return {
        "tournament_mode": settings.TOURNAMENT_MODE,
        "champion": champion,
        "remaining": len(alive_rows),
        "alive": [{"nickname": n, "chips": c, "table_no": t} for n, c, t in alive_rows],
        "eliminated": placed,
    }
