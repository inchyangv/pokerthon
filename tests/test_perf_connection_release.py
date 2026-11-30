"""DB connections must not be held while waiting, and waiters wake only after commit."""
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.bots import runner
from app.models.account import Account
from app.models.bot import BotProfile
from app.models.hand import Hand, HandAction
from app.models.table import Table
from app.services import snapshot_service
from app.services.bot_service import create_bot, seat_bot
from app.services.hand_service import start_hand
from app.services.table_service import create_table


async def _two_bot_hand(session):
    await create_table(session, 1)
    for name in ("b1", "b2"):
        result = await create_bot(session, "FISH", name)
        await seat_bot(session, result["bot_id"], 1)
    table = (await session.execute(select(Table))).scalar_one()
    hand = await start_hand(session, table.id)
    actor = (await session.execute(
        select(BotProfile).join(Account, Account.id == BotProfile.account_id)
        .where(Account.nickname == ("b1" if hand.action_seat_no == 1 else "b2"))
    )).scalar_one()
    return table, hand, actor


@pytest.mark.asyncio
async def test_bot_releases_connection_while_thinking(db_session, monkeypatch):
    _, hand, actor = await _two_bot_hand(db_session)
    held_during_sleep = []

    async def fake_sleep(_):
        held_during_sleep.append(db_session.in_transaction())

    # Replace only the runner's view of asyncio, not asyncio.sleep globally.
    monkeypatch.setattr(runner, "asyncio", SimpleNamespace(sleep=fake_sleep))
    await runner._process_bot_turn(db_session, actor)

    assert held_during_sleep == [False]
    actions = (await db_session.execute(
        select(HandAction).where(HandAction.hand_id == hand.id, HandAction.actor_account_id == actor.account_id,
                                 HandAction.action_type.notlike("POST_%"))
    )).scalars().all()
    assert len(actions) == 1


@pytest.mark.asyncio
async def test_bump_snapshot_does_not_wake_waiters_before_commit(db_session):
    table = await create_table(db_session, 1)
    event = snapshot_service.get_table_event(table.id)
    await snapshot_service.bump_snapshot(db_session, table.id)
    assert not event.is_set()
    await db_session.commit()
    snapshot_service.fire_table_event(table.id)
    assert event.is_set()


@pytest.mark.asyncio
async def test_long_poll_releases_connection_while_waiting(db_session, monkeypatch):
    from app.api.private import state

    table = await create_table(db_session, 1)
    held = []

    async def fake_wait(event, wait_ms):
        held.append(db_session.in_transaction())
        return False

    monkeypatch.setattr(state, "wait_for_event", fake_wait)
    await state.get_game_state(1, since_version=0, wait_ms=1000, session=db_session, account_id=1)
    assert held == [False]
