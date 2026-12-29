"""The approved sources, and the check that keeps downloads inside them."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from arip.core.exceptions import AddressNotAllowedError


# BaseModel checks each value, so a wrong authority name is found when ARIP starts.
class Source(BaseModel):
    """One approved source of documents.

    Attributes:
        name: The short name, also used as the folder name in ``data/raw``.
        authority: The organisation that publishes the documents.
        hosts: The only websites from which this source may be downloaded.
        pause_seconds: The waiting time between two requests to the same website.
    """

    model_config = ConfigDict(frozen=True)  # A source cannot change while ARIP runs

    name: str  # Short and without spaces, because it is also a folder name
    # Only these three names are accepted. A new authority needs its own audit first.
    authority: Literal["FAA", "EASA", "DGCA"]
    hosts: frozenset[str]  # A set that cannot be changed later
    pause_seconds: float = 1.0  # One second, unless a source needs more


# Only sources that passed the Phase 5 audit are listed here.
_ALL_SOURCES = (
    # The regulations: eCFR gives the history, and GovInfo gives the text.
    Source(name="ecfr", authority="FAA", hosts=frozenset({"www.ecfr.gov", "www.govinfo.gov"})),
    # Advisory Circulars: accepted ways to follow the regulations.
    Source(name="faa_ac", authority="FAA", hosts=frozenset({"www.faa.gov"})),
    # Airworthiness Directives: the Federal Register finds them, GovInfo gives the text.
    Source(
        name="faa_ad",
        authority="FAA",
        hosts=frozenset({"www.federalregister.gov", "www.govinfo.gov"}),
    ),
    # Guidance only: the AIM and the FAA handbooks are not regulations.
    Source(name="faa_guidance", authority="FAA", hosts=frozenset({"www.faa.gov"})),
    # The first website has the rules, and the second one has the Airworthiness Directives.
    Source(
        name="easa",
        authority="EASA",
        hosts=frozenset({"www.easa.europa.eu", "ad.easa.europa.eu"}),
    ),
    # The DGCA website is slow, so it gets a longer pause.
    Source(name="dgca", authority="DGCA", hosts=frozenset({"www.dgca.gov.in"}), pause_seconds=2.0),
)

# The same sources, found by name: SOURCES["ecfr"].
SOURCES = {source.name: source for source in _ALL_SOURCES}


def check_address(source: Source, url: str) -> None:
    """Stop if an address does not belong to the source.

    Call this before every request and for every redirect, because an approved
    website can send the program to another one.

    Args:
        source: The source that is being downloaded.
        url: The full address of the file or page.

    Raises:
        AddressNotAllowedError: If the address cannot be read, does not use HTTPS
            or its website is not approved for this source.

    Example:
        >>> check_address(SOURCES["ecfr"], "https://www.ecfr.gov/current/title-14")
    """
    # Split the address into its parts, such as "https" and the website name.
    try:
        parts = urlsplit(url)
    except ValueError as error:
        # Python cannot read the address, for example "https://[broken".
        raise AddressNotAllowedError(f"Address not valid for {source.name}: {url}") from error

    # HTTPS protects the file from being changed on its way.
    # The whole host name is compared, so "www.faa.gov.example.com" is refused.
    if parts.scheme != "https" or parts.hostname not in source.hosts:
        # The message names the source and the address, so the log shows what was refused.
        raise AddressNotAllowedError(f"Address not allowed for {source.name}: {url}")
