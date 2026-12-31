"""List the details pages of the EASA Airworthiness Directives (ADs) that FAA ADs name.

Only the details are used: number, title, dates, aircraft and replaced ADs. The PDF
files say "All rights reserved", so they are not downloaded until EASA allows it.
The website is searched first, because it keeps only the newest revision of an AD.
"""

import html
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile

# Messages of this file appear in the log under "arip.ingestion.easa_directives".
logger = logging.getLogger(__name__)

PAGE_URL = "https://ad.easa.europa.eu/ad/"  # The number of the AD follows
SEARCH_URL = "https://ad.easa.europa.eu/search/"

# A search result has one such link for each AD that was found.
RESULT = re.compile(r'<a href="https://ad\.easa\.europa\.eu/ad/([A-Za-z0-9_-]+)" class="easa_cd">')
# "Displaying 1 record in total" or "records 1 to 2 out of a total of 2 publications".
TOTAL = re.compile(r"Displaying\s+(?:records \d+ to \d+ out of a total of\s+)?(\d+)")
NO_RESULT = "Sorry, no results found"  # Instead of the heading

PAGE_SIGNATURE = b"EASA Safety Publications Tool"  # The title of every page
FIRST_YEAR = 2003  # EASA started its work in this year

# For example "2026-0060R1" (first revision) and "2017-0024-E" (emergency AD).
# A space can stand inside the number, because the printed line ended there.
NUMBER = re.compile(
    r"(?<![\w-])(20\d\d)-\s?(\d{4})(?!\d)"  # Not a part of "FAA-2019-0188"
    r"((?:\s?-?\s?(?:R\d+|E|CN)\b)*)"  # The kind of AD and its revision
)
# The FAA uses the same form for other numbers, so EASA must be named shortly before.
AUTHORITY = re.compile(r"EASA|European (?:Union )?Aviation Safety")
BEFORE = 200  # So many signs before the number are searched for the name
# These words directly before a number mean that it is not the number of an AD.
NOT_AN_AD = re.compile(r"(?:approval(?: ref\.| No\.)?|STC|Docket No\.|FAA) ?$", re.IGNORECASE)


def plan_easa_searches(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Plan one search on the EASA website for each EASA AD that a saved FAA AD names.

    EASA keeps only the newest revision of an AD. If an FAA AD names "2019-0171", the
    website can have only "2019-0171R2". The search finds every revision that is left.

    Args:
        downloader: The open connection to the source "easa". It is not used here.
        folder: The folder of EASA. The folder "faa_ad" must stand next to it.

    Returns:
        One page with search results for each number, sorted by number.

    Raises:
        DownloadError: If the FAA ADs are not here yet.
    """
    # The search needs the number without its revision.
    bases = sorted({_base(number) for number in _named_numbers(folder)})
    # The website expects these two fields in the form.
    return [
        PlannedFile(
            url=SEARCH_URL,
            path=_search_path(base, folder),
            accept="text/html",
            form={"fi_action": "simple", "fi_keyword": base},
            signature=PAGE_SIGNATURE,
        )
        for base in bases
    ]


def plan_easa_directives(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Plan the details page of each EASA AD that a saved FAA AD names.

    An FAA AD often says that the work must follow an EASA AD. ARIP can then name this
    document with its dates and its link. The revision can be newer than the one that
    the FAA names, and the two can have different requirements.

    Args:
        downloader: The open connection to the source "easa". It is not used here.
        folder: The pages go into "directives" inside it. "searches" must be complete.

    Returns:
        One web page for each AD and revision that EASA offers, sorted by number.

    Raises:
        DownloadError: If the FAA ADs or the search results are not here yet, or if a
            search result is not complete.
    """
    named = _named_numbers(folder)  # With the revisions that the FAA wrote
    bases = {_base(number) for number in named}  # Without revisions, like the searches
    # Without one search, an AD could disappear without a message.
    missing = [base for base in bases if not _search_path(base, folder).exists()]
    if missing:
        # The message names the step that must run again.
        raise DownloadError(f"{len(missing)} searches are missing. Start easa_searches first")

    offered: set[str] = set()  # Every number that has a page
    for base in bases:
        # A search also finds other ADs that only mention this number.
        found = _read_search(_search_path(base, folder))
        offered |= {number for number in found if _base(number) == base}

    # The FAA can name a revision that EASA has replaced. A person must know this later.
    logger.info("Named revisions that EASA no longer offers: %d", len(named - offered))
    # These can be typing mistakes of the FAA.
    unknown = bases - {_base(number) for number in offered}
    # The log names them, so that a person can check them.
    if unknown:
        logger.warning("EASA has no page for: %s", ", ".join(sorted(unknown)))

    # The number is also the name of the page.
    return [plan_page(number, folder) for number in sorted(offered)]


def plan_page(number: str, folder: Path) -> PlannedFile:
    """Plan the details page of one AD.

    Args:
        number: The number on the EASA website, for example "2026-0060R1".
        folder: The page goes into "directives" inside it.

    Returns:
        The web page with its address and its place on this computer.
    """
    # The signature refuses a page of another website, for example a login page.
    return PlannedFile(
        url=f"{PAGE_URL}{number}",
        path=folder / "directives" / f"{number}.html",
        accept="text/html",
        signature=PAGE_SIGNATURE,
    )


def _base(number: str) -> str:
    """Remove the revision and the kind: "2019-0171R2" becomes "2019-0171"."""
    return number[:9]  # Four digits, a dash and four digits


def _search_path(base: str, folder: Path) -> Path:
    """Give the place of one search result."""
    return folder / "searches" / f"{base}.html"  # Both plans must use the same place


def _named_numbers(folder: Path) -> set[str]:
    """Collect the numbers of EASA ADs from all saved FAA ADs."""
    # The PDF files are left out. They are older than EASA.
    saved = folder.parent / "faa_ad" / "documents"
    # Record files (.jsonl) also stand in this folder, so the format is checked.
    documents = [path for path in saved.rglob("*") if path.suffix in {".xml", ".txt"}]
    # An empty folder must not look like "no EASA AD is named".
    if not documents:
        # The message names the step that is missing.
        raise DownloadError("Download the data set faa_directives first")

    numbers: set[str] = set()  # A set keeps each number once
    naming = 0  # FAA documents with at least one EASA number
    for path in documents:
        # An unknown sign is replaced, because it cannot be a part of a number.
        found = find_numbers(path.read_text(encoding="utf-8", errors="replace"))
        naming += bool(found)  # True counts as 1
        numbers |= found

    # A typing mistake of the FAA, such as 2033, has no page. The log keeps it.
    this_year = datetime.now(UTC).year  # A later year cannot exist yet
    # The first four signs of a number are the year.
    wrong = {number for number in numbers if not FIRST_YEAR <= int(number[:4]) <= this_year}
    # Nothing is written if all years are possible.
    if wrong:
        logger.warning("Numbers with an impossible year: %s", ", ".join(sorted(wrong)))

    # These numbers show how much of the FAA text depends on EASA.
    logger.info("%d of %d FAA documents name an EASA AD", naming, len(documents))
    return numbers - wrong  # With revisions, exactly as the FAA wrote them


def _read_search(path: Path) -> set[str]:
    """Return the numbers in one search result and check that none is missing."""
    # The website uses UTF-8. An unknown sign cannot be a part of a number.
    page = path.read_text(encoding="utf-8", errors="replace")
    # The website says clearly when it finds nothing.
    if NO_RESULT in page:
        return set()
    numbers = set(RESULT.findall(page))  # Each number once
    # The heading gives the total. A long result has a second page, which is not here.
    total = TOTAL.search(page)
    # An error page has no heading, so it is refused as well.
    if not total or int(total[1]) != len(numbers):
        # The file name shows which search must be repeated.
        raise DownloadError(f"The search result {path.name} is not complete")
    return numbers  # Also other ADs that mention the number


def find_numbers(document: str) -> set[str]:
    """Find the numbers of EASA ADs in the text of an FAA AD.

    Args:
        document: The text or the XML of one FAA AD.

    Returns:
        The numbers without spaces, for example {"2026-0060R1"}.
    """
    # XML tags and special signs are changed into the text that a person reads.
    text = html.unescape(re.sub(r"<[^>]+>", " ", document))
    # Printed texts use several kinds of dashes. All of them become "-".
    text = " ".join(re.sub(r"[\u2010-\u2014]", "-", text).split())

    numbers = set()  # The same AD is often named many times
    # Each number is judged by the words in front of it.
    for match in NUMBER.finditer(text):
        # "max" keeps the start inside the text.
        before = text[max(0, match.start() - BEFORE) : match.start()]
        # Both conditions are needed: EASA is named, and the number is of an AD.
        if AUTHORITY.search(before) and not NOT_AN_AD.search(before):
            year, count, kind = match.groups()
            numbers.add(f"{year}-{count}{kind.replace(' ', '')}")
    return numbers  # Empty if the FAA AD does not depend on EASA
