"""Tests for the whole way from the downloaded files to the database."""

import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import date
from hashlib import sha256
from pathlib import Path

import pytest
from conftest import PdfMaker

from arip.core.documents import Document, Section
from arip.core.exceptions import DownloadError
from arip.ingestion import load
from arip.ingestion.load import load_source
from arip.storage.database import Database

# Saves one file with its download record, like the real downloader.
Saver = Callable[[str, str], Path]


@pytest.fixture
def raw(tmp_path: Path) -> Path:
    """Return the folder for the downloaded files."""
    return tmp_path / "raw"  # It is empty at the start


@pytest.fixture
def save(raw: Path) -> Saver:
    """Return a function that saves one downloaded file."""

    def write(name: str, text: str) -> Path:
        """Write the file and add one line to the log of its folder."""
        path = raw / name  # For example "raw/faa_ad/lists/..."
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        # The same facts as in the real log.
        record = {
            "url": f"https://www.example.com/{path.name}",
            "path": path.name,
            "sha256": sha256(text.encode()).hexdigest(),
            "retrieved_at": "2026-12-31T10:00:00+00:00",
        }
        # The real log has one line for each file as well.
        with (path.parent / "downloads.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(record) + "\n")
        return path  # A test can damage the file later

    return write  # The test calls this function


def ad(number: str, aircraft: str, old: str = "") -> str:
    """Write a small directive."""
    # Only a new directive replaces another one.
    replaces = f"<P>This AD replaces AD {old}.</P>" if old else ""
    # The parts that the parser looks for.
    return (
        "<RULE><AMDPAR>The FAA amends § 39.13 by adding:</AMDPAR>"
        f"<FP>{number} Boeing: Amendment 39-1; Docket No. 1.</FP>"
        f"<HD>(b) Affected ADs</HD>{replaces}"
        f"<HD>(c) Applicability</HD><P>Model {aircraft} airplanes.</P></RULE>"
    )


def entry(number: str, start: str) -> dict[str, object]:
    """Write one line of the yearly list."""
    # The fields that the program asks for.
    return {
        "document_number": number,
        "title": "Airworthiness Directives; The Boeing Company",
        "abstract": "For all Boeing Model 737 airplanes.",
        "publication_date": "2015-01-20",
        "effective_on": start,
        "full_text_xml_url": f"https://www.federalregister.gov/{number}.xml",
        "raw_text_url": None,
        "pdf_url": None,
    }


@pytest.fixture
def directives(save: Saver) -> None:
    """Save three directives: an old one, its replacement and one for old models."""
    # The third one starts together with the second one.
    entries = [entry("1", "2015-02-01"), entry("2", "2015-06-01"), entry("3", "2015-06-01")]
    answer = {"count": 3, "results": entries}  # The count must fit, or the list is refused
    save("faa_ad/lists/2015-20261231.json", json.dumps(answer))
    save("faa_ad/documents/2015/1.xml", ad("2015-01-01", "737-800"))
    save("faa_ad/documents/2015/2.xml", ad("2015-02-02", "737-800", old="2015-01-01"))
    save("faa_ad/documents/2015/3.xml", ad("2015-03-03", "737-200"))


@pytest.mark.usefixtures("directives")
def test_directives_are_loaded(raw: Path, tmp_path: Path) -> None:
    """A replaced directive is marked, and one for old aircraft is left out."""
    with Database(tmp_path / "test.db") as database:  # The real storage with an empty file
        counts = load_source("faa_directives", raw, database)  # The first load
        # These numbers are recorded in MLflow.
        assert counts["characters"] > 0
        del counts["characters"]  # It depends on every word of the small files
        assert counts == {
            "new": 2,
            "skipped": 1,
            "failed files": 0,
            "files": 3,
            "documents": 2,
            "sections": 8,  # Each of the two has the order, the first line, (b) and (c)
            "without full text": 0,
        }
        # The second load finds the same documents.
        assert load_source("faa_directives", raw, database)["unchanged"] == 2

    connection = sqlite3.connect(tmp_path / "test.db")  # Look into the file without the tested code
    # Every saved directive with its state.
    states = connection.execute(
        "SELECT d.identifier, v.status, v.end_date FROM documents d"
        " JOIN document_versions v ON v.document_id = d.id ORDER BY d.identifier"
    ).fetchall()
    # The points for a person.
    reasons = connection.execute("SELECT subject, reason FROM review_items").fetchall()
    connection.close()  # Windows cannot delete an open file
    # The old directive ends on the day on which the new one starts.
    assert states == [
        ("AD 2015-01-01", "superseded", "2015-06-01"),
        ("AD 2015-02-02", "active", None),
    ]
    # A person can check why the third one is missing.
    assert [subject for subject, reason in reasons if "Left out" in reason] == ["3"]


@pytest.mark.usefixtures("directives")
def test_a_damaged_file_does_not_stop_the_others(
    raw: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """It is reported, so that nobody thinks that everything was read."""
    (raw / "faa_ad/documents/2015/1.xml").write_text("<RULE><P>", encoding="utf-8")
    with Database(tmp_path / "test.db") as database:  # The real storage with an empty file
        counts = load_source("faa_directives", raw, database)  # The other two files are good
    assert (counts["new"], counts["failed files"]) == (1, 1)
    assert "1.xml is not a complete XML file" in caplog.text


@pytest.mark.usefixtures("directives")
def test_a_missing_file_is_an_error(raw: Path, tmp_path: Path) -> None:
    """A directive in the list without its file would be lost silently."""
    (raw / "faa_ad/documents/2015/1.xml").unlink()
    with Database(tmp_path / "test.db") as database:  # The real storage with an empty file
        # The message names the file.
        with pytest.raises(DownloadError, match=r"Not downloaded yet: 1\.xml"):
            load_source("faa_directives", raw, database)


def test_a_file_without_its_record_is_refused(raw: Path, save: Saver, tmp_path: Path) -> None:
    """Nobody can prove where such a file comes from."""
    page = "<main><h1>Appendix 1</h1><p>One</p></main>"  # A small appendix
    save("faa_guidance/aim/2026-12-24/appendix_1.html", page)
    # This file was put into the folder by hand.
    (raw / "faa_guidance/aim/2026-12-24/appendix_2.html").write_text(page, encoding="utf-8")
    with Database(tmp_path / "test.db") as database:  # The real storage with an empty file
        counts = load_source("faa_aim", raw, database)  # Only the first file has a record
    assert (counts["new"], counts["failed files"]) == (1, 1)


def test_circulars_are_chosen_by_their_series(
    raw: Path, save: Saver, tmp_path: Path, make_pdf: PdfMaker, caplog: pytest.LogCaptureFixture
) -> None:
    """The address has "_" for "/". An AC must not be lost because of this."""
    save("faa_ac/lists/current-20261231.csv", "DOCUMENTNUMBER\n70/7460-1N\n150/5300-13B\n1-1\n")
    # The second AC is about airports, and the third one has no saved page.
    for name in ("70_7460-1N", "150_5300-13B"):
        rows = f"<dt>Number</dt><dd>{name.replace('_', '/')}</dd><dt>Title</dt><dd>One</dd>"
        # The saved page has the date in its name.
        path = save(f"faa_ac/pages/{name}_2026.html", f'<dl class="documentInfoList">{rows}</dl>')
        # The real address ends with the number and has no date.
        log = path.parent / "downloads.jsonl"
        log.write_text(log.read_text("utf-8").replace(f"com/{name}_2026.html", f"com/{name}"))
        pdf = make_pdf(tmp_path / "ac.pdf", ["One"])  # A small PDF file is enough
        save(f"faa_ac/files/{name}/AC.pdf", pdf.read_text("latin-1"))
    with Database(tmp_path / "test.db") as database:  # The real storage with an empty file
        counts = load_source("faa_acs", raw, database)  # Only the first AC is used
    assert (counts["new"], counts["skipped"], counts["failed files"]) == (1, 0, 0)
    assert (counts["files"], counts["without full text"]) == (1, 1)  # The file has one word
    assert "ACs without a saved page: 1-1" in caplog.text


@pytest.mark.parametrize("source", load.SOURCES)
def test_a_missing_download_is_an_error(source: str, raw: Path, tmp_path: Path) -> None:
    """An empty source must never replace the documents of an earlier load."""
    with Database(tmp_path / "test.db") as database:  # The real storage with an empty file
        # Some sources need a list file, which is missing as well.
        with pytest.raises((DownloadError, OSError)):
            load_source(source, raw, database)


def document(applicability: str = "", text: str = "One", key: str = "A") -> Document:
    """Describe a small directive."""
    # Only the fields that these tests need.
    return Document(
        key=key,
        authority="EASA",
        type="AD",
        identifier=f"EASA AD {key}",
        title="Title",
        legal_status="binding",
        applicability=applicability,
        sections=[Section(text=text)],
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Model 737-200 and -300 series airplanes", True),
        ("Model 737-100, -200, -200C, -300, -400, and -500", True),
        ("Model 737-300 and 737-800 airplanes", False),  # One modern model is enough
        ("Model 737-8 and 737-9 airplanes", False),  # The 737 MAX
        ("Model 737-200 and 777-200 airplanes", False),  # Another aircraft of the fleet
        ("All Model 737 airplanes", False),  # No model number, so it is kept
        ("", False),  # Unknown, so it is kept
    ],
)
def test_every_doubt_keeps_the_directive(text: str, expected: bool) -> None:
    """A missing directive is worse than one that is not needed."""
    assert load._only_old_737(document(text)) is expected


def test_the_new_easa_directive_ends_the_old_one() -> None:
    """EASA writes the new number into the title of the old directive."""
    # Two directives with their numbers.
    old, new = document(key="2006-0069"), document(key="2007-0213")
    old.details["state"] = "SUPERSEDED BY EASA AD 2007-0213"  # The words of the real website
    new.start_date = date(2007, 8, 1)  # The day on which the new one applies
    load._mark_replaced([old, new])
    assert (old.details["replaced_by"], old.end_date) == ("EASA AD 2007-0213", date(2007, 8, 1))


def test_repeated_documents() -> None:
    """An exact copy is not needed, but another text with the same key is kept."""
    # The second is a copy, and the third has another text.
    kept = load._make_unique([document(), document(), document(text="Two")])
    assert [item.key for item in kept] == ["A", "A #3"]
    assert kept[1].problems == ["The source has this document 3 times"]


def test_the_program_reports_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The terminal gets 1, and the log says which source has no files."""
    caplog.set_level(logging.INFO)
    monkeypatch.chdir(tmp_path)  # Everything that the program creates belongs here
    # The real log setup would stay active in the tests after this one.
    monkeypatch.setattr("arip.ingestion.run.configure_logging", lambda level, folder: None)
    monkeypatch.setattr(load, "DATABASE", tmp_path / "test.db")
    monkeypatch.setattr(load, "RAW_FOLDER", tmp_path / "raw")
    runs: list[tuple[str, bool]] = []  # What would be saved in MLflow
    monkeypatch.setattr(
        load, "record_run", lambda group, name, **facts: runs.append((name, facts["success"]))
    )
    assert load.main(["all"]) == 1
    assert runs == [(name, False) for name in load.SOURCES]  # A failure is recorded as well
    # Every source was tried, although the first one failed.
    assert "faa_aim: " in caplog.text and "easa_rules: " in caplog.text
