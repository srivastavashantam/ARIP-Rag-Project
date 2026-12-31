"""Find the names of other rules inside a text, so that ARIP can follow them later."""

import re

# "14 CFR 91.213", "§ 91.213(a)" or "§§ 91.205 and 91.207". The paragraph is left out,
# because the target is the whole section. A number of another title is not used.
CFR_LIST = re.compile(
    r"(?:(?P<title>\d{1,2})\s+CFR\s+(?:§+\s*)?|§+\s*)"
    r"(?P<list>\d{1,4}\.\d{1,5}[a-z]?(?:\([^)\s]{1,5}\))*"
    r"(?:(?:,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+|\s+through\s+)(?:§+\s*)?"
    r"\d{1,4}\.\d{1,5}[a-z]?(?:\([^)\s]{1,5}\))*)*)"
)
CFR_NUMBER = re.compile(r"\d{1,4}\.\d{1,5}[a-z]?")  # One number inside such a list
# "49 CFR part 830, § 830.5" belongs to another title.
OTHER_TITLE = re.compile(r"\b(?!14\b)\d{1,2}\s+CFR\b[^.;]{0,40}$")

# "EASA AD 2019-0197R1" or "EASA AD No.: 2019-0197"
EASA_AD = re.compile(r"EASA(?:\s+Emergency)?\s+AD\s+(?:No\.?:?\s*)?(20\d\d-\d{4}(?:R\d)?(?:-E)?)\b")
# "AD 2015-01-02" or "AD 98-09-04 R1"
FAA_AD = re.compile(r"\bADs?\s+((?:(?:19|20)\d\d|\d\d)-\d\d-\d\d(?!\d)(?:\s?R\d)?)")
# "AC 120-76D" or "Advisory Circular (AC) 43.13-1B"
CIRCULAR = re.compile(
    r"\b(?:AC|Advisory\s+Circular(?:\s+\(AC\))?)\s+(?:No\.?\s*)?(\d{2,3}(?:\.\d+)?-\d+[A-Z]?)\b"
)
# "ORO.MLR.105", "145.A.30(e)", "M.A.301" or "AMC1 ORO.GEN.200(a)(1)"
EASA_RULE = re.compile(
    r"(?<![\w.])((?:(?:AMC|GM)\d*\s+)?"
    r"(?:(?:ORO|ARO|CAT|SPA|NCC|NCO|SPO|CAMO|CAO|ML|M|145|147|66|T)\.)"
    r"(?:[A-Z]{1,5}\.){1,3}\d{2,3}[A-Za-z]?)(?![\w])"
)
# "CAR Section 2, Series 'B', Part I" with several ways to write it
CAR = re.compile(
    r"\bSection\s*[-–]?\s*(\d{1,2})\s*,?\s*[-–]?\s*Series\s*[-–]?\s*['‘\"]?([A-Z])['’\"]?\s*,?\s*"
    r"Part\s*[-–]?\s*([IVXl]{1,6})\b",
    re.IGNORECASE,
)


def find_references(text: str, authority: str) -> list[str]:
    """Return the identifiers of all rules that a text names.

    Args:
        text: The text of a section.
        authority: Who published it. A "§" means 14 CFR only in a text of the FAA.

    Returns:
        Each identifier once, in the form that the documents use.

    Example:
        >>> find_references("See § 91.205 and AC 120-76D.", "FAA")
        ['14 CFR 91.205', 'AC 120-76D']
    """
    found: list[str] = []  # The result
    for match in CFR_LIST.finditer(text):  # First the American rules
        title = match["title"]  # None if only the sign "§" was used
        # Only "14 CFR" is a part of ARIP. A "§" without a title depends on the text.
        if title not in (None, "14") or (title is None and authority != "FAA"):
            continue
        # A title named shortly before the sign applies to it as well.
        if title is None and OTHER_TITLE.search(text[max(0, match.start() - 60) : match.start()]):
            continue
        found += [f"14 CFR {number}" for number in CFR_NUMBER.findall(match["list"])]
    found += [f"EASA AD {match[1]}" for match in EASA_AD.finditer(text)]
    found += [f"AD {re.sub(r'\s', '', match[1])}" for match in FAA_AD.finditer(text)]
    found += [f"AC {match[1]}" for match in CIRCULAR.finditer(text)]
    # DGCA uses the same numbers for its own CARs, so EASA must be the author.
    if authority == "EASA":
        found += [" ".join(match[1].split()) for match in EASA_RULE.finditer(text)]
    # A small "l" is often written instead of the Roman "I".
    if authority == "DGCA":
        found += [
            f"CAR Section {match[1]} Series {match[2].upper()} "
            f"Part {match[3].replace('l', 'I').upper()}"
            for match in CAR.finditer(text)
        ]
    return list(dict.fromkeys(found))  # Each one once, in the order of the text
