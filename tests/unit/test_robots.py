"""Tests for the robots.txt reader. They need no internet connection."""

import pytest

from arip.ingestion.robots import RobotsRules

# Short copies of the real files, read in December 2026. The layout is unchanged,
# because the empty lines and the spaces at the start are what makes them difficult.
ECFR = """
User-agent: *

  Sitemap: https://www.ecfr.gov/sitemaps/sitemap.xml.gz
  Disallow: /search

  # Don't index developer tool links
  Disallow: /api/versioner/v1/full/
"""

# Here an empty line stands between the rules, and "User-Agent" has a capital "A".
FEDERAL_REGISTER = """
  User-Agent: *
  Disallow: /documents/current

  Disallow: /documents/search
"""

# GovInfo closes its search pages, but not the bulk files that ARIP needs.
GOVINFO = """
User-agent: *
Disallow: /core/
Disallow: /app/search/*
"""

# The FAA closes a folder, but allows the style files inside it.
FAA = """
User-agent: *
Allow: /core/*.css$
Disallow: /core/
Disallow: /search?
"""

# EASA refuses every address with a question mark.
EASA = """
User-agent: *
Disallow: /*?
"""


# Addresses that ARIP needs, or that the website keeps open.
@pytest.mark.parametrize(
    ("text", "url"),
    [
        (ECFR, "https://www.ecfr.gov/api/versioner/v1/versions/title-14.json"),
        (FEDERAL_REGISTER, "https://www.federalregister.gov/api/v1/documents.json?per_page=5"),
        (GOVINFO, "https://www.govinfo.gov/bulkdata/ECFR/title-14/ECFR-title14.xml"),
        (FAA, "https://www.faa.gov/documentLibrary/media/Advisory_Circular/AC%20117-3.pdf"),
        (FAA, "https://www.faa.gov/core/misc/a.css"),  # "Allow" is the longer rule
        (EASA, "https://www.easa.europa.eu/en/downloads/136682/en"),
    ],
)
def test_real_rules_allow_address(text: str, url: str) -> None:
    """An open address of a real website gives no reason to stop."""
    assert RobotsRules(text).refusal(url) is None


# Addresses that the websites close for all programs.
@pytest.mark.parametrize(
    ("text", "url"),
    [
        (ECFR, "https://www.ecfr.gov/api/versioner/v1/full/2026-12-01/title-14.xml"),
        (ECFR, "https://www.ecfr.gov/search?q=MEL"),
        (FEDERAL_REGISTER, "https://www.federalregister.gov/documents/search?q=x"),
        (GOVINFO, "https://www.govinfo.gov/app/search/x"),
        (FAA, "https://www.faa.gov/core/a.txt"),
        (FAA, "https://www.faa.gov/search?q=x"),  # the rule includes the "?"
        (EASA, "https://www.easa.europa.eu/en/document-library?page=2"),
    ],
)
def test_real_rules_refuse_address(text: str, url: str) -> None:
    """A closed address of a real website gives a reason to stop."""
    assert RobotsRules(text).refusal(url) is not None


# Each line has rules for all programs, a path, and the expected answer.
@pytest.mark.parametrize(
    ("rules", "path", "allowed"),
    [
        # The longest rule wins, wherever it stands in the file.
        ("Disallow: /a\nAllow: /a/b", "/a/b/c", True),
        ("Allow: /a\nDisallow: /a/b", "/a/b/c", False),
        # With the same length, "Allow" wins.
        ("Disallow: /a\nAllow: /a", "/a", True),
        # "$" means that the address must end there.
        ("Disallow: /*.pdf$", "/x.pdf", False),
        ("Disallow: /*.pdf$", "/x.pdfs", True),
        # A dot is only a dot, not "any character".
        ("Disallow: /a.b", "/aXb", True),
        # A rule describes the start of the path, not its middle.
        ("Disallow: /a", "/b/a", True),
        # "%7E" is another way to write "~".
        ("Disallow: /%7Ea", "/~a", False),
        # An empty "Disallow" refuses nothing.
        ("Disallow:", "/a", True),
        # One slash closes the whole website, also the address without a path.
        ("Disallow: /", "", False),
    ],
)
def test_rule_matching(rules: str, path: str, allowed: bool) -> None:
    """Patterns are compared as the robots.txt standard describes."""
    # Put the rules under "*", which means every program.
    reason = RobotsRules(f"User-agent: *\n{rules}").refusal(f"https://example.com{path}")
    # No reason means that the address is allowed.
    assert (reason is None) == allowed


# The whole file is given here, because its structure is what is tested.
@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        # A file without any rule closes nothing.
        ("", True),
        # A refusal for one known AI program is enough to stop ARIP.
        ("User-agent: *\nAllow: /\n\nUser-agent: ClaudeBot\nDisallow: /", False),
        # A program without a connection to AI use does not count.
        ("User-agent: *\nAllow: /\n\nUser-agent: OtherBot\nDisallow: /", True),
        # Two names can share one set of rules, and a name can have a version.
        ("User-agent: OtherBot\nUser-agent: GPTBot/1.0\nDisallow: /a", False),
        # A name after a rule starts a new set, so this rule is only for OtherBot.
        ("User-agent: *\nDisallow: /b\nUser-agent: OtherBot\nDisallow: /a", True),
        # Rules for one name are added together, also when they stand far apart.
        ("User-agent: *\nDisallow: /b\n\nUser-agent: *\nDisallow: /a", False),
        # The invisible mark (BOM) at the start must not hide the first line.
        ("\ufeffUser-agent: *\nDisallow: /a", False),
        # Text after "#" is a comment and does not belong to the rule.
        ("User-agent: * # everybody\nDisallow: /a # closed", False),
    ],
)
def test_file_structure(text: str, allowed: bool) -> None:
    """Names, sets of rules and unusual lines are read correctly."""
    # The same address is used for every file, so only the file makes the difference.
    reason = RobotsRules(text).refusal("https://example.com/a")
    # No reason means that the address is allowed.
    assert (reason is None) == allowed


# Every page is open here. Only the signal can stop ARIP.
@pytest.mark.parametrize(
    ("signal", "allowed"),
    [
        ("search=yes, ai-input=no", False),  # no text for a model
        ("search=yes,ai-train=no,use=reference", False),  # no full text
        ("use=immediate", False),
        ("use=full", True),
        ("ai-train=no", True),  # ARIP does not train a model
        ("unclear", True),  # not a signal, so it is skipped
    ],
)
def test_content_signal(signal: str, allowed: bool) -> None:
    """A signal against the way ARIP uses the text stops an open address."""
    # "Allow: /" opens the whole website.
    text = f"User-agent: *\nContent-Signal: {signal}\nAllow: /"
    # The path is open, so a refusal can only come from the signal.
    reason = RobotsRules(text).refusal("https://example.com/a")
    # No reason means that the address is allowed.
    assert (reason is None) == allowed


def test_reason_is_useful_for_the_log() -> None:
    """The reason names the path, the program and the rule."""
    # The search page is closed in the eCFR file.
    reason = RobotsRules(ECFR).refusal("https://www.ecfr.gov/search?q=MEL")
    # A person must be able to find the same rule on the website.
    assert reason == "robots.txt refuses /search?q=MEL for '*' (rule: /search)"
