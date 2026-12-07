import json
import re
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import BaseModel
from rapidfuzz import fuzz

MIN_SIMILARITY = 85

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    author_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    entities TEXT NOT NULL,
    question TEXT NOT NULL,
    sql TEXT NOT NULL,
    answer TEXT NOT NULL
)
"""


class NewReport(BaseModel):
    conversation_id: str
    run_id: str
    title: str
    entities: list[str]
    question: str
    sql: list[str]
    answer: str


class Report(NewReport):
    id: int
    created_at: datetime

    def mentions(self, term: str) -> bool:
        text = "\n".join([self.title, self.question, self.answer, *self.entities, *self.sql])
        whole_words = rf"(?<!\w){re.escape(term)}(?!\w)"  # "CK" is not in "stock"
        return re.search(whole_words, text, re.IGNORECASE) is not None

    def resembles(self, term: str) -> bool:
        """Finds typos. Only in short texts, where a close match means something."""
        return any(
            fuzz.partial_ratio(term.lower(), text.lower()) >= MIN_SIMILARITY
            for text in [self.title, *self.entities]
        )


class ReportStore:
    """One user's Saved Reports. Every query is limited to the author."""

    def __init__(self, database: Path | str, author_id: str) -> None:
        self.author_id = author_id
        self.db = sqlite3.connect(database, check_same_thread=False, autocommit=True)
        self.db.row_factory = sqlite3.Row
        self.db.execute(SCHEMA)

    def save(self, report: NewReport) -> bool:
        """Returns False if this answer is already saved."""
        row = report.model_dump() | {
            "entities": json.dumps(report.entities),
            "sql": json.dumps(report.sql),
            "author_id": self.author_id,
            "created_at": datetime.now(UTC).isoformat(),
        }
        names = ", ".join(row)
        values = ", ".join(f":{name}" for name in row)
        cursor = self.db.execute(
            f"INSERT INTO reports ({names}) VALUES ({values}) ON CONFLICT (run_id) DO NOTHING", row
        )
        return cursor.rowcount == 1

    def all(self) -> list[Report]:
        rows = self.db.execute(
            "SELECT * FROM reports WHERE author_id = ? ORDER BY id DESC", [self.author_id]
        )
        return [
            Report(**dict(row) | {name: json.loads(row[name]) for name in ("entities", "sql")})
            for row in rows
        ]

    def get(self, ids: list[int]) -> list[Report]:
        return [report for report in self.all() if report.id in ids]

    def find(
        self,
        terms: list[str],
        conversation_id: str | None = None,
        created_from: date | None = None,
        created_to: date | None = None,
    ) -> tuple[list[Report], list[Report]]:
        """Returns exact and close matches. Any term can match; the other filters all apply."""
        reports = [
            report
            for report in self.all()
            if conversation_id in (None, report.conversation_id)
            and (created_from is None or report.created_at.date() >= created_from)
            and (created_to is None or report.created_at.date() <= created_to)
        ]
        if not terms:
            return reports, []
        exact = [r for r in reports if any(r.mentions(term) for term in terms)]
        close = [r for r in reports if r not in exact and any(r.resembles(t) for t in terms)]
        return exact, close

    def delete(self, ids: list[int]) -> int:
        marks = ", ".join("?" * len(ids))
        return self.db.execute(
            f"DELETE FROM reports WHERE author_id = ? AND id IN ({marks})", [self.author_id, *ids]
        ).rowcount
