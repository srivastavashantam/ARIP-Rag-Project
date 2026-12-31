"""Read the Advisory Circulars (ACs) and the handbooks of the FAA from PDF files.

Both are guidance. An AC shows one way to follow a rule, but it is not a rule itself.
"""

import logging
import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from arip.core.documents import Document, LegalStatus
from arip.core.exceptions import ParsingError
from arip.core.web_page import read_tree
from arip.parsing.pdf import read_pages

# Messages of this file appear in the log under "arip.parsing.faa_guidance".
logger = logging.getLogger(__name__)

HEADING = re.compile(r"^(\d[\w./-]*) - (.+)$")  # The number and the title of an AC


def parse_faa_circular(path: Path, page: Path, number: str, link: str) -> Document:
    """Read one PDF file of an AC and join it with the details of its web page.

    Args:
        path: The PDF file.
        page: The saved web page of the AC.
        number: The number in the list of the FAA, for example "120-76D".
        link: The address of the web page.

    Returns:
        The document with one section for each page.

    Raises:
        ParsingError: If the PDF file cannot be opened or the web page has no details of
            this AC.
    """
    facts = _facts(page, number)  # The details of the web page
    problems = []  # Points for the review list
    state = facts.get("Status", "")  # For example "Active"
    # The list has only current ACs. Another state would be a contradiction.
    if state.lower() not in ("active", ""):
        problems.append(f"The web page gives the state '{state}'")
    # The text of the PDF file.
    document = _read(path, f"AC {number}", facts.get("Title", ""), "AC", "guidance", problems)
    document.issue_date = _day(facts.get("Date issued", ""))  # The day of publication
    # "Changes" and other rows differ from page to page, so all short facts are kept.
    document.details |= {
        name.lower(): value for name, value in facts.items() if value and len(value) < 500
    }
    document.details["link"] = link  # The address for a citation
    return document  # The document with its text and details


def parse_faa_handbook(path: Path, number: str, title: str, year: str) -> Document:
    """Read one PDF file of a handbook.

    Args:
        path: The PDF file. A handbook can have several, such as an addendum.
        number: For example "FAA-H-8083-31B".
        title: The title in the list of the FAA.
        year: The year in the list.

    Returns:
        The document with one section for each page.

    Raises:
        ParsingError: If the PDF file cannot be opened.
    """
    # A handbook has no web page with details.
    document = _read(path, number, title, "handbook", "guidance", [])
    document.revision = year  # The list gives no exact date
    return document


def _read(
    path: Path, identifier: str, title: str, kind: str, status: LegalStatus, problems: list[str]
) -> Document:
    """Read the pages of a PDF file and build the document."""
    sections, found = read_pages(path)  # One section for each page
    # Spaces and lines do not count.
    letters = sum(sign.isalnum() for section in sections for sign in section.text)
    # Fewer than 200 letters on an average page mean that the file is a scan.
    complete = letters / max(len(sections), 1) > 200
    if not complete:  # ARIP must say that it cannot read this file
        found.append("Almost no text. The file is probably a scan and needs text recognition")
    return Document(
        key=f"{identifier} | {path.name}",  # One AC can have several files
        authority="FAA",
        type=kind,
        identifier=identifier,
        title=title,
        legal_status=status,
        complete=complete,
        details={"file": path.name, "pages": str(max((s.page or 0 for s in sections), default=0))},
        problems=problems + found,
        sections=sections,
    )


def _facts(page: Path, number: str) -> dict[str, str]:
    """Read the details of one AC from the web page.

    A few pages show other documents as well. The page of AC 60-22 also has "60-22-02",
    which is about an engine. Only the details with exactly the right number are used.
    """
    tree = read_tree(page.read_text(encoding="utf-8", errors="replace"))  # The saved page
    found: list[dict[str, str]] = []  # The details of every document on the page
    heading: dict[str, str] = {}  # The heading above the next list
    for element in tree.iter():  # In the order of the page
        # Pages with several documents have headings such as "60-22 - Aeronautical ...".
        if element.tag == "h2" and (match := HEADING.match(_words(element))):
            heading = {"Number": match[1], "Title": match[2]}
        # The other pages have the number and the title as rows of the list.
        elif element.tag == "dl" and "documentInfoList" in element.get("class", ""):
            found.append(heading | _rows(element))
            heading = {}  # A heading belongs only to the list directly below it

    # Every document on the page with this number.
    same = [facts for facts in found if facts.get("Number") == number]
    # An error page has no details, and the wrong details would give a wrong citation.
    if not same:
        raise ParsingError(f"No details of AC {number} in {page.name}")
    # An earlier edition can have the same number. The current one is "Active".
    return next((facts for facts in same if facts.get("Status") == "Active"), same[0])


def _rows(info: ET.Element) -> dict[str, str]:
    """Read the names and values of one list."""
    facts: dict[str, str] = {}  # The name of each row with its value
    name = ""  # The last name
    # Some pages have one more level between the list and its rows, so all are visited.
    for item in info.iter():
        # Each name (dt) is followed by its value (dd).
        if item.tag == "dt":
            name = _words(item)
        elif item.tag == "dd" and name:  # The value of the last name
            facts[name] = _words(item)
    return facts  # Without the number if the page shows it only in a heading


def _words(element: ET.Element) -> str:
    """Return all words of an element in one line."""
    return " ".join(" ".join(element.itertext()).split())  # A gap divides two parts


def _day(value: str) -> date | None:
    """Turn "2026-11-16" into a date. Everything else stays unknown."""
    # Only this form is a safe date.
    return date.fromisoformat(value) if re.fullmatch(r"\d{4}-\d\d-\d\d", value) else None
