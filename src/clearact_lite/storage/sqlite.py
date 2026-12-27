import json
import sqlite3
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from uuid import uuid4

from clearact_lite.core.contracts import SCHEMA_VERSION, BranchInfo, Event, Message, validate_messages
from clearact_lite.core.errors import ProtocolError

_MAX_EVENT_ID = 2**63 - 1


class SQLiteStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS metadata(version INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS branches(
                id TEXT PRIMARY KEY, parent TEXT, cutoff INTEGER
            );
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY AUTOINCREMENT, branch TEXT NOT NULL,
                kind TEXT NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS events_branch ON events(branch, id);
            CREATE INDEX IF NOT EXISTS events_branch_kind ON events(branch, kind, id);
        """)
        row = self.connection.execute("SELECT version FROM metadata").fetchone()
        if row is None:
            self.connection.execute("INSERT INTO metadata VALUES (?)", (SCHEMA_VERSION,))
            self.connection.commit()
        elif row[0] != SCHEMA_VERSION:
            self.connection.close()
            raise ProtocolError("Unsupported storage version; explicit migration required")

    def _branch(self, branch_id: str) -> tuple:
        row = self.connection.execute(
            "SELECT parent, cutoff FROM branches WHERE id=?",
            (branch_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown branch")
        return row

    def append(self, branch_id: str, kind: str, payload: dict) -> Event:
        self._branch(branch_id)
        created = datetime.now(UTC).isoformat()
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO events(branch, kind, payload, created) VALUES (?, ?, ?, ?)",
                (branch_id, kind, encoded, created),
            )
        return Event(cursor.lastrowid, branch_id, kind, payload, created)

    def events(
        self,
        branch_id: str,
        *,
        after_event: int = 0,
        through_event: int | None = None,
        kinds: tuple[str, ...] | None = None,
    ) -> list[Event]:
        parent, cutoff = self._branch(branch_id)
        # Intersect (after, through] with positive SQLite row IDs before binding integers.
        after_event = max(0, after_event)
        if through_event is not None:
            through_event = min(through_event, _MAX_EVENT_ID)
        if kinds == () or after_event >= _MAX_EVENT_ID or (through_event is not None and through_event <= after_event):
            return []
        inherited = []
        if parent is not None and cutoff > after_event:
            inherited = self.events(
                parent,
                after_event=after_event,
                through_event=cutoff if through_event is None else min(cutoff, through_event),
                kinds=kinds,
            )
        filters = ["branch=?", "id>?"]
        arguments = [branch_id, after_event]
        if through_event is not None:
            filters.append("id<=?")
            arguments.append(through_event)
        if kinds is not None:
            filters.append("kind IN (" + ", ".join("?" for _ in kinds) + ")")
            arguments.extend(kinds)
        rows = self.connection.execute(
            "SELECT id, branch, kind, payload, created FROM events WHERE " + " AND ".join(filters) + " ORDER BY id",
            arguments,
        )
        return inherited + [Event(row[0], row[1], row[2], json.loads(row[3]), row[4]) for row in rows]

    def latest_event_id(self) -> int:
        return self.connection.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]

    def fork(self, branch_id: str | None = None, at_event: int | None = None) -> str:
        cutoff = None
        if branch_id is not None:
            events = self.events(branch_id)
            cutoff = events[-1].id if events else 0
            if at_event is not None:
                if at_event not in {0, *(e.id for e in events)}:
                    raise ValueError("Fork point is not in this branch")
                cutoff = at_event
            validate_messages([Message.from_dict(e.payload) for e in events if e.id <= cutoff and e.kind == "message"])
        elif at_event is not None:
            raise ValueError("Fork point requires a parent branch")
        new_id = uuid4().hex
        with self.connection:
            self.connection.execute("INSERT INTO branches VALUES (?, ?, ?)", (new_id, branch_id, cutoff))
        return new_id

    def close(self) -> None:
        self.connection.close()

    def branches(self) -> list[BranchInfo]:
        rows = self.connection.execute("SELECT id, parent, cutoff FROM branches ORDER BY rowid DESC").fetchall()
        parents = {branch: (parent, cutoff) for branch, parent, cutoff in rows}
        through = self.latest_event_id()

        @cache
        def segment(branch: str, end: int):
            # Forks often share the same prefix. Only reuse it inside this listing.
            first, status, updated = self.connection.execute(
                """
                SELECT
                    (SELECT payload FROM events
                     WHERE branch=?1 AND id<=?2 AND kind='message' AND json_extract(payload, '$.role')='user'
                     ORDER BY id LIMIT 1),
                    (SELECT CASE kind WHEN 'run.started' THEN 'interrupted' ELSE json_extract(payload, '$.status') END
                     FROM events WHERE branch=?1 AND id<=?2 AND kind IN ('run.started','run.ended')
                     ORDER BY id DESC LIMIT 1),
                    (SELECT created FROM events WHERE branch=?1 AND id<=?2 ORDER BY id DESC LIMIT 1)
                """,
                (branch, end),
            ).fetchone()
            # SQLite substr() truncates embedded NULs. Preserve the original Python title semantics.
            return json.loads(first)["content"][:64] if first else None, status, updated

        result = []
        for branch_id, parent, _ in rows:
            current, end = branch_id, through
            title = status = updated = None
            # The oldest visible user sets the title. The newest run and event set status and time.
            while current is not None and end:
                first_user, last_run, last_time = segment(current, end)
                if first_user is not None:
                    title = first_user
                status = status or last_run
                updated = updated or last_time
                current, cutoff = parents[current]
                if current is not None:
                    end = min(end, cutoff)
            result.append(
                BranchInfo(branch_id, parent, "新话题" if title is None else title, status or "ready", updated)
            )
        return sorted(result, key=lambda b: b.updated_at or "", reverse=True)
