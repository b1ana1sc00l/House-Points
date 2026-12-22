"""SQLite persistence for house assignments, points, reports and audit history."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

HOUSES = ("Gryffindor", "Hufflepuff", "Ravenclaw", "Slytherin")


class Storage:
    def __init__(self, database_path: str):
        self.database_path = database_path
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialise()

    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _db(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialise(self):
        with self._lock, self._db() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS members (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    house TEXT,
                    member_points INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS house_points (
                    guild_id INTEGER NOT NULL,
                    house TEXT NOT NULL,
                    points INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (guild_id, house)
                );
                CREATE TABLE IF NOT EXISTS sorting_reports (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    house TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS point_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    actor_id INTEGER NOT NULL,
                    target_user_id INTEGER,
                    house TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    entry_type TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS processed_point_messages (
                    guild_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS sorting_messages (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    message_created_at TEXT NOT NULL,
                    content TEXT NOT NULL,
                    stored_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, user_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS member_aliases (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    alias TEXT NOT NULL,
                    normalised_alias TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, user_id, normalised_alias)
                );
                CREATE INDEX IF NOT EXISTS idx_member_aliases_lookup
                ON member_aliases (guild_id, normalised_alias);
                CREATE INDEX IF NOT EXISTS idx_sorting_messages_user_time
                ON sorting_messages (guild_id, user_id, message_created_at);
            """)

    def get_member(self, guild_id: int, user_id: int) -> dict[str, Any]:
        with self._lock, self._db() as db:
            row = db.execute(
                "SELECT * FROM members WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            ).fetchone()
            if not row:
                return {"house": None, "member_points": 0}
            return dict(row)

    def set_house(self, guild_id: int, user_id: int, house: str | None):
        if house is not None and house not in HOUSES:
            raise ValueError("Unknown house.")
        with self._lock, self._db() as db:
            db.execute("""
                INSERT INTO members (guild_id, user_id, house)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    house=excluded.house, updated_at=CURRENT_TIMESTAMP
            """, (guild_id, user_id, house))

    def save_report(self, guild_id: int, user_id: int, house: str, report: dict):
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT INTO members (guild_id, user_id, house)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    house=excluded.house, updated_at=CURRENT_TIMESTAMP
            """, (guild_id, user_id, house))
            db.execute("""
                INSERT INTO sorting_reports (guild_id, user_id, house, report_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    house=excluded.house, report_json=excluded.report_json,
                    created_at=CURRENT_TIMESTAMP
            """, (guild_id, user_id, house, json.dumps(report, ensure_ascii=False)))
            db.commit()

    def get_report(self, guild_id: int, user_id: int) -> dict | None:
        with self._lock, self._db() as db:
            row = db.execute(
                "SELECT report_json FROM sorting_reports WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            ).fetchone()
            return json.loads(row["report_json"]) if row else None

    def get_house_points(self, guild_id: int, house: str) -> int:
        with self._lock, self._db() as db:
            row = db.execute(
                "SELECT points FROM house_points WHERE guild_id=? AND house=?",
                (guild_id, house),
            ).fetchone()
            return int(row["points"]) if row else 0

    def record_member_points(
        self, guild_id: int, actor_id: int, target_user_id: int,
        house: str, amount: int, reason: str, entry_type: str,
    ):
        if house not in HOUSES or amount == 0:
            raise ValueError("A valid house and non-zero amount are required.")
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT INTO members (guild_id, user_id, house, member_points)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    member_points=members.member_points + excluded.member_points,
                    house=COALESCE(members.house, excluded.house),
                    updated_at=CURRENT_TIMESTAMP
            """, (guild_id, target_user_id, house, amount))
            db.execute("""
                INSERT INTO house_points (guild_id, house, points) VALUES (?, ?, ?)
                ON CONFLICT(guild_id, house) DO UPDATE SET
                    points=house_points.points + excluded.points
            """, (guild_id, house, amount))
            db.execute("""
                INSERT INTO point_history
                (guild_id, actor_id, target_user_id, house, amount, reason, entry_type)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (guild_id, actor_id, target_user_id, house, amount, reason, entry_type))
            db.commit()

    def record_house_points(
        self, guild_id: int, actor_id: int, house: str,
        amount: int, reason: str, entry_type: str,
    ):
        if house not in HOUSES or amount == 0:
            raise ValueError("A valid house and non-zero amount are required.")
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT INTO house_points (guild_id, house, points) VALUES (?, ?, ?)
                ON CONFLICT(guild_id, house) DO UPDATE SET
                    points=house_points.points + excluded.points
            """, (guild_id, house, amount))
            db.execute("""
                INSERT INTO point_history
                (guild_id, actor_id, target_user_id, house, amount, reason, entry_type)
                VALUES (?, ?, NULL, ?, ?, ?, ?)
            """, (guild_id, actor_id, house, amount, reason, entry_type))
            db.commit()

    def house_leaderboard(self, guild_id: int) -> list[tuple[str, int]]:
        with self._lock, self._db() as db:
            rows = db.execute(
                "SELECT house, points FROM house_points WHERE guild_id=?",
                (guild_id,),
            ).fetchall()
        scores = {row["house"]: int(row["points"]) for row in rows}
        return sorted(((house, scores.get(house, 0)) for house in HOUSES),
                      key=lambda item: item[1], reverse=True)

    def user_leaderboard(self, guild_id: int, limit: int = 10) -> list[dict]:
        with self._lock, self._db() as db:
            rows = db.execute("""
                SELECT user_id, house, member_points FROM members
                WHERE guild_id=? AND member_points != 0
                ORDER BY member_points DESC LIMIT ?
            """, (guild_id, limit)).fetchall()
            return [dict(row) for row in rows]

    
    def store_sorting_messages(self, guild_id: int, user_id: int,
                               messages: list[tuple[int, int, str, str]]) -> int:
        """Store new messages for a member, ignoring messages already collected."""
        if not messages:
            return 0
        with self._lock, self._db() as db:
            before = db.total_changes
            db.executemany(
                """
                INSERT OR IGNORE INTO sorting_messages
                (guild_id, user_id, message_id, channel_id, message_created_at, content)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [(guild_id, user_id, message_id, channel_id, created_at, content)
                 for message_id, channel_id, created_at, content in messages],
            )
            return db.total_changes - before

    def get_sorting_messages(self, guild_id: int, user_id: int) -> list[str]:
        """Return all distinct stored messages for a member in chronological order."""
        with self._lock, self._db() as db:
            rows = db.execute(
                """
                SELECT content FROM sorting_messages
                WHERE guild_id=? AND user_id=?
                ORDER BY message_created_at ASC, message_id ASC
                """,
                (guild_id, user_id),
            ).fetchall()
            return [row["content"] for row in rows]

    def add_member_alias(self, guild_id: int, user_id: int, alias: str) -> bool:
        """Save an unambiguous alias for a member in this server."""
        alias = " ".join(alias.strip().split())[:80]
        normalised_alias = alias.casefold()
        if not alias or len(normalised_alias) < 2:
            return False
        with self._lock, self._db() as db:
            conflict = db.execute(
                "SELECT user_id FROM member_aliases WHERE guild_id=? AND normalised_alias=?",
                (guild_id, normalised_alias),
            ).fetchone()
            if conflict and int(conflict["user_id"]) != user_id:
                return False
            db.execute(
                """INSERT OR IGNORE INTO member_aliases
                   (guild_id, user_id, alias, normalised_alias) VALUES (?, ?, ?, ?)""",
                (guild_id, user_id, alias, normalised_alias),
            )
            return True

    def get_member_aliases(self, guild_id: int, user_id: int) -> list[str]:
        with self._lock, self._db() as db:
            rows = db.execute(
                "SELECT alias FROM member_aliases WHERE guild_id=? AND user_id=? ORDER BY created_at, alias",
                (guild_id, user_id),
            ).fetchall()
            return [row["alias"] for row in rows]

    def find_alias_user_ids(self, guild_id: int, alias: str) -> list[int]:
        with self._lock, self._db() as db:
            rows = db.execute(
                "SELECT user_id FROM member_aliases WHERE guild_id=? AND normalised_alias=?",
                (guild_id, " ".join(alias.casefold().split())),
            ).fetchall()
            return [int(row["user_id"]) for row in rows]

    def claim_point_message(self, guild_id: int, message_id: int) -> bool:
        """Atomically claim a Discord message so it cannot award points twice."""
        with self._lock, self._db() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO processed_point_messages (guild_id, message_id) VALUES (?, ?)",
                (guild_id, message_id),
            )
            return cursor.rowcount == 1
