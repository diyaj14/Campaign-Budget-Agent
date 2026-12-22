from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Sequence


class Database:
    """Read-only access to one dataset SQLite file."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def path(self, filename: str) -> Path:
        return self.root / "dataset" / filename

    def rows(self, filename: str, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        path = self.path(filename)
        if not path.exists():
            raise FileNotFoundError(f"missing dataset file: {path}")
        uri = path.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in connection.execute(sql, tuple(params))]
        finally:
            connection.close()

    def table_rows(self, filename: str, table: str) -> list[dict[str, Any]]:
        return self.rows(filename, f'SELECT * FROM "{table}"')
