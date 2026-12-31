"""Tests for the plan of the FAA Airworthiness Directives. They never use the internet."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion import faa_directives
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.faa_directives import plan_faa_directives
from arip.ingestion.sources import SOURCES

# The start of the address of every text.
WEB = "https://www.federalregister.gov/documents/full_text"
THIS_YEAR = datetime.now(UTC).year  # The plan always starts with this year
LAST_YEAR = THIS_YEAR - 1

# A newer document has both formats, and an older one has only the text.
NEW = {
    "document_number": "2026-1",
    "title": "Airworthiness Directives; The Boeing Company Airplanes",
    "abstract": "This AD applies to all Model 737-800 airplanes.",
    "publication_date": f"{LAST_YEAR}-06-29",
    "full_text_xml_url": f"{WEB}/xml/2026-1.xml",
    "raw_text_url": f"{WEB}/text/2026-1.txt",
    "pdf_url": "https://www.govinfo.gov/2026-1.pdf",
}
# "|" copies the first details and replaces some of them.
OLD = NEW | {
    "document_number": "95-2",
    "full_text_xml_url": None,
    "raw_text_url": f"{WEB}/text/95-2.txt",
    "pdf_url": None,  # The documents of 1994 have no PDF
}


@pytest.fixture(autouse=True)
def two_years(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the pause between requests and ask only for two years."""
    monkeypatch.setattr("arip.ingestion.downloader.time.sleep", lambda seconds: None)
    monkeypatch.setattr(faa_directives, "FIRST_YEAR", LAST_YEAR)


def plan(folder: Path, answer: str) -> list[PlannedFile]:
    """Make the plan. This year is empty, and last year has the prepared answer."""

    def register(request: httpx.Request) -> httpx.Response:
        """Answer one request like the real API."""
        # The website has no rules for programs in this test.
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        # Without any document, the real API leaves out "results".
        if request.url.params["conditions[publication_date][year]"] == str(THIS_YEAR):
            return httpx.Response(200, text='{"count": 0}')
        return httpx.Response(200, text=answer)  # The prepared list

    # The transport replaces the internet.
    with Downloader(SOURCES["faa_ad"], httpx.MockTransport(register)) as downloader:
        return plan_faa_directives(downloader, folder)


def test_xml_is_preferred_and_text_is_the_second_choice(tmp_path: Path) -> None:
    """Every document gives exactly one file, in the folder of its year."""
    # The count and the number of documents are the same, so the list is complete.
    files = plan(tmp_path, json.dumps({"count": 2, "results": [NEW, OLD]}))

    # The signature shows later whether the website sent the real document.
    folder = tmp_path / "documents" / str(LAST_YEAR)
    assert files == [
        PlannedFile(url=f"{WEB}/xml/2026-1.xml", path=folder / "2026-1.xml", signature=b"<RULE"),
        PlannedFile(
            url=f"{WEB}/text/95-2.txt", path=folder / "95-2.txt", signature=b"[Federal Register"
        ),
    ]


@pytest.mark.parametrize("number", ["00-5330", "00-5582", "00-6491"])
def test_dead_text_link_is_replaced_by_the_official_pdf(tmp_path: Path, number: str) -> None:
    """Three ADs of the year 2000 have a text link that does not work."""
    # The list still offers the text, so only the document number can tell.
    item = OLD | {"document_number": number, "pdf_url": f"https://www.govinfo.gov/{number}.pdf"}
    assert plan(tmp_path, json.dumps({"count": 1, "results": [item]})) == [
        PlannedFile(
            url=f"https://www.govinfo.gov/{number}.pdf",
            path=tmp_path / "documents" / str(LAST_YEAR) / f"{number}.pdf",
            signature=b"%PDF",
        )
    ]


# The first ones belong to the fleet, and the others only look similar.
@pytest.mark.parametrize(
    ("abstract", "expected"),
    [
        ("Model 737-800 airplanes", True),
        ("Model 777F series airplanes", True),  # The cargo model
        ("Model 787-8 airplanes", True),
        ("Model A319-111 airplanes", True),
        ("Model A320neo airplanes", True),
        ("Model A350-941 airplanes", True),
        ("CFM56-7B turbofan engines", True),
        ("Model PW1127G-JM engines", True),
        ("GE90-115B turbofan engines", True),
        ("GEnx-1B70 turbofan engines", True),
        ("Trent XWB-84 engines", True),
        ("Model 767-300 airplanes", False),
        ("STC No. SA3777NM", False),  # The number of an approval
        ("Model SA319B helicopters", False),
        ("Model A330-200 airplanes", False),
        ("Model ATR72-212A airplanes", False),
        ("Model DHC-8-400 airplanes", False),
    ],
)
def test_only_the_fleet_is_chosen(tmp_path: Path, abstract: str, expected: bool) -> None:
    """The summary decides, because the title names only the maker."""
    # One document is offered, so the plan has one file or none.
    answer = json.dumps({"count": 1, "results": [NEW | {"abstract": abstract}]})
    assert bool(plan(tmp_path, answer)) is expected


def test_title_can_name_the_aircraft(tmp_path: Path) -> None:
    """Older titles name the model, and the summary may not repeat it."""
    # Only the title has the model here.
    item = NEW | {"title": "Boeing Model 737 Airplanes", "abstract": "This AD needs a check."}
    assert len(plan(tmp_path, json.dumps({"count": 1, "results": [item]}))) == 1


def test_document_without_a_summary_is_kept(tmp_path: Path) -> None:
    """Its aircraft is unknown, and an unknown AD must not disappear."""
    # Some corrections have no summary.
    answer = json.dumps({"count": 1, "results": [NEW | {"abstract": None}]})
    assert len(plan(tmp_path, answer)) == 1


# Each answer is wrong in a different way.
@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ("<html></html>", "Cannot understand"),  # A web page
        ('{"count": 0}', "No ADs"),  # An old year is never empty
        (json.dumps({"count": 1200, "results": [NEW]}), "the count is 1200"),  # A second page
        (json.dumps({"count": 2, "results": [NEW, NEW]}), "1 different"),
        (
            json.dumps({"count": 1, "results": [NEW | {"publication_date": "1990-01-01"}]}),
            "another year",
        ),
        (
            json.dumps({"count": 1, "results": [NEW | {"document_number": "../x"}]}),
            "Cannot understand",
        ),
        (
            json.dumps({"count": 1, "results": [OLD | {"raw_text_url": None}]}),
            "95-2 has no text",
        ),
    ],
)
def test_incomplete_list_stops_the_plan(tmp_path: Path, answer: str, message: str) -> None:
    """An AD is never left out silently."""
    # The message must name the real problem.
    with pytest.raises(DownloadError, match=message):
        plan(tmp_path, answer)


def test_question_has_no_filter_for_the_agency() -> None:
    """The agency is missing in many old documents, so this filter would hide them."""
    # The question must have the part of the CFR, but not the agency.
    question = httpx.URL(faa_directives._address(1996)).params
    assert question["conditions[cfr][part]"] == "39"
    assert not [name for name in question if "agenc" in name]
