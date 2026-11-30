"""With BOTS_REQUIRE_HUMAN, bot-only tables stay idle until a human sits."""
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.bots import runner
from app.config import settings
from app.models.account import Account
from app.models.hand import Hand
from app.services.bot_service import create_bot, seat_bot
from app.services.seat_service import sit
from app.services.table_service import create_table


@pytest.mark.asyncio
async def test_hand_starts_only_after_a_human_sits(db_engine, db_session, monkeypatch):
    monkeypatch.setattr(settings, "BOTS_REQUIRE_HUMAN", True)
    monkeypatch.setattr(settings, "TOURNAMENT_START_AT", None)
    monkeypatch.setattr(runner, "async_session_factory", async_sessionmaker(db_engine, expire_on_commit=False))

    await create_table(db_session, 1)
    for name in ("b1", "b2"):
        bot = await create_bot(db_session, "FISH", name)
        await seat_bot(db_session, bot["bot_id"], 1)

    async def hand_count():
        return (await db_session.execute(select(func.count(Hand.id)))).scalar_one()

    await runner._auto_start_hands()
    assert await hand_count() == 0

    human = Account(nickname="person", wallet_balance=40)
    db_session.add(human)
    await db_session.commit()
    await sit(db_session, human.id, 1, None)

    await runner._auto_start_hands()
    assert await hand_count() == 1
