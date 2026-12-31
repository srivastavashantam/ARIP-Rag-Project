"""Tests for the storage. Each test uses a new and empty file."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from arip.core.documents import Document, Section, SourceFile
from arip.core.exceptions import StorageError
from arip.storage.database import Database, Link, LoadedDocument, ReviewItem


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    """Open an empty database and close it after the test."""
    with Database(tmp_path / "data" / "test.db") as opened:  # The folder "data" is created as well
        yield opened


def item(
    key: str = "A", text: str = "One", sha256: str = "1", revision: str = ""
) -> LoadedDocument:
    """Describe a small document."""
    # Only the fields that these tests need.
    document = Document(
        key=key,
        authority="FAA",
        type="AD",
        identifier=f"AD {key}",
        title="Title",
        legal_status="binding",
        revision=revision,
        sections=[Section(label="(a)", text=text)],
    )
    # The fingerprint decides if the file is new.
    file = SourceFile(url="https://x", path="x.xml", sha256=sha256, retrieved_at="2026-12-31")
    # With one reference to another document.
    return LoadedDocument(document, file, [Link(0, "refers", "AC 120-76D")])


def rows(folder: Path, question: str) -> list[tuple[object, ...]]:
    """Ask the file directly, without the code that is tested."""
    # A second connection sees only what was really saved.
    connection = sqlite3.connect(folder / "data" / "test.db")
    # Windows cannot delete a file that is still open.
    try:
        return connection.execute(question).fetchall()
    finally:
        connection.close()


def test_a_document_is_saved_with_its_origin(database: Database, tmp_path: Path) -> None:
    """Each text must lead back to the file that proves it."""
    assert database.save_source("ad", [item()], []) == {"new": 1}
    # Join all tables that belong to one document.
    question = """SELECT d.identifier, s.label, s.text, f.sha256, l.target FROM documents d
        JOIN document_versions v ON v.document_id = d.id JOIN sections s ON s.version_id = v.id
        JOIN source_files f ON f.id = v.file_id JOIN links l ON l.version_id = v.id"""
    assert rows(tmp_path, question) == [("AD A", "(a)", "One", "1", "AC 120-76D")]


def test_a_second_load_changes_nothing(database: Database, tmp_path: Path) -> None:
    """The load can be repeated at any time. A new edition with the same words is not new."""
    database.save_source("ad", [item(revision="2025")], [])
    assert database.save_source("ad", [item(sha256="2", revision="2026")], []) == {"unchanged": 1}
    # Only the newest edition is shown.
    assert rows(tmp_path, "SELECT revision FROM document_versions") == [("2026",)]


def test_a_new_file_gives_a_new_version(database: Database, tmp_path: Path) -> None:
    """The older text is kept, because it was valid at its time."""
    database.save_source("ad", [item()], [])
    assert database.save_source("ad", [item(text="Two", sha256="2")], []) == {"new version": 1}
    assert rows(tmp_path, "SELECT text FROM sections ORDER BY id") == [("One",), ("Two",)]


def test_a_better_parser_replaces_its_old_result(database: Database, tmp_path: Path) -> None:
    """The same file with another text is not a new version of the law."""
    database.save_source("ad", [item()], [])
    assert database.save_source("ad", [item(text="Two")], []) == {"changed": 1}
    assert rows(tmp_path, "SELECT text FROM sections") == [("Two",)]


def test_a_document_that_disappears_is_marked(database: Database, tmp_path: Path) -> None:
    """It stays in the file, but a search can leave it out."""
    database.save_source("ad", [item("A"), item("B")], [])
    assert database.save_source("ad", [item("A")], []) == {"unchanged": 1, "gone": 1}
    assert rows(tmp_path, "SELECT key, available FROM documents") == [("A", 1), ("B", 0)]
    # Another source is not touched.
    database.save_source("car", [item("C")], [])
    assert rows(tmp_path, "SELECT available FROM documents WHERE key = 'A'") == [(1,)]


def test_the_review_list(database: Database, tmp_path: Path) -> None:
    """A solved point disappears, and a point that a person has closed stays closed."""
    database.save_source("ad", [], [ReviewItem("A", "Scan"), ReviewItem("B", "No date")])
    path = tmp_path / "data" / "test.db"  # The same file as in the fixture
    connection = sqlite3.connect(path)  # A person would use another program
    # A person closes one point.
    with connection:
        connection.execute("UPDATE review_items SET status = 'done' WHERE subject = 'A'")
    connection.close()
    database.save_source("ad", [], [ReviewItem("A", "Scan")])
    assert rows(tmp_path, "SELECT subject, status FROM review_items") == [("A", "done")]


def test_an_error_saves_nothing(database: Database, tmp_path: Path) -> None:
    """A half-loaded source would hide missing rules."""
    database.save_source("ad", [item("A")], [])
    broken = item("B")  # This document cannot be saved
    # The place of a link must be a number or a text, so SQLite refuses this one.
    broken = broken._replace(links=[Link({}, "refers", "x")])  # type: ignore[arg-type]
    with pytest.raises(StorageError, match="could not be saved"):
        database.save_source("ad", [item("A", "Changed"), broken], [])
    assert rows(tmp_path, "SELECT text FROM sections") == [("One",)]


def test_another_file_is_an_error(tmp_path: Path) -> None:
    """The message must name the file."""
    path = tmp_path / "x.db"  # A text file with the name of a database
    path.write_text("This is not a database. " * 100, encoding="utf-8")
    with pytest.raises(StorageError, match=r"x\.db cannot be opened"):  # The message names the file
        Database(path)
