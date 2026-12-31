"""Read the Civil Aviation Requirements (CARs) of DGCA India.

The details of a CAR stand in the list on the website, and its text is a PDF file. A few
CARs have no PDF. Their text is a hidden part of the list.
"""

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from arip.core.documents import Document, Section
from arip.core.exceptions import ParsingError
from arip.core.web_page import read_tree
from arip.parsing.pdf import read_pages

# Messages of this file appear in the log under "arip.parsing.dgca_cars".
logger = logging.getLogger(__name__)

SERIES = re.compile(r"SERIES\s+([A-Z])\b", re.IGNORECASE)  # The row above the CARs
SECTION = re.compile(r"section-(\d+)-")  # The name of a saved list
DAY = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b")  # "28.02.2026"
PDF_LINK, TEXT_LINK = "dynamicPdf/", "dynamicHtml/"  # The two kinds of links
COLUMNS = 5  # Part, issue, subject, latest amendment and its date


@dataclass(frozen=True)
class CarEntry:  # The facts of one row
    """One CAR in the list of a section."""

    section: str  # "2" is airworthiness
    series: str  # For example "B"
    part: str  # For example "Part I"
    issue: str  # For example "Issue IV 21.08.1990"
    subject: str
    amendment: str  # For example "Rev 7"
    amendment_date: str
    code: str  # The code of the PDF file, or "" if the text is in the list
    text: str  # The hidden text, or ""

    @property
    def identifier(self) -> str:
        """Return the name for a citation, for example "CAR Section 2 Series B Part I"."""
        # The website often writes a small "l" instead of the Roman "I", as in "Part lV".
        part = re.sub(r"\b[lIVX]+\b", lambda found: found[0].replace("l", "I"), self.part)
        # Without double spaces.
        return " ".join(f"CAR Section {self.section} Series {self.series} {part}".split())


def read_car_list(path: Path) -> list[CarEntry]:
    """Read the list of one section.

    Args:
        path: The saved list, for example "section-2-20261229-192905.html".

    Returns:
        The CARs that are in force, in the order of the list.

    Raises:
        ParsingError: If the list has no CARs or a row cannot be understood.
    """
    name = SECTION.search(path.name)  # The number of the section stands in the name of the file
    # Without the number of the section, no CAR could be cited.
    if not name:
        raise ParsingError(f"No section number in the name {path.name}")
    entries: list[CarEntry] = []  # The result
    series = ""  # The last heading "SERIES ..." of the list
    # In the order of the website.
    for row in _rows(read_tree(path.read_text(encoding="utf-8", errors="replace"))):
        # The visible words of each column.
        cells = [_visible(cell) for cell in row if cell.tag == "td"]
        # "SERIES B - APPROVAL OF ..." applies to all rows below it.
        if len(cells) < COLUMNS:
            found = SERIES.search(" ".join(cells))
            # Another heading does not change the series.
            series = found[1].upper() if found else series
            continue
        # The links of this row that have an address.
        links = [link for link in row.iter("a") if link.get("data-url") or link.get("href")]
        # The website uses both ways to write an address.
        addresses = [link.get("data-url") or link.get("href") or "" for link in links]
        # The codes of the PDF files.
        codes = [text.removeprefix(PDF_LINK) for text in addresses if text.startswith(PDF_LINK)]
        # The texts that are hidden in the list.
        texts = [_hidden(link) for link in links if link.get("data-url") == TEXT_LINK]
        # The row with the column titles and rows without a text have no link.
        if not codes and not texts:
            continue
        # A revoked CAR is not in force. One of them has the link of another CAR.
        if "REVOKED" in cells[1].upper():
            continue
        # Without a series, the CAR would get a wrong name.
        if not series:
            raise ParsingError(f"No series above {cells} in {path.name}")
        # Usually there is one link. Two links are two files with the same details.
        pairs = [(code, "") for code in codes] + [("", text) for text in texts]
        for code, text in pairs:  # One entry for each file or hidden text
            part, issue, subject, amendment, day = cells[:COLUMNS]  # The columns of the list
            entries.append(
                CarEntry(name[1], series, part, issue, subject, amendment, day, code, text)
            )
    # An empty list is an error page.
    if not entries:
        raise ParsingError(f"No CAR in {path.name}")
    return entries  # Only CARs that are in force


def parse_dgca_car(entry: CarEntry, path: Path | None) -> Document:
    """Read the text of one CAR and join it with its details.

    Args:
        entry: The row of the list.
        path: The PDF file. None means that the text is in the list, or that DGCA gives none.

    Returns:
        The CAR with one section for each page.

    Raises:
        ParsingError: If the PDF file cannot be opened.
    """
    problems: list[str] = []  # Points for the review list
    # The hidden text of the list has no pages.
    if path is None:
        sections = [Section(title=entry.subject, text=entry.text)] if entry.text else []
    else:
        sections, problems = read_pages(path)  # One section for each page

    issue_date = _day(entry.issue)  # The day of this issue
    amended = _day(entry.amendment_date)  # The day of the latest amendment
    # A date that was not understood must be checked in the document.
    if entry.amendment_date and amended is None:
        problems.append(f"Amendment date not understood: {entry.amendment_date}")
    if issue_date is None:  # The issue has no date in the list
        problems.append(f"No issue date in '{entry.issue}'")
    # A scan without text cannot be searched. ARIP must know that this CAR exists.
    letters = sum(sign.isalnum() for section in sections for sign in section.text)
    pages = max(len(sections), 1)  # A CAR without a page must not lead to a division by zero
    complete = letters / pages > 200  # An ordinary page has more than 1,000 letters
    # The website has the CAR in its list, but neither a PDF file nor a hidden text.
    if path is None and not sections:
        problems.append("No PDF file and no text on the website for this CAR")
    # Without text, or with only a few words, the pages are pictures.
    elif not complete:
        problems.append("Almost no text. The file is probably a scan and needs text recognition")

    details = {
        "section": entry.section,
        "series": entry.series,
        "part": entry.part,
        "issue": entry.issue,
        "amendment": " ".join(f"{entry.amendment} {entry.amendment_date}".split()),
        "amendment_date": amended.isoformat() if amended else "",
        # The parent rules change on 1 January 2027. This was found in the audit of Phase 5.
        "warning": "New parent rules apply from 2027-01-01. Check that this CAR still applies",
    }
    return Document(
        # Two issues of one CAR can be in the list, so the issue belongs to the key. The
        # amendment does not, so that an amended CAR becomes a new version.
        key=f"{entry.identifier} | {entry.issue}",
        authority="DGCA",
        type="CAR",
        identifier=entry.identifier,
        title=entry.subject,
        legal_status="binding",
        revision=" ".join(f"{entry.issue} {entry.amendment}".split()),
        issue_date=issue_date,
        # Many CARs say "effective forthwith". That is not a date, so nothing is guessed.
        start_date=None,
        complete=complete,
        details={name: value for name, value in details.items() if value},
        problems=problems,
        sections=sections,
    )


def _rows(page: ET.Element) -> list[ET.Element]:
    """Return the rows of the list, without the rows inside a hidden text."""
    # The tables inside a hidden text belong to the CAR, not to the list.
    hidden = {
        id(row)
        for part in page.iter("div")
        if part.get("class") == "targetHtml"
        for row in part.iter("tr")
    }
    # Only the rows of the list itself.
    return [row for row in page.iter("tr") if id(row) not in hidden]


def _visible(cell: ET.Element) -> str:
    """Return the words of a cell without the hidden text."""
    parts = [cell.text or ""]  # The words before the first child
    for child in cell:
        # The whole text of a CAR can be hidden inside the first cell.
        if child.get("class") != "targetHtml":
            parts.append(_visible(child))
        parts.append(" " if child.tag in ("br", "p", "div") else "")
        parts.append(child.tail or "")
    return " ".join("".join(parts).split())  # In one line


def _hidden(link: ET.Element) -> str:
    """Return the hidden text of a CAR, with one line for each paragraph."""
    # The website gives this class to each hidden text.
    part = next((item for item in link.iter("div") if item.get("class") == "targetHtml"), None)
    # Some pages close the link before the hidden text. The caller then finds no text.
    if part is None:
        return ""

    # Each paragraph becomes one line.
    def walk(element: ET.Element) -> str:
        """Collect the words of one element."""
        words = element.text or ""  # The words before the first child
        for child in element:  # In the order of the page
            words += walk(child)
            # These tags end a line for the reader.
            words += "\n" if child.tag in ("br", "p", "div", "tr", "li", "table") else ""
            words += " | " if child.tag == "td" else ""
            words += child.tail or ""
        return words  # All words of this element

    lines = [" ".join(line.split()) for line in walk(part).splitlines()]  # Remove needless spaces
    return "\n".join(line for line in lines if line)  # Without empty lines


def _day(text: str) -> date | None:
    """Find a date such as "28.02.2026". An impossible date is not repaired."""
    found = DAY.search(text)  # The first date in the text
    # Many CARs have no amendment.
    if not found:
        return None
    day, month, year = map(int, found.groups())  # In India the day stands first
    # "99" means 1999. DGCA has no CAR from before 1950.
    if year < 100:
        year += 1900 if year >= 50 else 2000
    # A typing mistake such as "31.02." must not become another day.
    try:
        return date(year, month, day)
    except ValueError:
        return None  # The caller reports it
