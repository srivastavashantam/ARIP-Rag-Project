"""List the details pages of all European Airworthiness Directives (ADs) for the fleet.

The European authority approved the design of these products, so its ADs come first.
The data set "easa_directives" has only the ADs that an FAA AD names.
"""

import html
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.easa_directives import PAGE_SIGNATURE, RESULT, SEARCH_URL, TOTAL, plan_page

# Messages of this file appear in the log under "arip.ingestion.easa_fleet".
logger = logging.getLogger(__name__)

# Each name is searched, because an AD for the A319 does not always name the A320.
# The engines have their own ADs, which do not name an aircraft type.
PRODUCTS = (
    *("A318", "A319", "A320", "A321", "A350"),
    *("CFM56-5B", "CFM56-7B", "LEAP-1A", "LEAP-1B", "Trent XWB"),
)
PAGE_SIZE = 20  # The website shows so many ADs on one page

# One row of the result, and the aircraft or engine types inside it.
ROW = re.compile(r"<tr onmouseover.*?</tr>", re.DOTALL)
TYPE = re.compile(r'title="Type">(.*?)(?:<ul|</li>)', re.DOTALL)  # Ends before the models

# "2026-0060R1" is an AD of EASA. "F-2005-212" is an older AD of France, the first
# authority of the Airbus aircraft. The letters of other countries are used in the same way.
# Proposals ("26-145") and safety information ("2025-08") are not mandatory.
DIRECTIVE = re.compile(r"20\d\d-\d{4}|(?:U?F|US|CF|G)-\d")


def plan_easa_fleet(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Search the ADs of each aircraft and engine and plan their details pages.

    Only the result lists are downloaded here. An AD for equipment, such as a seat, is
    missing if its row does not have one of these types.

    Args:
        downloader: The open connection to the source "easa".
        folder: The lists go into "lists" and the pages into "directives" inside it.

    Returns:
        One web page for each AD, sorted by number.

    Raises:
        AddressNotAllowedError: If an address is not approved or robots.txt refuses it.
        DownloadError: If a list cannot be downloaded or is not complete.
    """
    now = datetime.now(UTC)  # The same time is used for all lists of this run
    chosen: set[str] = set()  # The same AD is often for several types
    for product in PRODUCTS:
        rows = _search(downloader, folder / "lists", product, f"{now:%Y%m%d-%H%M%S}")
        # The search also finds ADs that only mention the product in their title.
        found = {number for number, types in rows.items() if _is_fleet(number, types)}
        logger.info("%s: %d of %d results are ADs for the fleet", product, len(found), len(rows))
        chosen |= found
    # The number is also the name of the page.
    return [plan_page(number, folder) for number in sorted(chosen)]


def _search(downloader: Downloader, folder: Path, product: str, time: str) -> dict[str, set[str]]:
    """Return the number and the types of every result for one name."""
    rows: dict[str, set[str]] = {}  # Grows with every page
    total = page = 1  # The first page gives the real total
    # Ask for pages until all results had their place.
    while (page - 1) * PAGE_SIZE < total:
        path = folder / f"fleet-{product.replace(' ', '')}-{time}-{page:03}.html"
        # The website reads the form again for each page.
        plan = PlannedFile(
            url=f"{SEARCH_URL}page-{page}",
            path=path,
            accept="text/html",
            form={"fi_action": "simple", "fi_keyword": product},
            signature=PAGE_SIGNATURE,
        )
        downloader.fetch(plan)
        # The website uses UTF-8. An unknown sign cannot be a part of a number.
        text = path.read_text(encoding="utf-8", errors="replace")
        # An error page has no heading with the total.
        heading = TOTAL.search(text)
        if not heading:
            # The file name shows the product and the page.
            raise DownloadError(f"Cannot understand the list {path.name}")
        total = int(heading[1])  # The same on every page
        rows |= _read_rows(text)
        page += 1

    # A new AD during the search moves the others, and one could be missed.
    if len(rows) != total:
        raise DownloadError(f"{product}: {len(rows)} different results, but the total is {total}")
    return rows  # Also proposals and other products


def _read_rows(text: str) -> dict[str, set[str]]:
    """Read the number and the types of each row of one page."""
    rows = {}  # The number and its types
    for row in ROW.findall(text):
        # A row without a number is noticed later, because the total is then different.
        if number := RESULT.search(row):
            # The searched word has its own tag, so the tags are removed first.
            names = [html.unescape(re.sub(r"<[^>]+>", "", name)) for name in TYPE.findall(row)]
            # Line breaks stand around the names.
            rows[number[1]] = {name.strip() for name in names}
    return rows  # Usually 20, and fewer on the last page


def _is_fleet(number: str, types: set[str]) -> bool:
    """Tell whether this is a directive for an aircraft or engine of the fleet."""
    # A type can have a longer name, for example "LEAP-1A/-1C" or "RB211 Trent XWB".
    return DIRECTIVE.match(number) is not None and any(
        product in name for name in types for product in PRODUCTS
    )
