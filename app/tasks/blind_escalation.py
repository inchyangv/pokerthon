"""Automatic blind escalation background task.

Blinds rise every BLIND_LEVEL_HOURS hours from TOURNAMENT_START_AT,
indefinitely, following the formula:
  level n (0-based) → SB = n+1, BB = (n+1)*2
  e.g. 1/2 → 2/4 → 3/6 → 4/8 → 5/10 → 6/12 → ...
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

_POLL_INTERVAL = 60  # seconds


def parse_schedule(text: str) -> list[tuple[int, int]]:
    """Parse "10/20,15/30" into [(10, 20), (15, 30)]. Raises ValueError if malformed."""
    levels = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        sb_s, bb_s = part.split("/")
        sb, bb = int(sb_s), int(bb_s)
        if sb <= 0 or bb < sb:
            raise ValueError(f"invalid blind level {part!r}")
        levels.append((sb, bb))
    return levels


def blinds_for_level(level: int) -> tuple[int, int]:
    """Return (small_blind, big_blind) for 0-based level. Infinite schedule."""
    schedule = parse_schedule(settings.BLIND_SCHEDULE)
    if schedule:
        if level < len(schedule):
            return schedule[level]
        # Past the list: keep growing 50% per level so the game always ends.
        sb, bb = schedule[-1]
        factor = 1.5 ** (level - len(schedule) + 1)
        return round(sb * factor), round(bb * factor)
    sb = level + 1
    return sb, sb * 2


def level_seconds() -> float:
    if settings.BLIND_LEVEL_MINUTES > 0:
        return settings.BLIND_LEVEL_MINUTES * 60.0
    return settings.BLIND_LEVEL_HOURS * 3600.0


def get_current_level(now: datetime | None = None) -> int:
    """Return 0-based blind level for the given moment. Uncapped."""
    if settings.TOURNAMENT_START_AT is None:
        return 0
    if now is None:
        now = datetime.now(timezone.utc)
    start = settings.TOURNAMENT_START_AT
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if now < start:
        return 0
    return int((now - start).total_seconds() // level_seconds())


def get_blind_level_info(now: datetime | None = None) -> dict[str, Any]:
    """Return current blind level info for display in the viewer."""
    if now is None:
        now = datetime.now(timezone.utc)
    enabled = settings.TOURNAMENT_START_AT is not None

    if not enabled:
        return {
            "enabled": False,
            "waiting": False,
            "level": 1,
            "small_blind": 1,
            "big_blind": 2,
            "tournament_start_at": None,
            "next_level_at": None,
            "next_small_blind": None,
            "next_big_blind": None,
        }

    start = settings.TOURNAMENT_START_AT
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)

    # Before tournament starts: show countdown to start
    if now < start:
        sb0, bb0 = blinds_for_level(0)
        return {
            "enabled": True,
            "waiting": True,
            "level": 0,
            "small_blind": sb0,
            "big_blind": bb0,
            "tournament_start_at": start.isoformat(),
            "next_level_at": None,
            "next_small_blind": None,
            "next_big_blind": None,
        }

    level = get_current_level(now)
    sb, bb = blinds_for_level(level)
    next_level_at = start + timedelta(seconds=(level + 1) * level_seconds())
    next_sb, next_bb = blinds_for_level(level + 1)

    return {
        "enabled": True,
        "waiting": False,
        "level": level + 1,           # 1-indexed for display
        "small_blind": sb,
        "big_blind": bb,
        "tournament_start_at": start.isoformat(),
        "next_level_at": next_level_at.isoformat(),
        "next_small_blind": next_sb,
        "next_big_blind": next_bb,
    }


async def _apply_blinds_if_needed() -> None:
    now = datetime.now(timezone.utc)
    level = get_current_level(now)
    sb, bb = blinds_for_level(level)

    from sqlalchemy import select

    from app.database import async_session_factory
    from app.models.table import Table, TableStatus

    async with async_session_factory() as session:
        result = await session.execute(
            select(Table).where(Table.status != TableStatus.CLOSED)
        )
        tables = list(result.scalars().all())

        updated = []
        for table in tables:
            if table.small_blind != sb or table.big_blind != bb:
                table.small_blind = sb
                table.big_blind = bb
                updated.append(table.table_no)

        if updated:
            await session.commit()
            logger.info(
                "Blind escalation: level=%d blinds=%d/%d applied to tables %s",
                level + 1, sb, bb, updated,
            )


async def _start_all_eligible_tables() -> None:
    """Resume PAUSED tables then start hands on every OPEN table with >= 2 seated players."""
    from sqlalchemy import select

    from app.core.table_lock import get_table_lock
    from app.database import async_session_factory
    from app.models.table import SeatStatus, Table, TableSeat, TableStatus
    from app.services.hand_service import get_active_hand, start_hand

    # First, resume any PAUSED tables so they're eligible for hand start
    async with async_session_factory() as session:
        paused_result = await session.execute(
            select(Table).where(Table.status == TableStatus.PAUSED)
        )
        paused_tables = list(paused_result.scalars().all())
        for t in paused_tables:
            t.status = TableStatus.OPEN
            logger.info("Tournament start: resumed PAUSED table %d", t.table_no)
        if paused_tables:
            await session.commit()

    async with async_session_factory() as session:
        result = await session.execute(
            select(Table).where(Table.status == TableStatus.OPEN)
        )
        tables = list(result.scalars().all())

    for table in tables:
        try:
            async with async_session_factory() as session:
                active = await get_active_hand(session, table.id)
                if active is not None:
                    continue

                seats_result = await session.execute(
                    select(TableSeat).where(TableSeat.table_id == table.id)
                )
                eligible = [
                    s for s in seats_result.scalars().all()
                    if s.seat_status in (SeatStatus.SEATED, SeatStatus.LEAVING_AFTER_HAND)
                    and s.stack > 0
                ]
                if len(eligible) < 2:
                    logger.warning(
                        "Tournament start: table %d has only %d eligible player(s), skipping",
                        table.table_no, len(eligible),
                    )
                    continue

                async with get_table_lock(table.table_no):
                    active_recheck = await get_active_hand(session, table.id)
                    if active_recheck is not None:
                        continue
                    hand = await start_hand(session, table.id)
                    if hand:
                        logger.info(
                            "Tournament start: hand #%d started at table %d (%d players)",
                            hand.hand_no, table.table_no, len(eligible),
                        )
        except Exception:
            logger.exception("Error starting hand at table %d on tournament start", table.table_no)


async def tournament_start_loop() -> None:
    """One-shot: sleep until TOURNAMENT_START_AT, then kick off all table hands."""
    if settings.TOURNAMENT_START_AT is None:
        return

    now = datetime.now(timezone.utc)
    start = settings.TOURNAMENT_START_AT
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)

    if now < start:
        wait_secs = (start - now).total_seconds()
        logger.info(
            "Tournament hand start scheduled in %.0fs (at %s KST)",
            wait_secs, start.isoformat(),
        )
        await asyncio.sleep(wait_secs)

    logger.info("Tournament start time reached — auto-starting all eligible tables")
    try:
        await _start_all_eligible_tables()
    except Exception:
        logger.exception("Error in tournament_start_loop")


async def blind_escalation_loop() -> None:
    if settings.TOURNAMENT_START_AT is None:
        logger.info("Blind escalation disabled (TOURNAMENT_START_AT not set)")
        return

    logger.info(
        "Blind escalation started: start=%s schedule=%s interval=%.0fs",
        settings.TOURNAMENT_START_AT.isoformat(),
        settings.BLIND_SCHEDULE or "SB=n+1,BB=(n+1)*2",
        level_seconds(),
    )
    while True:
        try:
            await _apply_blinds_if_needed()
        except Exception:
            logger.exception("Error in blind_escalation_loop")
        await asyncio.sleep(_POLL_INTERVAL)
