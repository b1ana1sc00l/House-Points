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
    guild_id: int | None
    database_path: str
    health_host: str
    health_port: int


def load_config() -> Config:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not token:
        raise RuntimeError("DISCORD_TOKEN is missing. Add it to your hosting environment.")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing. Add it to your hosting environment.")

    raw_guild_id = os.getenv("GUILD_ID", "").strip()
    try:
        guild_id = int(raw_guild_id) if raw_guild_id else None
    except ValueError as exc:
        raise RuntimeError("GUILD_ID must be a numeric Discord server ID.") from exc

    database_path = os.getenv("DATABASE_PATH", "data/house_cup.sqlite3").strip()
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)

    try:
        health_port = int(os.getenv("HEALTH_PORT", "10000"))
    except ValueError as exc:
        raise RuntimeError("HEALTH_PORT must be a number.") from exc

    return Config(
        discord_token=token,
        groq_api_key=api_key,
        guild_id=guild_id,
        database_path=database_path,
        health_host=os.getenv("HEALTH_HOST", "0.0.0.0"),
        health_port=health_port,
    )
