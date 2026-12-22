"""Environment configuration for The House Cup."""
from dataclasses import dataclass
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


@dataclass(frozen=True)
class Config:
    discord_token: str
    groq_api_key: str
    guild_ids: tuple[int, ...]
    database_path: str
    health_host: str
    health_port: int

    @property
    def guild_id(self) -> int | None:
        """Backward-compatible first configured guild ID."""
        return self.guild_ids[0] if self.guild_ids else None


def load_config() -> Config:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not token:
        raise RuntimeError("DISCORD_TOKEN is missing. Add it to your hosting environment.")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing. Add it to your hosting environment.")

    raw_ids = os.getenv("GUILD_IDS", "").strip() or os.getenv("GUILD_ID", "").strip()
    try:
        guild_ids = tuple(dict.fromkeys(int(part.strip()) for part in raw_ids.split(",") if part.strip()))
        if any(guild_id <= 0 for guild_id in guild_ids):
            raise ValueError("Guild IDs must be positive integers.")
    except ValueError as exc:
        raise RuntimeError("GUILD_IDS must be comma-separated numeric Discord server IDs.") from exc

    database_path = os.getenv("DATABASE_PATH", "").strip() or "data/house_cup.sqlite3"
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    try:
        health_port = int(os.getenv("HEALTH_PORT", "10000"))
    except ValueError as exc:
        raise RuntimeError("HEALTH_PORT must be a number.") from exc

    if not 1 <= health_port <= 65535:
        raise RuntimeError("HEALTH_PORT must be between 1 and 65535.")

    return Config(
        discord_token=token,
        groq_api_key=api_key,
        guild_ids=guild_ids,
        database_path=database_path,
        health_host=os.getenv("HEALTH_HOST", "").strip() or "0.0.0.0",
        health_port=health_port,
    )
