"""PostgreSQL connection adapter that speaks just enough of sqlite3's API.

The rest of the app (Repository, reporting queries, UI) keeps using the same
``repo.conn.execute(...)`` style. This wrapper translates the handful of
SQLite-isms we actually use:

  * ``?`` placeholders -> ``%s``
  * ``INSERT OR IGNORE`` -> ``ON CONFLICT DO NOTHING``
  * ``PRAGMA journal_mode`` -> no-op, ``PRAGMA user_version`` -> a meta table
  * ``sqlite3.Row``-style name access via ``_PgRow``
  * ``executescript`` -> split and run each statement

No application query needs to change. SQLite stays the default backend.
"""

from __future__ import annotations

import re
from typing import Any
from typing import Iterable

try:
    import psycopg
except ImportError as exc:  # pragma: no cover - optional extra
    raise RuntimeError(  # noqa: TRY003
        "PostgreSQL backend requires psycopg. Install: pip install 'jobpilot[postgres]'"
    ) from exc

_META = "jobpilot_schema_meta"
# Tables that actually have an `id` column (others use a natural primary key).
_ID_TABLES = {"contacts", "mail_queue", "mail_export_runs", "runs",
             "outreach_contacts", "outreach_messages", "outreach_campaigns"}


class _PgRow:
    """sqlite3.Row-like access by column name or index."""

    def __init__(self, names: list[str], values: Any):
        self._names = names
        self._values = tuple(values)
        self._map = dict(zip(names, self._values, strict=False))

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return self._map[key]

    def keys(self) -> list[str]:
        return list(self._names)

    def get(self, key: str, default: Any = None) -> Any:
        return self._map.get(key, default)

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:  # pragma: no cover - debugging only
        return f"_PgRow({self._map!r})"


class _PgCursor:
    def __init__(self, cursor: Any, lastrowid: int | None = None):
        self._cursor = cursor
        self.lastrowid = lastrowid
        self.rowcount = cursor.rowcount

    @property
    def description(self):
        return self._cursor.description

    def _rows(self, raw: Iterable[Any]) -> list[_PgRow]:
        names = [d.name for d in (self._cursor.description or ())]
        return [_PgRow(names, row) for row in raw]

    def fetchall(self) -> list[_PgRow]:
        return self._rows(self._cursor.fetchall())

    def fetchone(self) -> _PgRow | None:
        row = self._cursor.fetchone()
        names = [d.name for d in (self._cursor.description or ())]
        return _PgRow(names, row) if row is not None else None

    def __iter__(self):
        return iter(self.fetchall())


class _NullCursor:
    def __init__(self):
        self.description = None
        self.rowcount = 0
        self.lastrowid = None

    def fetchall(self) -> list:
        return []

    def fetchone(self) -> None:
        return None


class PgConnection:
    """Duck-typed sqlite3.Connection replacement backed by psycopg3."""

    def __init__(self, dsn: str):
        self._conn = psycopg.connect(dsn)
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_META}"
            " (id INTEGER PRIMARY KEY, version INTEGER NOT NULL DEFAULT 0)"
        )
        self._conn.execute(f"INSERT INTO {_META}(id,version) VALUES(1,0) "
                           "ON CONFLICT(id) DO NOTHING")
        self._conn.commit()

    # sqlite3 compatibility -------------------------------------------------
    @property
    def row_factory(self):
        return _PgRow

    @row_factory.setter
    def row_factory(self, _value):
        pass  # rows are always wrapped by _PgCursor

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    # SQL translation -------------------------------------------------------
    @staticmethod
    def _translate(sql: str) -> tuple[str, bool]:
        ignore = bool(re.match(r"^\s*INSERT\s+OR\s+IGNORE\b", sql, re.I))
        if ignore:
            sql = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\b", "INSERT", sql, count=1, flags=re.I)
        sql = sql.replace("?", "%s")
        if ignore:
            sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        # Postgres needs the target table qualified on the RHS of DO UPDATE;
        # SQLite accepts the bare column name.
        if "DO UPDATE SET" in sql.upper():
            sql = re.sub(r"\b(seen|applied|runs)=(?!\s*search_stats\.)\1\b",
                         r"\1=search_stats.\1", sql, flags=re.I)
        return sql, ignore

    def execute(self, sql: str, params: Any = None) -> _PgCursor | _NullCursor:
        stripped = sql.strip()
        if re.match(r"^PRAGMA\s+journal_mode", stripped, re.I):
            return _NullCursor()
        if re.match(r"^PRAGMA\s+user_version\s*=\s*\d+", stripped, re.I):
            version = int(stripped.split("=")[1].strip().rstrip(";"))
            self._conn.execute(f"UPDATE {_META} SET version=%s WHERE id=1", (version,))
            self._conn.commit()
            return _NullCursor()
        if re.match(r"^PRAGMA\s+user_version", stripped, re.I):
            cur = self._conn.execute(f"SELECT version FROM {_META} WHERE id=1")
            return _PgCursor(cur)

        translated, _ = self._translate(sql)
        if "sqlite_master" in translated.lower():
            translated = re.sub(
                r"FROM\s+sqlite_master\s+WHERE\s+type\s*=\s*'index'\s+AND\s+name\s*=",
                "FROM pg_indexes WHERE indexname=", translated, flags=re.I)
            translated = translated.replace("sqlite_master", "pg_tables")
        is_insert = bool(re.match(r"^\s*INSERT\b", translated, re.I))
        target = re.match(r"^\s*INSERT\s+INTO\s+(\w+)", translated, re.I)
        has_id = bool(target and target.group(1).lower() in _ID_TABLES)
        returning_added = is_insert and has_id and "RETURNING" not in translated.upper()
        if returning_added:
            translated = translated.rstrip().rstrip(";") + " RETURNING id"
        try:
            cur = (self._conn.execute(translated, params) if params is not None
                   else self._conn.execute(translated))
        except psycopg.Error:
            self._conn.rollback()   # never leave the connection in a failed transaction
            raise
        lastrowid = None
        if returning_added:
            try:
                row = cur.fetchone()
                lastrowid = row[0] if row else None
            except (TypeError, IndexError, psycopg.ProgrammingError):
                lastrowid = None
        return _PgCursor(cur, lastrowid)

    def executemany(self, sql: str, seq: Iterable[Any]) -> _PgCursor | _NullCursor:
        translated, _ = self._translate(sql)
        with self._conn.cursor() as cur:
            cur.executemany(translated, list(seq))
        return _NullCursor()

    def executescript(self, script: str) -> _NullCursor:
        script = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
                        "BIGSERIAL PRIMARY KEY", script, flags=re.I)
        # Strip comments BEFORE splitting: a comment may itself contain ';'.
        script = "\n".join(
            line for line in script.splitlines() if not line.strip().startswith("--")
        )
        for chunk in script.split(";"):
            statement = chunk.strip()
            if not statement:
                continue
            self._conn.execute(self._translate(statement)[0])
        self._conn.commit()
        return _NullCursor()
