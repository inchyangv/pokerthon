"""Consecutive-timeout tracking so absent players don't stall the table.

State is in memory (single process); a restart forgives everyone, which is fine.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import settings

_consecutive_timeouts: dict[int, int] = {}


def record_timeout(account_id: int) -> None:
    _consecutive_timeouts[account_id] = _consecutive_timeouts.get(account_id, 0) + 1


def reset(account_id: int) -> None:
    _consecutive_timeouts.pop(account_id, None)


def clear_all() -> None:
    _consecutive_timeouts.clear()


def is_sitting_out(account_id: int) -> bool:
    limit = settings.SIT_OUT_AFTER_TIMEOUTS
    return limit > 0 and _consecutive_timeouts.get(account_id, 0) >= limit


def action_deadline(account_id: int) -> datetime:
    """When this player's turn times out, starting now."""
    seconds = settings.SIT_OUT_ACTION_SECONDS if is_sitting_out(account_id) else settings.ACTION_TIMEOUT_SECONDS
    return datetime.now(timezone.utc) + timedelta(seconds=seconds)
