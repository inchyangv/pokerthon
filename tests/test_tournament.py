"""Deep-stack tournament support: blind schedule, timeouts, sit-out, rebalancing, places."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.account import Account, AccountStatus
from app.models.hand import HandAction, HandPlayer
from app.models.table import SeatStatus, Table, TableSeat, TableStatus
from app.services import sitout
from app.services.hand_completion import complete_hand
from app.services.table_service import apply_rebalance, plan_rebalance
from app.tasks import blind_escalation as be
from app.tasks.timeout_checker import _auto_fold
from tests.test_t4_3_hand_complete import _dummy_result, _setup_hand
from tests.test_t6_1_timeout import _setup_hand_at_action

SCHEDULE = "10/20,15/30,25/50"


# ---------------- blind schedule

def test_parse_schedule_and_growth_past_the_end(monkeypatch):
    monkeypatch.setattr(settings, "BLIND_SCHEDULE", SCHEDULE)
    assert be.parse_schedule(SCHEDULE) == [(10, 20), (15, 30), (25, 50)]
    assert [be.blinds_for_level(i) for i in range(3)] == [(10, 20), (15, 30), (25, 50)]
    assert be.blinds_for_level(3) == (38, 75)      # 1.5x the last level
    assert be.blinds_for_level(4) == (56, 112)     # keeps growing
    with pytest.raises(ValueError):
        be.parse_schedule("10/5")


def test_legacy_formula_when_no_schedule(monkeypatch):
    monkeypatch.setattr(settings, "BLIND_SCHEDULE", "")
    assert be.blinds_for_level(0) == (1, 2)
    assert be.blinds_for_level(3) == (4, 8)


def test_levels_advance_by_minutes(monkeypatch):
    start = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(settings, "TOURNAMENT_START_AT", start)
    monkeypatch.setattr(settings, "BLIND_SCHEDULE", SCHEDULE)
    monkeypatch.setattr(settings, "BLIND_LEVEL_MINUTES", 15)
    assert be.get_current_level(start + timedelta(minutes=14, seconds=59)) == 0
    assert be.get_current_level(start + timedelta(minutes=15)) == 1
    info = be.get_blind_level_info(start + timedelta(minutes=16))
    assert (info["small_blind"], info["big_blind"], info["level"]) == (15, 30, 2)
    assert info["next_small_blind"] == 25
    assert info["next_level_at"] == (start + timedelta(minutes=30)).isoformat()


# ---------------- timeouts and sit-out

async def _hand_where_check_is_free(session, table_no):
    table, hand, acc1, acc2 = await _setup_hand_at_action(session, table_no, deadline_delta_seconds=-10)
    hp1 = (await session.execute(
        select(HandPlayer).where(HandPlayer.hand_id == hand.id, HandPlayer.account_id == acc1.id)
    )).scalar_one()
    hp1.round_contribution = hand.current_bet  # nothing to call
    await session.commit()
    return hand, hp1, acc1


@pytest.mark.asyncio
async def test_timeout_checks_when_free(db_session: AsyncSession, monkeypatch):
    monkeypatch.setattr(settings, "TIMEOUT_CHECK_WHEN_FREE", True)
    sitout.clear_all()
    hand, hp1, acc1 = await _hand_where_check_is_free(db_session, 911)
    with patch("app.services.hand_completion.asyncio.ensure_future"):
        await _auto_fold(db_session, hand, acc1.id)
    await db_session.refresh(hp1)
    assert hp1.folded is False
    action = (await db_session.execute(
        select(HandAction).where(HandAction.hand_id == hand.id, HandAction.action_type == "CHECK")
    )).scalar_one()
    # Must count as a real action, or the betting round could never complete.
    assert action.is_system_action is False
    assert json.loads(action.payload_json) == {"auto": "timeout"}


@pytest.mark.asyncio
async def test_timeout_still_folds_when_facing_a_bet(db_session: AsyncSession, monkeypatch):
    monkeypatch.setattr(settings, "TIMEOUT_CHECK_WHEN_FREE", True)
    sitout.clear_all()
    table, hand, acc1, _ = await _setup_hand_at_action(db_session, 912, deadline_delta_seconds=-10)
    with patch("app.services.hand_completion.asyncio.ensure_future"):
        await _auto_fold(db_session, hand, acc1.id)
    hp1 = (await db_session.execute(
        select(HandPlayer).where(HandPlayer.hand_id == hand.id, HandPlayer.account_id == acc1.id)
    )).scalar_one()
    assert hp1.folded is True


def test_sit_out_after_consecutive_timeouts_and_reset(monkeypatch):
    monkeypatch.setattr(settings, "SIT_OUT_AFTER_TIMEOUTS", 2)
    monkeypatch.setattr(settings, "ACTION_TIMEOUT_SECONDS", 60)
    monkeypatch.setattr(settings, "SIT_OUT_ACTION_SECONDS", 2)
    sitout.clear_all()

    def seconds():
        return round((sitout.action_deadline(7) - datetime.now(timezone.utc)).total_seconds())

    assert seconds() == 60
    sitout.record_timeout(7)
    assert seconds() == 60            # one timeout is forgiven
    sitout.record_timeout(7)
    assert sitout.is_sitting_out(7) and seconds() == 2
    sitout.reset(7)                   # any real action brings them back
    assert not sitout.is_sitting_out(7) and seconds() == 60


def test_sit_out_disabled_by_default():
    sitout.clear_all()
    for _ in range(5):
        sitout.record_timeout(1)
    assert not sitout.is_sitting_out(1)


# ---------------- rebalancing planner

def test_plan_none_when_balanced_or_tiny():
    assert plan_rebalance({1: 6, 2: 6}) is None
    assert plan_rebalance({1: 8, 2: 7}) is None
    assert plan_rebalance({1: 9}) is None
    assert plan_rebalance({1: 1, 2: 0}) is None


def test_plan_breaks_a_table_when_everyone_fits_on_one():
    plan = plan_rebalance({1: 5, 2: 4})
    assert plan.keep == [1] and plan.close == [2] and plan.moves == [(2, 1, 4)]


def test_plan_breaks_only_what_is_needed_with_three_tables():
    plan = plan_rebalance({1: 7, 2: 7, 3: 4})        # 18 players -> 2 tables of 9
    assert plan.keep == [1, 2] and plan.close == [3]
    assert sum(n for _, _, n in plan.moves) == 4
    assert {dst for _, dst, _ in plan.moves} == {1, 2}


def test_plan_evens_out_a_wide_gap_but_not_a_small_one():
    plan = plan_rebalance({1: 9, 2: 5})              # gap 4 -> 7/7
    assert plan.moves == [(1, 2, 2)] and plan.close == []
    assert plan_rebalance({1: 8, 2: 6}) is None       # gap 2 is left alone


def test_plan_never_overfills_a_table():
    for counts in ({1: 9, 2: 9, 3: 1}, {1: 9, 2: 6, 3: 6}, {1: 4, 2: 4, 3: 4, 4: 4}):
        plan = plan_rebalance(counts)
        final = dict(counts)
        for src, dst, n in plan.moves:
            final[src] -= n
            final[dst] += n
        assert all(final[t] == 0 for t in plan.close)
        assert all(final[t] <= 9 for t in plan.keep) and sum(final.values()) == sum(counts.values())


async def _paused_table(session, table_no, nicknames):
    table = Table(table_no=table_no, status=TableStatus.PAUSED, max_seats=9, small_blind=10, big_blind=20, buy_in=40)
    session.add(table)
    await session.flush()
    for seat_no in range(1, 10):
        seat = TableSeat(table_id=table.id, seat_no=seat_no, seat_status=SeatStatus.EMPTY, stack=0)
        if seat_no <= len(nicknames):
            acc = Account(nickname=nicknames[seat_no - 1], status=AccountStatus.ACTIVE, wallet_balance=3000)
            session.add(acc)
            await session.flush()
            seat.account_id, seat.seat_status, seat.stack = acc.id, SeatStatus.SEATED, 3000
        session.add(seat)
    await session.flush()
    return table


@pytest.mark.asyncio
async def test_apply_rebalance_moves_players_and_closes_the_empty_table(db_session: AsyncSession):
    await _paused_table(db_session, 1, [f"a{i}" for i in range(7)])
    await _paused_table(db_session, 2, [f"b{i}" for i in range(7)])
    await _paused_table(db_session, 3, [f"c{i}" for i in range(4)])
    await db_session.commit()

    summary = await apply_rebalance(db_session)
    assert summary["closed"] == [3] and sorted(summary["kept"]) == [1, 2]

    tables = {t.table_no: t for t in (await db_session.execute(select(Table))).scalars().all()}
    assert tables[3].status == TableStatus.CLOSED and tables[1].status == tables[2].status == TableStatus.OPEN
    seated = (await db_session.execute(
        select(TableSeat).where(TableSeat.account_id.isnot(None))
    )).scalars().all()
    assert len(seated) == 18 and len({s.account_id for s in seated}) == 18      # nobody lost or duplicated
    assert {s.stack for s in seated} == {3000}
    per_table = {tid: sum(1 for s in seated if s.table_id == tid) for tid in {s.table_id for s in seated}}
    assert sorted(per_table.values()) == [9, 9]
    assert not [s for s in seated if s.table_id == tables[3].id]


# ---------------- elimination places and standings

@pytest.mark.asyncio
async def test_eliminations_get_places_and_standings_endpoint(
    db_session: AsyncSession, client: AsyncClient, monkeypatch
):
    monkeypatch.setattr(settings, "TOURNAMENT_MODE", True)
    with patch("app.services.hand_completion.asyncio.ensure_future"):
        table, hand, seat_map, hp_map = await _setup_hand(
            db_session,
            [(1, 120, SeatStatus.SEATED), (2, 0, SeatStatus.SEATED), (3, 0, SeatStatus.SEATED), (4, 40, SeatStatus.SEATED)],
            table_no=820,
        )
        # Seat 3 started the hand with a bigger stack, so it must out-place seat 2.
        hp_map[3].starting_stack = 60
        await db_session.commit()
        await complete_hand(db_session, hand, _dummy_result)

    actions = (await db_session.execute(
        select(HandAction).where(HandAction.action_type == "PLAYER_ELIMINATED").order_by(HandAction.id)
    )).scalars().all()
    by_seat = {a.actor_seat_no: json.loads(a.payload_json)["place"] for a in actions}
    assert by_seat == {3: 3, 2: 4}            # 2 survivors -> places 3 and 4

    data = (await client.get("/v1/public/tournament/standings")).json()
    assert data["remaining"] == 2 and data["champion"] is None
    assert [e["place"] for e in data["eliminated"]] == [3, 4]
    assert {a["nickname"] for a in data["alive"]} == {"hc820_0", "hc820_3"}


@pytest.mark.asyncio
async def test_no_places_outside_tournament_mode(db_session: AsyncSession, monkeypatch):
    monkeypatch.setattr(settings, "TOURNAMENT_MODE", False)
    with patch("app.services.hand_completion.asyncio.ensure_future"):
        table, hand, *_ = await _setup_hand(
            db_session, [(1, 80, SeatStatus.SEATED), (2, 0, SeatStatus.SEATED)], table_no=821
        )
        await complete_hand(db_session, hand, _dummy_result)
    count = (await db_session.execute(
        select(HandAction).where(HandAction.action_type == "PLAYER_ELIMINATED")
    )).scalars().all()
    assert count == []


@pytest.mark.asyncio
async def test_rules_page_uses_live_settings(client, monkeypatch):
    monkeypatch.setattr(settings, "BLIND_SCHEDULE", "10/20,15/30")
    monkeypatch.setattr(settings, "BLIND_LEVEL_MINUTES", 15)
    monkeypatch.setattr(settings, "ACTION_TIMEOUT_SECONDS", 60)
    r = await client.get("/viewer/rules")
    assert r.status_code == 200
    body = r.text
    assert "대회 규칙" in body and "15 / 30" in body and "차례마다 60초" in body
    assert 'href="/viewer/rules"' in body
