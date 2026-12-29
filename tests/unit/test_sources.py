"""Tests for the approved sources and the address check."""

import pytest

from arip.core.exceptions import AddressNotAllowedError
from arip.ingestion.sources import _ALL_SOURCES, SOURCES, check_address


# parametrize runs the same test once for each line of the list.
@pytest.mark.parametrize(
    ("name", "url"),
    [
        # The normal case.
        ("ecfr", "https://www.ecfr.gov/current/title-14"),
        # A source can have more than one website.
        ("ecfr", "https://www.govinfo.gov/bulkdata/ECFR/title-14"),
        # Capital letters in a website name have no meaning.
        ("faa_ac", "https://WWW.FAA.GOV/documentLibrary"),
    ],
)
def test_approved_address_is_allowed(name: str, url: str) -> None:
    """An address of an approved website passes without an error."""
    # The function returns nothing. The test fails if it raises an error.
    check_address(SOURCES[name], url)


# Each address is wrong for the source "faa_ac" in a different way.
@pytest.mark.parametrize(
    "url",
    [
        "http://www.faa.gov/file.pdf",  # not HTTPS
        "https://www.faa.gov.example.com/file.pdf",  # only looks like the FAA
        "https://www.faa.gov@example.com/file.pdf",  # the real website is example.com
        "https://www.dgca.gov.in/file.pdf",  # approved, but for another source
        "/file.pdf",  # no website
        "",
        "https://[broken/file.pdf",  # Python cannot read this address
    ],
)
def test_other_address_is_refused(url: str) -> None:
    """Every address outside the source raises the ARIP error."""
    # The message must name the source, so that the log is useful.
    with pytest.raises(AddressNotAllowedError, match="faa_ac"):
        check_address(SOURCES["faa_ac"], url)


def test_source_names_are_unique() -> None:
    """Two sources with one name would replace each other and share a folder."""
    # A dictionary keeps one entry per name, so a repeated name makes it shorter.
    assert len(SOURCES) == len(_ALL_SOURCES)
