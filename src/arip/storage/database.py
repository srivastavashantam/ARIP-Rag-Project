"""Save the documents in one SQLite file, with every version and its origin."""

import json
import logging
import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from contextlib import closing
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from types import TracebackType
from typing import NamedTuple, Self

from arip.core.documents import Document, SourceFile
from arip.core.exceptions import StorageError

# Messages of this file appear in the log under "arip.storage.database".
logger = logging.getLogger(__name__)

# The tables of docs/LLD.md, section 4. "IF NOT EXISTS" keeps the data of earlier runs.
TABLES = """
-- One downloaded file. It proves where a text comes from.
CREATE TABLE IF NOT EXISTS source_files (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    UNIQUE (path, sha256)
);
-- One rule or publication. "available" is 0 if the newest load no longer has it.
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    authority TEXT NOT NULL,
    type TEXT NOT NULL,
    identifier TEXT NOT NULL,
    title TEXT NOT NULL,
    legal_status TEXT NOT NULL,
    available INTEGER NOT NULL DEFAULT 1,
    UNIQUE (source, key)
);
-- One version of a document. An older version is never deleted by a newer one.
CREATE TABLE IF NOT EXISTS document_versions (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents (id),
    file_id INTEGER NOT NULL REFERENCES source_files (id),
    status TEXT NOT NULL,
    revision TEXT NOT NULL,
    issue_date TEXT,
    start_date TEXT,
    end_date TEXT,
    applicability TEXT NOT NULL,
    complete INTEGER NOT NULL,
    details TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    loaded_at TEXT NOT NULL
);
-- One part of a version that can be cited.
CREATE TABLE IF NOT EXISTS sections (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    label TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    page INTEGER,
    text TEXT NOT NULL,
    UNIQUE (version_id, position)
);
-- One reference to another document. The target does not have to be in ARIP.
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,
    position INTEGER,
    kind TEXT NOT NULL,
    target TEXT NOT NULL
);
-- One point that a person must check. "status" is "open" until someone did it.
CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    subject TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    UNIQUE (source, subject, reason)
);
-- These make the usual questions fast.
CREATE INDEX IF NOT EXISTS documents_by_identifier ON documents (identifier);
CREATE INDEX IF NOT EXISTS versions_by_document ON document_versions (document_id);
CREATE INDEX IF NOT EXISTS links_by_target ON links (target);
CREATE INDEX IF NOT EXISTS links_by_version ON links (version_id);
"""


class Link(NamedTuple):  # One connection between two documents
    """One reference that was found in a document."""

    position: int | None  # The place of the section, or None for the whole document
    kind: str  # "replaces" or "refers"
    target: str  # The identifier of the other document


class LoadedDocument(NamedTuple):  # Everything that is saved together
    """One document with its origin and its references."""

    document: Document  # The text and its details
    file: SourceFile  # The proof of its origin
    links: Sequence[Link] = ()  # Many documents name no other rule


class ReviewItem(NamedTuple):  # One line of the review list
    """One point that a person must check."""

    subject: str  # A file or a document
    reason: str  # What is wrong or not certain


class Database:  # The only class that knows the tables
    """The SQLite file with all documents.

    Example:
        >>> with Database(Path("data/arip.db")) as database:
        ...     database.save_source("dgca_cars", documents, [])
    """

    def __init__(self, path: Path) -> None:
        """Open the file and create the missing tables.

        Args:
            path: The SQLite file. It is created if it is missing.

        Raises:
            StorageError: If the file cannot be opened or is not a database.
        """
        # A file that is locked or damaged must be reported with its name.
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._connection = sqlite3.connect(path)  # SQLite creates a missing file
            # SQLite checks the connections between the tables only if this is asked for.
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.executescript(TABLES)
        except (OSError, sqlite3.Error) as error:
            # The original error stays visible in the log.
            raise StorageError(f"{path} cannot be opened: {error}") from error

    def __enter__(self) -> Self:
        """Start a "with" block."""
        return self  # The caller uses this object

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Close the file at the end of the "with" block, also after an error."""
        self._connection.close()

    def save_source(
        self,
        source: str,
        documents: Iterable[LoadedDocument],
        problems: Iterable[ReviewItem],
    ) -> Counter[str]:
        """Save all documents of one source together.

        Either everything is saved or nothing. A stopped run can therefore never leave a
        half-loaded source.

        Args:
            source: The name of the data set, for example "dgca_cars".
            documents: Every document that the source has now.
            problems: Points that do not belong to a single document.

        Returns:
            How many documents are "new", "changed", "new version", "unchanged" and "gone".

        Raises:
            StorageError: If the documents cannot be saved.
        """
        counts: Counter[str] = Counter()  # What happened to the documents
        # "with connection" saves at the end, or undoes everything after an error.
        try:
            with self._connection, closing(self._connection.cursor()) as cursor:
                # Every document that is found below is available again.
                cursor.execute("UPDATE documents SET available = 0 WHERE source = ?", [source])
                # Points of the last load that are still open are written again below.
                cursor.execute(
                    "DELETE FROM review_items WHERE source = ? AND status = 'open'", [source]
                )
                for item in documents:  # Save each document with its problems
                    counts[self._save_document(cursor, source, item)] += 1
                    self._save_problems(
                        cursor,
                        source,
                        [ReviewItem(item.document.key, text) for text in item.document.problems],
                    )
                self._save_problems(cursor, source, problems)
                # A document that disappeared stays here, but it is marked.
                gone = cursor.execute(
                    "SELECT count(*) FROM documents WHERE source = ? AND available = 0", [source]
                ).fetchone()[0]
        except sqlite3.Error as error:
            # Nothing of this source was saved.
            raise StorageError(f"{source} could not be saved: {error}") from error
        # Zero is not shown, because it is the normal case.
        if gone:
            counts["gone"] = gone
        return counts  # The caller writes them into the log

    def _save_document(self, cursor: sqlite3.Cursor, source: str, item: LoadedDocument) -> str:
        """Save one document and return what happened to it."""
        document, file = item.document, item.file  # Shorter names for the lines below
        cursor.execute(
            "INSERT OR IGNORE INTO source_files (url, path, sha256, retrieved_at)"
            " VALUES (?, ?, ?, ?)",
            [file.url, file.path, file.sha256, file.retrieved_at],
        )
        # The number of the row, whether it is new or old.
        file_id = _one(
            cursor,
            "SELECT id FROM source_files WHERE path = ? AND sha256 = ?",
            [file.path, file.sha256],
        )[0]
        # The same key means the same document, also if its title has changed.
        cursor.execute(
            "INSERT INTO documents (source, key, authority, type, identifier, title, legal_status)"
            " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (source, key) DO UPDATE SET"
            " authority = excluded.authority, type = excluded.type,"
            " identifier = excluded.identifier, title = excluded.title,"
            " legal_status = excluded.legal_status, available = 1",
            [
                source,
                document.key,
                document.authority,
                document.type,
                document.identifier,
                document.title,
                document.legal_status,
            ],
        )
        # The number of the row, whether it is new or old.
        document_id = _one(
            cursor, "SELECT id FROM documents WHERE source = ? AND key = ?", [source, document.key]
        )[0]
        print_ = _fingerprint(item)  # The code of the new content
        # The latest version that was saved before.
        last = cursor.execute(
            "SELECT v.id, v.fingerprint, f.sha256 FROM document_versions v"
            " JOIN source_files f ON f.id = v.file_id"
            " WHERE v.document_id = ? ORDER BY v.id DESC LIMIT 1",
            [document_id],
        ).fetchone()
        # The same text in a newer edition is still the same version.
        if last and last[1] == print_:
            cursor.execute(
                "UPDATE document_versions SET file_id = ?, revision = ? WHERE id = ?",
                [file_id, document.revision, last[0]],
            )
            return "unchanged"  # No text has to be saved again
        # An older version means that the source has changed the document.
        result = "new version" if last else "new"
        # The same file gives another text only if the parser was improved.
        if last and last[2] == file.sha256:
            cursor.execute("DELETE FROM document_versions WHERE id = ?", [last[0]])
            result = "changed"  # The old result of the parser is replaced
        self._save_version(cursor, document_id, file_id, print_, item)
        return result  # The caller counts the results

    @staticmethod
    def _save_version(
        cursor: sqlite3.Cursor, document_id: int, file_id: int, print_: str, item: LoadedDocument
    ) -> None:
        """Save one version with its sections and links."""
        document = item.document  # A shorter name for the lines below
        cursor.execute(
            "INSERT INTO document_versions (document_id, file_id, status, revision, issue_date,"
            " start_date, end_date, applicability, complete, details, fingerprint, loaded_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                document_id,
                file_id,
                document.status,
                document.revision,
                _day(document.issue_date),
                _day(document.start_date),
                _day(document.end_date),
                document.applicability,
                document.complete,
                json.dumps(document.details, ensure_ascii=False),
                print_,
                datetime.now(UTC).isoformat(timespec="seconds"),
            ],
        )
        version_id = cursor.lastrowid  # The sections and links need this number
        # "executemany" is much faster than one command for each section.
        cursor.executemany(
            "INSERT INTO sections (version_id, position, label, title, kind, page, text)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                [version_id, place, part.label, part.title, part.kind, part.page, part.text]
                for place, part in enumerate(document.sections)
            ],
        )
        cursor.executemany(
            "INSERT INTO links (version_id, position, kind, target) VALUES (?, ?, ?, ?)",
            [[version_id, *link] for link in item.links],
        )

    @staticmethod
    def _save_problems(cursor: sqlite3.Cursor, source: str, problems: Iterable[ReviewItem]) -> None:
        """Add points to the review list. A point that a person has closed stays closed."""
        now = datetime.now(UTC).isoformat(timespec="seconds")  # One time for all points
        cursor.executemany(
            "INSERT OR IGNORE INTO review_items (source, subject, reason, created_at)"
            " VALUES (?, ?, ?, ?)",
            [[source, item.subject, item.reason, now] for item in problems],
        )


def _one(cursor: sqlite3.Cursor, question: str, values: list[object]) -> tuple[int, ...]:
    """Return the only row of an answer that must exist."""
    # The caller has just saved this row.
    row: tuple[int, ...] = cursor.execute(question, values).fetchone()
    return row  # Usually only the first column is used


def _fingerprint(item: LoadedDocument) -> str:
    """Return a short code that changes with every change of the content."""
    # A new edition with the same words is not a change, and problems are not content.
    content = item.document.model_dump_json(exclude={"revision", "problems"})
    links = json.dumps([list(link) for link in item.links])  # A new reference is a change as well
    return sha256(f"{content}{links}".encode()).hexdigest()  # A short code for the whole content


def _day(value: date | None) -> str | None:
    """Write a date as "2026-12-31", which SQLite can sort. An unknown date stays empty."""
    return value.isoformat() if value else None  # None becomes NULL in the table
