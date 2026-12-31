"""Read the details of an Airworthiness Directive (AD) from its page on the EASA website.

ARIP has only the details, not the text of the directive. The PDF files say "All rights
reserved", so they are not downloaded until EASA allows it.
"""

import logging
import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from arip.core.documents import Document, Section, Status
from arip.core.exceptions import ParsingError
from arip.core.web_page import read_tree

# Messages of this file appear in the log under "arip.parsing.easa_directives".
logger = logging.getLogger(__name__)

LINK = "https://ad.easa.europa.eu/ad/"  # The number of the directive follows
# The words that the page uses for the state of a directive.
SUPERSEDED = re.compile(r"SUPERSEDED", re.IGNORECASE)
# EASA uses one "L", but both forms are correct English.
CANCELLED = re.compile(r"CANCELL?ED", re.IGNORECASE)


def parse_easa_directive(path: Path) -> Document:
    """Read one details page.

    Args:
        path: The saved page. Its name is the number of the directive.

    Returns:
        A document with "complete" set to False, because the text itself is missing.

    Raises:
        ParsingError: If the page is not the page of this directive.
    """
    page = read_tree(path.read_text(encoding="utf-8"))  # The saved page as a tree
    # Each row of this table has a name and a value.
    table = next((t for t in page.iter("table") if t.get("class") == "table-detail"), None)
    if table is None:  # An error page has no such table
        raise ParsingError(f"No details in {path.name}")
    rows = {}  # The name of each row with its value
    for row in table.iter("tr"):  # One fact in each row
        cells = [cell for cell in row if cell.tag == "td"]  # The columns of this row
        # Rows inside the value of another row have another form.
        if len(cells) == 2 and cells[0].get("class") == "title":
            rows[_words(cells[0])] = cells[1]
    facts = {name: _words(cell) for name, cell in rows.items()}  # The visible words of each value
    number = facts.get("Number", "")  # The number that the page itself gives
    # The page of another directive would give wrong dates.
    if number != path.stem:
        raise ParsingError(f"{path.name} has the details of '{number}'")

    # The heading is "2006-0069R1 : SUPERSEDED BY EASA AD 2007-0213" or has the title.
    title = next((_words(h) for h in page.iter("h2") if _words(h).startswith(number)), "")
    title = title.removeprefix(number).strip(" :")  # Only the title is left
    problems = [] if title else ["No title was found"]  # A person must look for the title
    # The date must have the usual form. Other words are never guessed.
    issued, starts = _day(facts.get("Issue date", "")), _day(facts.get("Effective date", ""))
    if starts is None:  # A missing date is reported
        problems.append(f"No effective date: '{facts.get('Effective date', '')}'")

    country = facts.get("Issued by", "")  # The authority that published the directive
    # The types stand in a list below the name of their manufacturer.
    types = rows.get("Approval Holder / Type Designation")
    # Without this row the aircraft are unknown.
    aircraft = _types(types) if types is not None else ""
    # All facts as readable text.
    lines = [f"{name}: {value}" for name, value in facts.items() if value]
    return Document(
        key=number,
        # An AD of another country, such as France before 2003, is not a work of EASA.
        authority="EASA" if country == "Europe" else country or "unknown",
        type="AD",
        identifier=f"{'EASA' if country == 'Europe' else country} AD {number}".strip(),
        title=title,
        legal_status="binding",
        status=_status(title),
        issue_date=issued,
        start_date=starts,
        applicability=aircraft,
        complete=False,
        details={
            "link": f"{LINK}{number}",
            "limit": "Only the details. The text is in the official document at the link",
            "state": title if _status(title) != "active" else "",
            "ata_chapter": facts.get("ATA Chapter", ""),
            "supersedure": facts.get("Supersedure", ""),
            "revision_note": facts.get("Revision", ""),
        },
        problems=problems,
        sections=[Section(title="Details", text="\n".join(lines), kind="note")],
    )


def _status(title: str) -> Status:
    """Read the state from the title. Without one of these words, it is active."""
    # Both words can appear. "Superseded" says more, because a newer directive exists.
    if SUPERSEDED.search(title):
        return "superseded"
    return "cancelled" if CANCELLED.search(title) else "active"  # The usual state is "active"


def _types(cell: ET.Element) -> str:
    """Return manufacturers and types, for example "AIRBUS S.A.S.: A318, A319"."""
    groups = []  # One text for each manufacturer
    for holder in cell.iter("li"):
        # The types are list items inside the item of their manufacturer.
        if holder.get("class") == "tc_holder":
            items = [item for item in holder.iter("li") if item is not holder]
            # A type can have its models as a further list, so only its own words are used.
            names = [" ".join((item.text or "").split()) for item in items]
            maker = " ".join((holder.text or "").split())  # The name of the manufacturer
            groups.append(f"{maker}: {', '.join(dict.fromkeys(filter(None, names)))}")
    return "; ".join(groups) or _words(cell)  # Another form of the cell is used as it is


def _words(element: ET.Element) -> str:
    """Return all words of an element in one line."""
    # A gap between two parts keeps the names of two aircraft apart.
    return " ".join(" ".join(element.itertext()).split())


def _day(value: str) -> date | None:
    """Turn "2006-04-07" into a date. Everything else stays unknown."""
    # Only this form is a safe date.
    return date.fromisoformat(value) if re.fullmatch(r"\d{4}-\d\d-\d\d", value) else None
