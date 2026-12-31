"""List the files of the FAA Airworthiness Directives (ADs)."""

import json
import logging
import re
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlencode

from pydantic import BaseModel, Field, ValidationError

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile

# Messages of this file appear in the log under "arip.ingestion.faa_directives".
logger = logging.getLogger(__name__)

# The Federal Register publishes every AD. Its API is made for programs.
API = "https://www.federalregister.gov/api/v1/documents.json"
FIRST_YEAR = 1994  # The API has no older ADs, although some of them are still in force
PAGE_SIZE = 1000  # The most that the API gives at once. A year has fewer ADs

# ADs are final rules that change 14 CFR part 39. There is no filter for the agency,
# because the agency is missing in hundreds of documents from 1994 to 1997.
FILTERS = (
    ("conditions[type][]", "RULE"),
    ("conditions[cfr][title]", "14"),
    ("conditions[cfr][part]", "39"),
)

# Only these details are saved. The last two are the addresses of the text.
DETAILS = (
    "document_number",
    "title",
    "publication_date",
    "effective_on",
    "citation",
    "action",
    "abstract",  # A short summary. It often names the AD that is replaced
    "docket_ids",  # Includes the AD number, for example "AD 2026-12-12"
    "pdf_url",  # The official edition
    "full_text_xml_url",
    "raw_text_url",
)

# Only the texts of these aircraft and engines are downloaded (decision of 2026-12-31).
# The lists still name every AD, so ARIP can say that another AD exists.
# "\b" is the edge of a word. It keeps out part numbers such as "SA3777NM".
# All models of the Boeing 737 are kept. A summary can name only the older ones although
# the AD is also for the 737-800, so the models are separated later with the full text.
FLEET = re.compile(
    r"\b737\b|\b777F?\b|\b787\b"  # Boeing. The 777F is the cargo model
    r"|\bA3(?:18|19|20|21)(?:\b|neo|ceo)|\bA350"  # Airbus A320 family and A350
    r"|\bCFM|\bLEAP-1|\bPW1\d{3}G"  # Engines of the Boeing 737 and the A320 family
    r"|\bGE90|\bGEnx|\bTrent XWB"  # Engines of the Boeing 777, the 787 and the A350
)

# The start of a real document. The website can send a page for humans instead.
XML_SIGNATURE = b"<RULE"
TEXT_SIGNATURE = b"[Federal Register"  # Stands below a short web page title


# The text links of these ADs are dead (HTTP 404, checked on 2026-12-31).
# Their official PDF exists, so it is used instead.
PDF_ONLY = frozenset({"00-5330", "00-5582", "00-6491"})
PDF_SIGNATURE = b"%PDF"  # Every PDF starts with this


# The names after "alias" are the names that the API uses.
class _Document(BaseModel):
    """One document in the list of the Federal Register."""

    # The number becomes a file name, so no other signs are accepted.
    number: str = Field(alias="document_number", pattern=r"^[A-Za-z0-9-]+$")
    title: str  # Newer titles name only the maker of the aircraft
    abstract: str | None  # None for some corrections
    published: date = Field(alias="publication_date")  # Not the date of effect
    xml_url: str | None = Field(alias="full_text_xml_url")  # None for most older ADs
    text_url: str | None = Field(alias="raw_text_url")
    pdf_url: str | None  # The official edition. None in 1994


# The API sends more fields, and those are ignored.
class _Answer(BaseModel):
    """The answer of the API for one year."""

    count: int  # All documents of the year
    documents: list[_Document] = Field(alias="results", default=[])  # Missing if there is none


def plan_faa_directives(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Ask for the ADs of every year and choose those of the fleet.

    Only the lists are downloaded here. An AD and its correction are separate documents.
    A replaced AD is included too, because ARIP must know that it is no longer in force.
    An AD for equipment, such as a seat, is missing if its summary names no aircraft.

    Args:
        downloader: The open connection to the source "faa_ad".
        folder: The files go into "documents" and the lists into "lists" inside it.

    Returns:
        One file for each chosen document: XML if there is one, otherwise plain text.
        A few documents have only a PDF.

    Raises:
        AddressNotAllowedError: If an address is not approved or robots.txt refuses it.
        DownloadError: If a list cannot be downloaded or is not complete.
    """
    now = datetime.now(UTC)  # The same time is used for all lists of this run
    files: list[PlannedFile] = []  # Grows with every year
    offered = 0  # All ADs in the lists, also those that are not chosen
    # The newest year comes first, because its ADs are the most useful ones.
    # The API stops counting at 10,000, so each year is asked separately.
    for year in range(now.year, FIRST_YEAR - 1, -1):
        # The time in the name keeps every list. It proves what was offered that day.
        path = folder / "lists" / f"{year}-{now:%Y%m%d-%H%M%S}.json"
        downloader.fetch(PlannedFile(url=_address(year), path=path, accept="application/json"))
        # Stops if the list is not complete.
        documents = _read_list(path, year)
        # Only a new year can be empty. In an older year, the list must be wrong.
        if not documents and year != now.year:
            raise DownloadError(f"No ADs in {path.name}")
        offered += len(documents)
        # The choice comes after the checks, so it cannot hide an incomplete list.
        chosen = [item for item in documents if _in_fleet(item)]
        files += [_planned(item, folder / "documents" / str(year)) for item in chosen]

    # The log shows how many ADs have no text in ARIP.
    logger.info("Chosen for the fleet: %d of %d ADs", len(files), offered)
    # Every format needs its own parser later, so the numbers are shown.
    logger.info("Formats: %s", dict(Counter(file.path.suffix for file in files)))
    return files  # The API does not give any sizes


def list_fleet_files(folder: Path) -> list[tuple[Path, dict[str, object]]]:
    """Find the downloaded ADs of the fleet with their entries in the newest lists.

    A file that was downloaded for an earlier and larger choice is not returned.

    Args:
        folder: The folder of the source "faa_ad".

    Returns:
        The path of each file and its facts, such as title and effective date.

    Raises:
        DownloadError: If a list or a chosen file is missing.
    """
    files: list[tuple[Path, dict[str, object]]] = []  # Each file with its facts
    # Every saved list has its year at the start of its name.
    years = sorted({int(path.name[:4]) for path in (folder / "lists").glob("*-*.json")})
    # Without the lists nobody knows which files belong to the fleet.
    if not years:
        raise DownloadError(f"No list of ADs in {folder / 'lists'}")
    for year in years:
        # The time in the name makes the newest list the last one.
        path = max((folder / "lists").glob(f"{year}-*.json"))
        # Only the directives for the fleet.
        chosen = [item for item in _read_list(path, year) if _in_fleet(item)]
        # The parser needs all facts of the list, not only those of the download.
        facts = {item["document_number"]: item for item in _raw_entries(path)}
        for item in chosen:  # One file for each directive
            # The place where the download saved it.
            file = _planned(item, folder / "documents" / str(year)).path
            # A missing file would be a missing directive.
            if not file.exists():
                raise DownloadError(f"Not downloaded yet: {file.name}")
            files.append((file, facts[item.number]))
    return files  # In the order of the lists


def _raw_entries(path: Path) -> list[dict[str, object]]:
    """Return the entries of a list as they were received."""
    # "_read_list" has already checked the form of this file.
    entries: list[dict[str, object]] = json.loads(path.read_bytes()).get("results") or []
    return entries  # One entry for each directive


def _address(year: int) -> str:
    """Build the question for one year."""
    # urlencode changes signs such as "[" into a form that is allowed in an address.
    return f"{API}?" + urlencode(
        [
            *FILTERS,
            ("conditions[publication_date][year]", year),
            ("per_page", PAGE_SIZE),
            ("order", "oldest"),  # New ADs are then added at the end of the list
            *(("fields[]", name) for name in DETAILS),
        ]
    )


def _read_list(path: Path, year: int) -> list[_Document]:
    """Read the list of one year and check that it is complete."""
    # The file can be a web page or can miss a detail that is needed.
    try:
        answer = _Answer.model_validate_json(path.read_bytes())
    except ValidationError as error:
        # "from error" keeps the real reason.
        raise DownloadError(f"Cannot understand the list {path.name}: {error}") from error

    # A set counts each number once, so a repeated document is found as well.
    numbers = {item.number for item in answer.documents}
    # The count also shows whether the year has more documents than one page.
    if not len(numbers) == len(answer.documents) == answer.count:
        raise DownloadError(
            f"{path.name} has {len(numbers)} different documents, but the count is {answer.count}"
        )
    # A filter that the API does not understand is ignored without an error.
    if any(item.published.year != year for item in answer.documents):
        raise DownloadError(f"{path.name} has documents of another year")
    return answer.documents  # In the order of publication


def _in_fleet(item: _Document) -> bool:
    """Tell whether the title or the summary names an aircraft or engine of the fleet."""
    # Without a summary the aircraft can be unknown, so the document is kept.
    if not item.abstract:
        return True
    # Many titles name only the maker, so the summary is needed as well.
    return FLEET.search(f"{item.title} {item.abstract}") is not None


def _planned(item: _Document, folder: Path) -> PlannedFile:
    """Choose the best format of one document."""
    # The PDF shares its pages with other documents, so it is the last choice.
    if item.number in PDF_ONLY and item.pdf_url:
        path = folder / f"{item.number}.pdf"
        # An error page would not have this signature.
        return PlannedFile(url=item.pdf_url, path=path, signature=PDF_SIGNATURE)
    # In XML the parts of an AD are marked, so it is easier to read correctly.
    if item.xml_url:
        # The document number is unique, so two files never share a name.
        path = folder / f"{item.number}.xml"
        # A page for humans would not have this signature.
        return PlannedFile(url=item.xml_url, path=path, signature=XML_SIGNATURE)
    # Older documents have only the plain text.
    if item.text_url:
        path = folder / f"{item.number}.txt"
        # The signature is different, because the format is different.
        return PlannedFile(url=item.text_url, path=path, signature=TEXT_SIGNATURE)
    # Without a text, the AD would be missing and nobody would notice it.
    raise DownloadError(f"Document {item.number} has no text")
