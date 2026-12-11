from datetime import datetime
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    PORT: int = 8000
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/pokerthon"
    ADMIN_PASSWORD: str = "changeme"
    APP_ENCRYPTION_KEY: str = "changeme_32_char_key_here_______"
    ACTION_TIMEOUT_SECONDS: int = 600
    TABLE_BUYIN: int = 40
    SMALL_BLIND: int = 1
    BIG_BLIND: int = 2

    # Tournament blind escalation
    # Set to ISO datetime string to enable auto escalation, e.g. "2026-04-01T10:00:00+09:00"
    TOURNAMENT_START_AT: datetime | None = None
    BLIND_LEVEL_HOURS: int = 48

    # Explicit blind schedule, e.g. "10/20,15/30,25/50". Empty = legacy SB=n+1 formula.
    # Past the last level, blinds grow by 50% per level.
    BLIND_SCHEDULE: str = ""
    # Level length in minutes. 0 = use BLIND_LEVEL_HOURS.
    BLIND_LEVEL_MINUTES: int = 0

    # On action timeout: check instead of fold when checking is free.
    TIMEOUT_CHECK_WHEN_FREE: bool = False
    # After this many consecutive timeouts a player is "sitting out": their turns
    # time out after SIT_OUT_ACTION_SECONDS. 0 disables. Resets on any real action.
    SIT_OUT_AFTER_TIMEOUTS: int = 0
    SIT_OUT_ACTION_SECONDS: int = 2

    # Tournament mode: blocks chip grant endpoint to prevent mid-tournament top-ups
    TOURNAMENT_MODE: bool = False

    # Merge tables automatically when survivors fit on fewer tables.
    # Set to false to keep a fixed set of tables (e.g. practice period).
    AUTO_CONSOLIDATE: bool = True

    # Header carrying the real client IP, set by a trusted reverse proxy
    # (Railway: "x-real-ip"). Leave empty when clients connect directly.
    CLIENT_IP_HEADER: str = ""

    # Bot settings
    BOT_ENABLED: bool = True
    # Only auto-start hands at tables where at least one human is seated.
    BOTS_REQUIRE_HUMAN: bool = False
    BOT_POLL_INTERVAL: float = 2.0
    BOT_ACTION_DELAY_MIN: float = 30.0
    BOT_ACTION_DELAY_MAX: float = 60.0
    BOT_AUTO_SEED: bool = False
    BOT_INITIAL_CHIPS: int = 1000
    BOT_AUTO_RESEAT: bool = True   # refill chips and reseat evicted bots
    BOT_RESEAT_CHIPS: int = 1000   # chips granted on each reseat

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
